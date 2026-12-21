"""Periodic interface state collection (v0.2, PRD §42).

Sweeps enabled devices on an interval, maintaining per-interface current
state and an append-only transition history. Runs inside the backend process
via the TaskRunner lifecycle (ADR-0007) — no external scheduler.
"""

from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.enums import (
    CollectionStage,
    ConnectivityStatus,
    DeviceCollectionStatus,
    SnapshotType,
)
from app.core.errors import ErrorCode, NetcomplyError
from app.core.logging import get_logger
from app.core.security import redact_text
from app.database.session import get_sessionmaker
from app.devices.connect import open_device_driver
from app.execution.locks import DeviceLockService
from app.models.collection_coordination import CollectionLease
from app.models.execution import Snapshot
from app.models.history import (
    CollectionRun,
    DeviceCollectionState,
    InterfaceStateCurrent,
    InterfaceStateHistory,
)
from app.models.inventory import Device

log = get_logger(__name__)


class StateCollector:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def begin_observation(self, device: Device, *, trigger: str) -> CollectionRun:
        """Start stage evidence for an already authorized, device-scoped read."""
        run = CollectionRun(started_at=datetime.now(UTC), trigger=trigger, devices_total=1)
        self.session.add(run)
        await self.session.flush()
        return run

    async def record_observation(
        self, device: Device, run: CollectionRun, *, capability: str, data: dict
    ) -> bool:
        """Persist only newer normalized evidence under collection/write exclusion."""
        stage = (
            CollectionStage.FACTS
            if capability == "device.get_facts"
            else CollectionStage.INTERFACES
        )
        locks = DeviceLockService(self.session)
        try:
            await locks.acquire_collection(device.id, run.id)
        except NetcomplyError as exc:
            if exc.code != ErrorCode.DEVICE_LOCK_CONFLICT:
                raise
            # The device read already succeeded. Preserve that result and report
            # partial evidence instead of failing a concurrent read-only task.
            await self.session.rollback()
            return True
        await self.session.commit()
        try:
            state = await self.session.get(DeviceCollectionState, (device.id, stage))
            if (
                state is not None
                and state.last_attempted_at is not None
                and state.last_attempted_at > run.started_at
            ):
                return True  # A newer read owns this shared evidence stage.
            if state is None:
                state = DeviceCollectionState(device_id=device.id, stage=stage)
                self.session.add(state)
            state.latest_run_id = run.id
            state.last_attempted_at = run.started_at
            state.status = DeviceCollectionStatus.RUNNING
            state.error_code = None
            state.error_message = None
            now = datetime.now(UTC)
            try:
                if capability == "device.get_facts":
                    facts = data["facts"]
                    device.model = facts.get("model") or device.model
                    device.serial_number = facts.get("serial_number") or device.serial_number
                    device.os_version = facts.get("os_version") or device.os_version
                    device.connectivity_status = ConnectivityStatus.REACHABLE.value
                    device.last_seen_at = now
                    device.facts_updated_at = now
                elif capability == "interface.list":
                    from app.devices.base.models import InterfaceState

                    for item in data["interfaces"]:
                        await self._record_state(
                            device, InterfaceState.model_validate(item), run, now
                        )
                else:
                    raise ValueError("Unsupported observation capability")
            except Exception as exc:
                # A failed flush poisons the transaction. Roll back first and
                # reload the rows, so the failure is recorded instead of
                # surfacing as PendingRollbackError on the next call.
                device_id = device.id
                stage = state.stage
                await self.session.rollback()
                fresh_state = await self.session.get(DeviceCollectionState, (device_id, stage))
                if fresh_state is None:
                    fresh_state = DeviceCollectionState(device_id=device_id, stage=stage)
                    self.session.add(fresh_state)
                fresh_device = await self.session.get(Device, device_id)
                if fresh_device is not None:
                    await self._fail_stage(fresh_device, fresh_state, exc)
                return True
            self._succeed_stage(state, now)
            return False
        finally:
            await locks.release_collection(device.id, run.id)
            await self.session.commit()

    async def finish_observation(self, run: CollectionRun, *, partial: bool) -> None:
        """Record scoped coverage without failing unrelated observation stages."""
        run.devices_partial = 1 if partial else 0
        run.devices_succeeded = 0 if partial else 1
        run.finished_at = datetime.now(UTC)
        await self.session.flush()

    async def fail_run(self, run_id, error: Exception) -> None:
        """Finalize an interrupted/failed sweep without hiding partial evidence."""
        run = await self.session.get(CollectionRun, run_id)
        if run is None or run.finished_at is not None:
            return
        run.error_summary = redact_text(str(error))[:512]
        run.finished_at = datetime.now(UTC)
        for stage in CollectionStage:
            states = list(
                (
                    await self.session.execute(
                        select(DeviceCollectionState).where(
                            DeviceCollectionState.latest_run_id == run.id,
                            DeviceCollectionState.stage == stage,
                            DeviceCollectionState.status == DeviceCollectionStatus.RUNNING,
                        )
                    )
                )
                .scalars()
                .all()
            )
            for state in states:
                device = await self.session.get(Device, state.device_id)
                if device is None:
                    continue
                await self._fail_stage(device, state, error)
        await self.session.commit()

    async def collect_all(self, trigger: str = "scheduled", run_id=None) -> CollectionRun:
        run = (
            await self.session.get(CollectionRun, run_id)
            if run_id is not None
            else CollectionRun(started_at=datetime.now(UTC), trigger=trigger)
        )
        if run is None:
            raise NetcomplyError("Collection run not found.")
        self.session.add(run)
        await self.session.flush()
        from app.audit.service import AuditService
        from app.core.enums import AuditEventType

        await AuditService(self.session).record(
            AuditEventType.COLLECTION_STARTED,
            metadata={"collection_run_id": str(run.id), "trigger": run.trigger},
        )

        devices = list(
            (
                await self.session.execute(
                    select(Device)
                    .where(
                        Device.enabled.is_(True),
                        Device.credential_profile_id.is_not(None),
                    )
                    .order_by(Device.hostname)
                )
            )
            .scalars()
            .all()
        )
        run.devices_total = len(devices)

        if run_id is not None:
            from app.execution.runner import get_runner
            from app.inventory.collection_service import CollectionService

            lease = (
                await self.session.execute(
                    select(CollectionLease).where(CollectionLease.run_id == run.id)
                )
            ).scalar_one_or_none()
            if lease is None:
                raise NetcomplyError(
                    "Collection ownership is missing; stop this sweep.",
                    code=ErrorCode.COLLECTION_ALREADY_RUNNING,
                    http_status=409,
                )
            lease_owner = lease.owner

            async def heartbeat() -> None:
                async with get_sessionmaker()() as heartbeat_session:
                    await CollectionService(heartbeat_session, get_runner()).heartbeat(
                        run.id, owner=lease_owner
                    )

        for device in devices:
            try:
                if run_id is not None:
                    await heartbeat()
                partial = await self._collect_device(
                    device, run, sweep_owner=lease_owner if run_id is not None else None
                )
                if partial:
                    run.devices_partial += 1
                else:
                    run.devices_succeeded += 1
            except NetcomplyError as exc:
                if exc.code == ErrorCode.COLLECTION_ALREADY_RUNNING:
                    raise  # Lost sweep ownership must not commit old evidence.
                # Lock conflicts may leave a failed transaction. Rollback before
                # touching expired ORM objects, then record bounded failure evidence.
                await self.session.rollback()
                run.devices_failed += 1
                await self._fail_open_stages(device, run, exc)
                if exc.code == ErrorCode.AUTHENTICATION_FAILED:
                    device.connectivity_status = ConnectivityStatus.AUTH_FAILED.value
                elif exc.code != ErrorCode.DEVICE_LOCK_CONFLICT:
                    device.connectivity_status = ConnectivityStatus.UNREACHABLE.value
                log.warning(
                    "collection_device_failed",
                    device_id=str(device.id),
                    error_code=exc.code.value,
                )
            except Exception as exc:  # collection must never kill a sweep
                await self.session.rollback()
                run.devices_failed += 1
                await self._fail_open_stages(device, run, exc)
                device.connectivity_status = ConnectivityStatus.UNREACHABLE.value
                log.warning(
                    "collection_device_error",
                    device_id=str(device.id),
                    error=redact_text(str(exc))[:200],
                )
            if run_id is not None:
                await self._assert_sweep_owner(run, owner=lease_owner)
            await self.session.commit()  # persist per-device progress

        if run_id is not None:
            await self._assert_sweep_owner(run, owner=lease_owner)
        run.finished_at = datetime.now(UTC)
        await AuditService(self.session).record(
            AuditEventType.COLLECTION_COMPLETED,
            metadata={
                "collection_run_id": str(run.id),
                "trigger": run.trigger,
                "devices_total": run.devices_total,
                "devices_succeeded": run.devices_succeeded,
                "devices_partial": run.devices_partial,
                "devices_failed": run.devices_failed,
            },
        )
        await self.session.commit()
        if run_id is not None:
            await self._assert_sweep_owner(run, owner=lease_owner)
        log.info(
            "collection_run_complete",
            run_id=str(run.id),
            total=run.devices_total,
            ok=run.devices_succeeded,
            failed=run.devices_failed,
        )

        # v0.4: only the still-current owner may trigger derived policy work.
        # Revalidation also keeps long policy evaluation from reviving a run
        # whose lease was recovered while it was evaluating.
        if run_id is not None:
            await self._assert_sweep_owner(run, owner=lease_owner)
        await self._evaluate_policies()
        return run

    async def _evaluate_policies(self) -> None:
        from app.models.policies import Policy
        from app.policies.service import PolicyService

        policies = list(
            (
                await self.session.execute(
                    select(Policy).where(Policy.enabled.is_(True), Policy.archived_at.is_(None))
                )
            )
            .scalars()
            .all()
        )
        for policy in policies:
            try:
                await PolicyService(self.session).evaluate(policy.id, trigger="scheduled")
            except Exception as exc:  # one bad policy must not break others
                log.error(
                    "policy_evaluate_error",
                    policy_id=str(policy.id),
                    error=redact_text(str(exc))[:300],
                )

    async def _assert_sweep_owner(self, run: CollectionRun, *, owner: str) -> None:
        """A recovered/replaced lease permanently fences this worker's writes."""
        from app.execution.runner import get_runner
        from app.inventory.collection_service import CollectionService

        await CollectionService(self.session, get_runner()).assert_owner(run.id, owner=owner)

    async def _collect_device(
        self, device: Device, run: CollectionRun, *, sweep_owner: str | None = None
    ) -> bool:
        # Rollback expires ORM objects; cleanup must never lazy-load these IDs.
        device_id = device.id
        run_id = run.id
        if sweep_owner is not None:
            await self._assert_sweep_owner(run, owner=sweep_owner)
        states = {stage: await self._start_stage(device, run, stage) for stage in CollectionStage}
        if sweep_owner is not None:
            await self._assert_sweep_owner(run, owner=sweep_owner)
        await self.session.commit()
        partial = False
        try:
            await DeviceLockService(self.session).acquire_collection(device.id, run.id)
            await self.session.commit()
            try:
                driver, _ = await asyncio.wait_for(
                    open_device_driver(self.session, device),
                    timeout=self._driver_timeout_seconds(),
                )
                try:
                    if sweep_owner is not None:
                        await self._assert_sweep_owner(run, owner=sweep_owner)
                    now = datetime.now(UTC)
                    try:
                        facts = await asyncio.wait_for(
                            driver.get_facts(),
                            timeout=self._driver_timeout_seconds(),
                        )
                        device.model = facts.model or device.model
                        device.serial_number = facts.serial_number or device.serial_number
                        device.os_version = facts.os_version or device.os_version
                        device.connectivity_status = ConnectivityStatus.REACHABLE.value
                        device.last_seen_at = now
                        device.facts_updated_at = now
                        if sweep_owner is not None:
                            await self._assert_sweep_owner(run, owner=sweep_owner)
                        self._succeed_stage(states[CollectionStage.FACTS], now)
                    except NetcomplyError as exc:
                        if exc.code == ErrorCode.COLLECTION_ALREADY_RUNNING:
                            raise
                        await self._fail_stage(device, states[CollectionStage.FACTS], exc)
                        partial = True
                    except Exception as exc:
                        await self._fail_stage(device, states[CollectionStage.FACTS], exc)
                        partial = True
                    await DeviceLockService(self.session).renew_collection(device.id, run.id)
                    if sweep_owner is not None:
                        await self._assert_sweep_owner(run, owner=sweep_owner)
                    await self.session.commit()

                    now = datetime.now(UTC)
                    supported = (
                        driver.supported_capabilities()
                        if hasattr(driver, "supported_capabilities")
                        else {"interface.list"}
                    )
                    if "interface.list" not in supported:
                        # Read-only device types such as cameras have no switch
                        # interface stage; do not turn that into a partial sweep.
                        self._succeed_stage(states[CollectionStage.INTERFACES], now)
                    else:
                        try:
                            interfaces = await asyncio.wait_for(
                                driver.list_interfaces(),
                                timeout=self._driver_timeout_seconds(),
                            )
                            if sweep_owner is not None:
                                await self._assert_sweep_owner(run, owner=sweep_owner)
                            for iface in interfaces:
                                await self._record_state(device, iface, run, now)
                            self._succeed_stage(states[CollectionStage.INTERFACES], now)
                        except NetcomplyError as exc:
                            if exc.code == ErrorCode.COLLECTION_ALREADY_RUNNING:
                                raise
                            await self._fail_stage(device, states[CollectionStage.INTERFACES], exc)
                            partial = True
                        except Exception as exc:
                            await self._fail_stage(device, states[CollectionStage.INTERFACES], exc)
                            partial = True
                    if sweep_owner is not None:
                        await self._assert_sweep_owner(run, owner=sweep_owner)
                    if (
                        str(getattr(device, "platform", "") or "").lower() == "routeros"
                        and "config.backup" in supported
                    ):
                        # Keep a redacted export snapshot per sweep so drift can
                        # be compared later without storing credentials.
                        try:
                            config_text = await asyncio.wait_for(
                                driver.get_config("running"),
                                timeout=self._driver_timeout_seconds(),
                            )
                            if sweep_owner is not None:
                                await self._assert_sweep_owner(run, owner=sweep_owner)
                            await self._record_config_snapshot(device, config_text)
                        except NetcomplyError as exc:
                            if exc.code == ErrorCode.COLLECTION_ALREADY_RUNNING:
                                raise
                            log.warning(
                                "collection_config_snapshot_failed",
                                device_id=str(device.id),
                                error_code=exc.code.value,
                            )
                        except Exception:
                            log.warning(
                                "collection_config_snapshot_failed",
                                device_id=str(device.id),
                            )
                    await self.session.commit()
                    return partial
                finally:
                    await driver.close()
            except Exception as exc:
                if (
                    isinstance(exc, NetcomplyError)
                    and exc.code == ErrorCode.COLLECTION_ALREADY_RUNNING
                ):
                    await self.session.rollback()
                    raise
                for stage in CollectionStage:
                    # Preserve the more specific failure recorded at the
                    # operation boundary (especially COMMAND_TIMEOUT).
                    if states[stage].status == DeviceCollectionStatus.RUNNING:
                        await self._fail_stage(device, states[stage], exc)
                raise
        finally:
            try:
                await DeviceLockService(self.session).release_collection(device_id, run_id)
                await self.session.commit()
            except Exception:
                await self.session.rollback()
                async with get_sessionmaker()() as cleanup_session:
                    await DeviceLockService(cleanup_session).release_collection(device_id, run_id)
                    await cleanup_session.commit()

    @staticmethod
    def _driver_timeout_seconds() -> float:
        # A completed driver call renews the collection lock before the next
        # one. A hung call must be cancelled before its lock can be stolen.
        return max(1.0, get_settings().device_lock_ttl_seconds / 3)

    async def _start_stage(
        self, device: Device, run: CollectionRun, stage: CollectionStage
    ) -> DeviceCollectionState:
        state = await self.session.get(DeviceCollectionState, (device.id, stage))
        if state is None:
            state = DeviceCollectionState(device_id=device.id, stage=stage)
            self.session.add(state)
        state.latest_run_id = run.id
        state.last_attempted_at = datetime.now(UTC)
        state.status = DeviceCollectionStatus.RUNNING
        state.error_code = None
        state.error_message = None
        return state

    @staticmethod
    def _succeed_stage(state: DeviceCollectionState, observed_at: datetime) -> None:
        state.last_succeeded_at = observed_at
        state.status = DeviceCollectionStatus.SUCCESS

    async def _fail_stage(
        self, device: Device, state: DeviceCollectionState, error: Exception
    ) -> None:
        state.status = DeviceCollectionStatus.FAILED
        state.error_code = (
            error.code.value
            if isinstance(error, NetcomplyError)
            else ErrorCode.COMMAND_TIMEOUT.value
            if isinstance(error, TimeoutError)
            else ErrorCode.PARSING_FAILED.value
        )
        # Device exceptions are untrusted and may embed secrets or unbounded output.
        state.error_message = redact_text(str(error))[:512]
        log.warning(
            "collection_stage_failed",
            device_id=str(device.id),
            stage=state.stage,
            error_code=state.error_code,
        )

    async def _fail_open_stages(self, device: Device, run: CollectionRun, error: Exception) -> None:
        for stage in CollectionStage:
            state = await self.session.get(DeviceCollectionState, (device.id, stage))
            if state is not None and state.status == DeviceCollectionStatus.RUNNING:
                await self._fail_stage(device, state, error)

    async def _record_config_snapshot(self, device: Device, config: str) -> None:
        """Store a redacted export snapshot and note drift from the previous one."""
        redacted = redact_text(config)
        content_hash = hashlib.sha256(redacted.encode()).hexdigest()
        previous = (
            await self.session.execute(
                select(Snapshot)
                .where(
                    Snapshot.device_id == device.id,
                    Snapshot.snapshot_type == SnapshotType.CONFIG_BACKUP.value,
                    Snapshot.resource_type == "device",
                )
                .order_by(Snapshot.captured_at.desc(), Snapshot.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        self.session.add(
            Snapshot(
                device_id=device.id,
                snapshot_type=SnapshotType.CONFIG_BACKUP.value,
                resource_type="device",
                resource_id=device.hostname,
                captured_at=datetime.now(UTC),
                data_json={
                    "config": redacted,
                    "redacted": True,
                    "drift": {
                        "previous_snapshot_id": (
                            str(previous.id) if previous is not None else None
                        ),
                        "changed": (
                            previous is not None
                            and previous.content_hash != content_hash
                        ),
                    },
                },
                content_hash=content_hash,
            )
        )
        await self.session.flush()

    async def _record_state(self, device: Device, iface, run: CollectionRun, now: datetime) -> None:
        existing = await self.session.get(InterfaceStateCurrent, (device.id, iface.name))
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
                    shutdown_block_reason=iface.shutdown_block_reason,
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
                    shutdown_block_reason=iface.shutdown_block_reason,
                    detail_json={"initial_observation": True},
                )
            )
            return

        state_changed = (
            existing.admin_status != iface.admin_status or existing.oper_status != iface.oper_status
        )
        reason_changed = existing.shutdown_block_reason != iface.shutdown_block_reason
        metadata_changed = (
            existing.mode != iface.mode
            or existing.access_vlan != iface.access_vlan
            or existing.description != iface.description
            or existing.shutdown_block_reason != iface.shutdown_block_reason
        )

        if state_changed or reason_changed:
            previous_reason = existing.shutdown_block_reason
            if state_changed:
                existing.state_since = now
            detail: dict = {}
            if state_changed:
                detail["from"] = {
                    "admin_status": existing.admin_status,
                    "oper_status": existing.oper_status,
                }
                detail["to"] = {
                    "admin_status": iface.admin_status,
                    "oper_status": iface.oper_status,
                }
            if reason_changed:
                detail["shutdown_block_reason"] = {
                    "from": previous_reason,
                    "to": iface.shutdown_block_reason,
                }
            self.session.add(
                InterfaceStateHistory(
                    device_id=device.id,
                    interface_name=iface.name,
                    admin_status=iface.admin_status,
                    oper_status=iface.oper_status,
                    observed_at=now,
                    collection_run_id=run.id,
                    shutdown_block_reason=iface.shutdown_block_reason,
                    detail_json=detail,
                )
            )

        existing.admin_status = iface.admin_status
        existing.oper_status = iface.oper_status
        existing.mode = iface.mode
        existing.access_vlan = iface.access_vlan
        existing.description = iface.description
        existing.is_uplink = iface.is_uplink
        existing.is_port_channel_member = iface.is_port_channel_member
        existing.shutdown_block_reason = iface.shutdown_block_reason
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
                    from app.core.auth import ALL_PERMISSIONS, CurrentUser
                    from app.execution.runner import get_runner
                    from app.inventory.collection_service import CollectionService

                    await CollectionService(session, get_runner()).request_run(
                        trigger="scheduled",
                        actor=CurrentUser(None, frozenset(ALL_PERMISSIONS)),
                    )
            except NetcomplyError as exc:
                if exc.code != ErrorCode.COLLECTION_ALREADY_RUNNING:
                    log.error("collection_sweep_error", error=exc.message)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # scheduler must never die
                log.error("collection_sweep_error", error=redact_text(str(exc))[:300])
            await asyncio.sleep(settings.collection_interval_seconds)
