"""Periodic interface state collection (v0.2, PRD §42).

Sweeps enabled devices on an interval, maintaining per-interface current
state and an append-only transition history. Runs inside the backend process
via the TaskRunner lifecycle (ADR-0007) — no external scheduler.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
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
from app.inventory.camera_checks import evaluate_camera_checks
from app.inventory.camera_config import DEFAULT_THRESHOLDS, get_camera_thresholds
from app.inventory.camera_service import (
    detect_camera_changes,
    forecast_storage_retention,
    latest_camera_observation,
    validate_camera_links,
)
from app.models.cameras import CameraObservation
from app.models.collection_coordination import CollectionLease
from app.models.execution import Snapshot
from app.models.history import (
    CollectionRun,
    DeviceCollectionState,
    InterfaceStateCurrent,
    InterfaceStateHistory,
)
from app.models.inventory import Device, Site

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

        filters = run.filters_json or {}
        stmt = select(Device).where(
            Device.enabled.is_(True),
            Device.credential_profile_id.is_not(None),
        )
        device_types = filters.get("device_types")
        if isinstance(device_types, list) and device_types:
            stmt = stmt.where(Device.device_type.in_(device_types))
        device_ids = filters.get("device_ids")
        if isinstance(device_ids, list) and device_ids:
            import uuid as _uuid

            parsed_ids = []
            for raw_id in device_ids:
                try:
                    parsed_ids.append(_uuid.UUID(str(raw_id)))
                except (TypeError, ValueError):
                    continue
            if parsed_ids:
                stmt = stmt.where(Device.id.in_(parsed_ids))
        role_filter = filters.get("role")
        if isinstance(role_filter, str) and role_filter.strip():
            stmt = stmt.where(func.lower(Device.role) == role_filter.strip().lower())
        site_filter = filters.get("site")
        if isinstance(site_filter, str) and site_filter.strip():
            stmt = stmt.join(Site, Site.id == Device.site_id).where(
                func.lower(Site.name) == site_filter.strip().lower()
            )
        devices = list(
            (await self.session.execute(stmt.order_by(Device.hostname))).scalars().all()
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
                driver, host_key = await asyncio.wait_for(
                    open_device_driver(self.session, device),
                    timeout=self._driver_timeout_seconds(),
                )
                try:
                    if sweep_owner is not None:
                        await self._assert_sweep_owner(run, owner=sweep_owner)
                    now = datetime.now(UTC)
                    facts_data: dict | None = None
                    try:
                        facts = await asyncio.wait_for(
                            driver.get_facts(),
                            timeout=self._driver_timeout_seconds(),
                        )
                        facts_data = facts.model_dump() if hasattr(facts, "model_dump") else {}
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
                    if await self._collect_camera_evidence(
                        driver,
                        device,
                        supported,
                        facts_data,
                        run,
                        now,
                        host_key,
                    ):
                        partial = True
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

    async def _collect_camera_evidence(
        self,
        driver,
        device,
        supported: set[str],
        facts_data: dict | None,
        run: CollectionRun,
        observed_at: datetime,
        host_key,
    ) -> bool:
        """Read camera/NVR health, streams, and storage; store checks.

        Auth failures stop further calls for this device. The shared request
        guard also starts a host cooldown, so later tasks do not lock accounts.
        """
        device_type = str(getattr(device, "device_type", "") or "").lower()
        platform = str(getattr(device, "platform", "") or "").lower()
        if device_type not in {"camera", "nvr"} and platform not in {
            "isapi",
            "dahua",
            "nvr",
            "onvif",
        }:
            return False
        if not hasattr(driver, "get_health"):
            return False
        unread: list[str] = []
        partial = False
        auth_failed = False
        previous: CameraObservation | None = None
        thresholds = dict(DEFAULT_THRESHOLDS)
        if hasattr(self.session, "execute"):
            try:
                previous = await latest_camera_observation(self.session, device.id)
                thresholds = await get_camera_thresholds(self.session, device)
            except Exception:
                previous = None

        async def call(capability: str, method_name: str):
            nonlocal partial, auth_failed
            if capability not in supported:
                if capability not in unread:
                    unread.append(capability)
                return None
            if auth_failed or not hasattr(driver, method_name):
                if capability not in unread:
                    unread.append(capability)
                return None
            try:
                value = await asyncio.wait_for(
                    getattr(driver, method_name)(), timeout=self._driver_timeout_seconds()
                )
            except NetcomplyError as exc:
                partial = True
                if capability not in unread:
                    unread.append(capability)
                if exc.code == ErrorCode.AUTHENTICATION_FAILED:
                    auth_failed = True
                log.warning(
                    "camera_collection_capability_failed",
                    device_id=str(device.id),
                    capability=capability,
                    error_code=exc.code.value,
                )
                return None
            except Exception as exc:
                partial = True
                if capability not in unread:
                    unread.append(capability)
                log.warning(
                    "camera_collection_capability_error",
                    device_id=str(device.id),
                    capability=capability,
                    error=redact_text(str(exc))[:200],
                )
                return None
            for field in getattr(driver, "last_unread", []) or []:
                if field not in unread:
                    unread.append(field)
            return value

        health = await call("camera.get_health", "get_health")
        streams = await call("camera.list_streams", "list_streams")
        storage = await call("camera.list_storage", "list_storage")
        recording_dict: dict[str, Any] | None = None
        if "camera.get_recording" in supported:
            recording = await call("camera.get_recording", "get_recording")
            if hasattr(recording, "model_dump"):
                recording_dict = recording.model_dump()
            elif isinstance(recording, dict):
                recording_dict = recording
            else:
                recording_dict = {
                    "available": False,
                    "supported": True,
                    "message": "Recording status could not be read.",
                }
        else:
            recording_dict = {
                "available": False,
                "supported": False,
                "message": "Recording status is not supported by this driver.",
            }
        channel_rows: list[dict[str, Any]] = []
        if "camera.list_channels" in supported:
            channels = await call("camera.list_channels", "list_channels")
            if channels is not None:
                channel_rows = [
                    row.model_dump() if hasattr(row, "model_dump") else row
                    for row in channels
                ]
                if channel_rows and hasattr(self.session, "execute"):
                    try:
                        channel_rows = await validate_camera_links(
                            self.session, device, channel_rows
                        )
                    except Exception as exc:
                        log.warning(
                            "camera_link_discovery_failed",
                            device_id=str(device.id),
                            error=redact_text(str(exc))[:200],
                        )
        health_dict = (
            health.model_dump()
            if hasattr(health, "model_dump")
            else (health if isinstance(health, dict) else None)
        )
        stream_rows = (
            [row.model_dump() if hasattr(row, "model_dump") else row for row in streams]
            if streams is not None
            else None
        )
        storage_rows = (
            [row.model_dump() if hasattr(row, "model_dump") else row for row in storage]
            if storage is not None
            else None
        )
        cert_not_after = getattr(host_key, "not_after", None)
        retention = forecast_storage_retention(previous, storage_rows, observed_at)
        checks = evaluate_camera_checks(
            facts=facts_data,
            health=health_dict,
            streams=stream_rows,
            storage=storage_rows,
            unread=unread,
            cert_not_after=cert_not_after,
            recording=recording_dict,
            retention=retention if previous is not None else None,
            thresholds=thresholds,
            now=observed_at,
        )
        changes = detect_camera_changes(
            previous,
            health=(health_dict or {}).get("health"),
            stream_count=len(stream_rows or []),
            enabled_stream_count=sum(
                1 for row in (stream_rows or []) if row.get("enabled") is not False
            ),
            storage_rows=storage_rows,
            cert_not_after=cert_not_after,
            recording=recording_dict,
            channels=channel_rows,
            streams=stream_rows,
        )
        self.session.add(
            CameraObservation(
                device_id=device.id,
                collection_run_id=run.id,
                observed_at=observed_at,
                health=(health_dict or {}).get("health"),
                uptime_seconds=(health_dict or {}).get("uptime_seconds"),
                current_time=(health_dict or {}).get("current_time"),
                cpu_usage_percent=(health_dict or {}).get("cpu_usage_percent"),
                memory_usage_percent=(health_dict or {}).get("memory_usage_percent"),
                storage_total=int((health_dict or {}).get("storage_total") or 0),
                storage_problems=int((health_dict or {}).get("storage_problems") or 0),
                stream_count=len(stream_rows or []),
                enabled_stream_count=sum(
                    1 for row in (stream_rows or []) if row.get("enabled") is not False
                ),
                cert_not_after=cert_not_after,
                health_json=health_dict,
                streams_json=stream_rows or [],
                storage_json=storage_rows or [],
                checks_json=checks,
                unread_json=unread,
                recording_json=recording_dict,
                channels_json=channel_rows,
                retention_json=retention,
                changes_json=changes,
            )
        )
        if hasattr(self.session, "execute"):
            from app.notifications.service import notify_camera_checks

            previous_checks = {
                str(item.get("id")): str(item.get("status") or "")
                for item in ((previous.checks_json or []) if previous is not None else [])
            }
            try:
                await notify_camera_checks(
                    self.session,
                    device_id=device.id,
                    hostname=getattr(device, "hostname", str(device.id)),
                    previous=previous_checks if previous is not None else None,
                    checks=checks,
                )
            except Exception as exc:
                log.warning(
                    "camera_alert_failed",
                    device_id=str(device.id),
                    error=redact_text(str(exc))[:200],
                )
        return partial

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
        self._camera_task: asyncio.Task | None = None
        self._camera_tasks: list[asyncio.Task] = []

    @staticmethod
    def _camera_schedule_entries(settings) -> list[dict[str, Any]]:
        legacy = {
            "name": "default",
            "interval_seconds": int(settings.camera_sweep_interval_seconds),
            "role": getattr(settings, "camera_sweep_role", "") or "",
            "site": getattr(settings, "camera_sweep_site", "") or "",
            "device_types": ["camera", "nvr"],
        }
        raw_json = (getattr(settings, "camera_sweep_schedules_json", "") or "").strip()
        if not raw_json:
            return [legacy]
        try:
            parsed = json.loads(raw_json)
            if not isinstance(parsed, list):
                raise ValueError("camera schedule JSON must be a list")
            entries: list[dict[str, Any]] = []
            for index, item in enumerate(parsed):
                if not isinstance(item, dict):
                    continue
                try:
                    interval = max(5, int(item.get("interval_seconds", 3600)))
                except (TypeError, ValueError):
                    interval = 3600
                types = item.get("device_types") or ["camera", "nvr"]
                if not isinstance(types, list):
                    types = ["camera", "nvr"]
                types = [t for t in types if t in {"camera", "nvr"}] or ["camera", "nvr"]
                entries.append(
                    {
                        "name": str(item.get("name") or f"schedule-{index + 1}")[:64],
                        "interval_seconds": interval,
                        "role": str(item.get("role") or ""),
                        "site": str(item.get("site") or ""),
                        "device_types": types,
                    }
                )
            if entries:
                return entries
            raise ValueError("camera schedule JSON has no usable entries")
        except Exception as exc:
            log.warning("camera_sweep_schedules_invalid", error=str(exc)[:200])
            return [legacy]

    async def start(self) -> None:
        settings = get_settings()
        if not settings.collection_enabled:
            log.info("collection_scheduler_disabled")
            return
        self._task = asyncio.create_task(self._loop(), name="state-collector")
        if settings.camera_sweep_enabled:
            entries = self._camera_schedule_entries(settings)
            self._camera_tasks = []
            for entry in entries:
                self._camera_tasks.append(
                    asyncio.create_task(
                        self._camera_loop(entry),
                        name=f"camera-collector-{entry['name']}",
                    )
                )
            self._camera_task = self._camera_tasks[0] if self._camera_tasks else None
        log.info(
            "collection_scheduler_started",
            interval_seconds=settings.collection_interval_seconds,
            camera_interval_seconds=settings.camera_sweep_interval_seconds,
            camera_schedules=len(self._camera_tasks),
        )

    async def stop(self) -> None:
        tasks = list(self._camera_tasks)
        if self._camera_task is not None and self._camera_task not in tasks:
            tasks.append(self._camera_task)
        if self._task is not None:
            tasks.append(self._task)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._task = None
        self._camera_task = None
        self._camera_tasks = []

    async def _camera_loop(self, entry: dict[str, Any] | None = None) -> None:
        settings = get_settings()
        if entry is None:
            entry = self._camera_schedule_entries(settings)[0]
        interval = int(entry.get("interval_seconds") or settings.camera_sweep_interval_seconds)
        jitter = max(0, int(getattr(settings, "camera_sweep_jitter_seconds", 0) or 0))
        if jitter:
            await asyncio.sleep(random.uniform(0, jitter))  # noqa: S311
        delay = interval
        while True:
            try:
                async with self._sessionmaker() as session:
                    from app.core.auth import ALL_PERMISSIONS, CurrentUser
                    from app.execution.runner import get_runner
                    from app.inventory.collection_service import CollectionService

                    filters: dict = {
                        "device_types": list(entry.get("device_types") or ["camera", "nvr"])
                    }
                    role_filter = str(entry.get("role") or "").strip()
                    site_filter = str(entry.get("site") or "").strip()
                    if role_filter:
                        filters["role"] = role_filter
                    if site_filter:
                        filters["site"] = site_filter
                    await CollectionService(session, get_runner()).request_run(
                        trigger="scheduled",
                        actor=CurrentUser(None, frozenset(ALL_PERMISSIONS)),
                        filters=filters,
                    )
                    delay = interval
            except NetcomplyError as exc:
                if exc.code == ErrorCode.COLLECTION_ALREADY_RUNNING:
                    delay = min(60, interval)
                else:
                    log.error("camera_sweep_error", error=exc.message)
                    delay = interval
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.error("camera_sweep_error", error=redact_text(str(exc))[:300])
                delay = interval
            sleep_for = max(1, delay) + (
                random.uniform(0, jitter) if jitter else 0  # noqa: S311
            )
            await asyncio.sleep(sleep_for)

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
