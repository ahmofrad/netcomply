"""Periodic interface state collection (v0.2, PRD §42).

Sweeps enabled devices on an interval, maintaining per-interface current
state and an append-only transition history. Runs inside the backend process
via the TaskRunner lifecycle (ADR-0007) — no external scheduler.
"""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.enums import ConnectivityStatus
from app.core.errors import NetcomplyError
from app.core.logging import get_logger
from app.devices.connect import open_device_driver
from app.models.history import (
    CollectionRun,
    InterfaceStateCurrent,
    InterfaceStateHistory,
)
from app.models.inventory import Device

log = get_logger(__name__)


class StateCollector:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def collect_all(self, trigger: str = "scheduled") -> CollectionRun:
        run = CollectionRun(started_at=datetime.now(UTC), trigger=trigger)
        self.session.add(run)
        await self.session.flush()

        devices = list(
            (
                await self.session.execute(
                    select(Device).where(Device.enabled.is_(True)).order_by(Device.hostname)
                )
            )
            .scalars()
            .all()
        )
        run.devices_total = len(devices)

        for device in devices:
            try:
                await self._collect_device(device, run)
                run.devices_succeeded += 1
            except NetcomplyError as exc:
                run.devices_failed += 1
                device.connectivity_status = (
                    ConnectivityStatus.AUTH_FAILED.value
                    if exc.code.value == "AUTHENTICATION_FAILED"
                    else ConnectivityStatus.UNREACHABLE.value
                )
                log.warning(
                    "collection_device_failed",
                    device_id=str(device.id),
                    error_code=exc.code.value,
                )
            except Exception as exc:  # collection must never kill a sweep
                run.devices_failed += 1
                device.connectivity_status = ConnectivityStatus.UNREACHABLE.value
                log.warning(
                    "collection_device_error", device_id=str(device.id), error=str(exc)[:200]
                )
            await self.session.commit()  # persist per-device progress

        run.finished_at = datetime.now(UTC)
        await self.session.commit()
        log.info(
            "collection_run_complete",
            run_id=str(run.id),
            total=run.devices_total,
            ok=run.devices_succeeded,
            failed=run.devices_failed,
        )

        # v0.4: policy evaluation rides the collection sweep — fresh state,
        # then evaluate. Failures in one policy never break the sweep.
        await self._evaluate_policies()
        return run

    async def _evaluate_policies(self) -> None:
        from app.models.policies import Policy
        from app.policies.service import PolicyService

        policies = list(
            (
                await self.session.execute(
                    select(Policy).where(
                        Policy.enabled.is_(True), Policy.archived_at.is_(None)
                    )
                )
            )
            .scalars()
            .all()
        )
        for policy in policies:
            try:
                await PolicyService(self.session).evaluate(policy.id, trigger="scheduled")
            except Exception as exc:  # one bad policy must not break others
                log.error("policy_evaluate_error", policy_id=str(policy.id), error=str(exc)[:300])

    async def _collect_device(self, device: Device, run: CollectionRun) -> None:
        driver, _ = await open_device_driver(self.session, device)
        try:
            interfaces = await driver.list_interfaces()
        finally:
            await driver.close()

        now = datetime.now(UTC)
        device.connectivity_status = ConnectivityStatus.REACHABLE.value
        device.last_seen_at = now
        device.facts_updated_at = device.facts_updated_at or now

        for iface in interfaces:
            await self._record_state(device, iface, run, now)

    async def _record_state(self, device: Device, iface, run: CollectionRun, now: datetime) -> None:
        existing = await self.session.get(
            InterfaceStateCurrent, (device.id, iface.name)
        )
        if existing is None:
            self.session.add(
                InterfaceStateCurrent(
                    device_id=device.id,
                    interface_name=iface.name,
                    short_name=iface.short_name,
                    admin_status=iface.admin_status,
                    oper_status=iface.oper_status,
                    mode=iface.mode,
                    access_vlan=iface.access_vlan,
                    description=iface.description,
                    is_uplink=iface.is_uplink,
                    is_port_channel_member=iface.is_port_channel_member,
                    state_since=now,
                    first_seen_at=now,
                    last_seen_at=now,
                )
            )
            self.session.add(
                InterfaceStateHistory(
                    device_id=device.id,
                    interface_name=iface.name,
                    admin_status=iface.admin_status,
                    oper_status=iface.oper_status,
                    observed_at=now,
                    collection_run_id=run.id,
                    detail_json={"initial_observation": True},
                )
            )
            return

        state_changed = (
            existing.admin_status != iface.admin_status
            or existing.oper_status != iface.oper_status
        )
        metadata_changed = (
            existing.mode != iface.mode
            or existing.access_vlan != iface.access_vlan
            or existing.description != iface.description
        )

        if state_changed:
            existing.state_since = now
            self.session.add(
                InterfaceStateHistory(
                    device_id=device.id,
                    interface_name=iface.name,
                    admin_status=iface.admin_status,
                    oper_status=iface.oper_status,
                    observed_at=now,
                    collection_run_id=run.id,
                    detail_json={
                        "from": {
                            "admin_status": existing.admin_status,
                            "oper_status": existing.oper_status,
                        },
                        "to": {
                            "admin_status": iface.admin_status,
                            "oper_status": iface.oper_status,
                        },
                    },
                )
            )

        existing.admin_status = iface.admin_status
        existing.oper_status = iface.oper_status
        existing.mode = iface.mode
        existing.access_vlan = iface.access_vlan
        existing.description = iface.description
        existing.is_uplink = iface.is_uplink
        existing.is_port_channel_member = iface.is_port_channel_member
        existing.last_seen_at = now
        if not state_changed and not metadata_changed:
            return  # only timestamps updated


class CollectionScheduler:
    """Periodic collection loop, owned by the runner lifecycle (ADR-0007)."""

    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sessionmaker = sessionmaker
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        settings = get_settings()
        if not settings.collection_enabled:
            log.info("collection_scheduler_disabled")
            return
        self._task = asyncio.create_task(self._loop(), name="state-collector")
        log.info(
            "collection_scheduler_started",
            interval_seconds=settings.collection_interval_seconds,
        )

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _loop(self) -> None:
        settings = get_settings()
        while True:
            try:
                async with self._sessionmaker() as session:
                    await StateCollector(session).collect_all(trigger="scheduled")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # scheduler must never die
                log.error("collection_sweep_error", error=str(exc)[:300])
            await asyncio.sleep(settings.collection_interval_seconds)
