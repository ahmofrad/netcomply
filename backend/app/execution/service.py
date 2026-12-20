"""Execution engine (PRD §18-§19, TASK_LIFECYCLE.md).

Runs an approved plan: fresh pre-check → per-device lock → pre-change
snapshot → deterministic apply → post-change verify → snapshot → release.
Per-item outcomes are authoritative; partial success is first-class.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.audit.service import AuditService
from app.core.config import get_settings
from app.core.enums import (
    AuditEventType,
    ChangeItemStatus,
    ChangePlanStatus,
    ExecutionStatus,
    ExecutionStepStage,
    ExecutionStepStatus,
    TaskStatus,
)
from app.core.errors import ErrorCode, NetcomplyError
from app.core.logging import get_logger
from app.core.security import redact_deep, redact_text
from app.devices.base.models import InterfaceState
from app.devices.connect import open_device_driver
from app.execution.locks import DeviceLockService
from app.models.execution import Execution, ExecutionStep, Snapshot
from app.models.inventory import Device
from app.models.planning import ChangeItem, ChangePlan
from app.models.tasks import Task
from app.safety.interface_safety import evaluate_interface_shutdown
from app.tasks.state import validate_transition

log = get_logger(__name__)


class _LockedDriver:
    """Apply execution lock fencing uniformly to every driver operation."""

    def __init__(self, driver, call) -> None:
        self._driver = driver
        self._call = call

    def __getattr__(self, name: str):
        value = getattr(self._driver, name)
        if not callable(value):
            return value

        async def invoke(*args, **kwargs):
            return await self._call(value(*args, **kwargs))

        return invoke


class ExecutionEngine:
    def __init__(self, session: AsyncSession, *, site_locks=None) -> None:
        self.session = session
        self.audit = AuditService(session)
        self.locks = DeviceLockService(session)
        # Shared across executions in this process (None-safe default for
        # tests constructing the engine directly).
        from app.execution.site_locks import SiteLockRegistry

        self._site_locks = site_locks or SiteLockRegistry(get_settings().max_per_site_concurrency)
        self._sequence = 0
        self._active_device: tuple[uuid.UUID, uuid.UUID] | None = None

    async def _device_call(self, awaitable):
        """Bound every driver operation and fence its still-current writer."""
        try:
            result = await asyncio.wait_for(
                awaitable, timeout=max(1.0, get_settings().device_lock_ttl_seconds / 3)
            )
            if self._active_device is not None:
                await self.locks.renew(*self._active_device)
            return result
        finally:
            if inspect.iscoroutine(awaitable):
                awaitable.close()

    async def run(self, execution: Execution) -> None:
        log.info("execution_run_start", execution_id=str(execution.id))
        task = await self.session.get(Task, execution.task_id)
        assert task is not None
        plan = await self._approved_plan(task)
        log.info(
            "execution_plan_loaded",
            execution_id=str(execution.id),
            plan_id=str(plan.id),
            items=len(plan.items),
        )

        execution.status = ExecutionStatus.PRECHECK.value
        execution.started_at = datetime.now(UTC)
        validate_transition(TaskStatus(task.status), TaskStatus.PRECHECK)
        task.status = TaskStatus.PRECHECK.value
        await self.audit.record(
            AuditEventType.EXECUTION_STARTED, task_id=task.id, execution_id=execution.id
        )
        await self.session.commit()

        if plan.expires_at < datetime.now(UTC):
            await self._abort_expired(task, execution, plan)
            return

        items_by_device: dict[uuid.UUID, list[ChangeItem]] = {}
        for item in plan.items:
            if item.status in (ChangeItemStatus.BLOCKED.value, ChangeItemStatus.NO_CHANGE.value):
                continue  # blocked/no-change items never execute (no override in v0.1)
            items_by_device.setdefault(item.device_id, []).append(item)

        verified = failed = skipped = 0
        first_apply = True
        for device_id, items in items_by_device.items():
            if await self._cancel_requested(task):
                for item in items:
                    item.status = ChangeItemStatus.SKIPPED.value
                    skipped += 1
                continue
            outcome = await self._run_device_items(task, execution, device_id, items)
            verified += outcome["verified"]
            failed += outcome["failed"]
            skipped += outcome["skipped"]
            if outcome["applied"] and first_apply:
                validate_transition(TaskStatus(task.status), TaskStatus.EXECUTING)
                task.status = TaskStatus.EXECUTING.value
                first_apply = False
            await self.session.commit()  # persist per-device progress (REL-004)

        await self._finalize(task, execution, verified=verified, failed=failed, skipped=skipped)

    # ------------------------------------------------------------- per device

    async def _run_device_items(
        self,
        task: Task,
        execution: Execution,
        device_id: uuid.UUID,
        items: list[ChangeItem],
    ) -> dict[str, int]:
        outcome = {"verified": 0, "failed": 0, "skipped": 0, "applied": 0}
        log.info("execution_device_begin", device_id=str(device_id), items=len(items))
        device = await self.session.get(Device, device_id)
        if device is None or not device.enabled:
            for item in items:
                await self._fail_item(
                    task, execution, item, "TARGET_NOT_FOUND", "Device missing or disabled."
                )
                outcome["failed"] += 1
            return outcome

        try:
            log.info("execution_lock_acquire", device_id=str(device_id))
            await self.locks.acquire(device_id, execution.id, task.id)
            self._active_device = (device_id, execution.id)
        except NetcomplyError as exc:
            for item in items:
                await self._fail_item(task, execution, item, exc.code.value, exc.message)
                outcome["failed"] += 1
            return outcome

        await self.audit.record(
            AuditEventType.EXECUTION_DEVICE_STARTED,
            task_id=task.id,
            execution_id=execution.id,
            device_id=device_id,
        )
        # Per-site write concurrency (TESTING.md §31): serialize writers that
        # share a failure domain across concurrent executions. Sites are
        # objects now; key the lock on the site_id (stable across renames).
        site_sem = self._site_locks.for_site(
            str(device.site_id) if device.site_id is not None else None
        )
        async with site_sem:
            try:
                try:
                    log.info("execution_device_connect", device_id=str(device_id))
                    raw_driver, _ = await self._device_call(
                        open_device_driver(self.session, device)
                    )
                    driver = _LockedDriver(raw_driver, self._device_call)
                except (NetcomplyError, TimeoutError) as exc:
                    code = (
                        exc.code.value
                        if isinstance(exc, NetcomplyError)
                        else ErrorCode.COMMAND_TIMEOUT.value
                    )
                    message = (
                        exc.message
                        if isinstance(exc, NetcomplyError)
                        else "Device connection timed out."
                    )
                    for item in items:
                        await self._fail_item(task, execution, item, code, message)
                        outcome["failed"] += 1
                    return outcome

                try:
                    await self._step(
                        execution,
                        device_id,
                        None,
                        ExecutionStepStage.CONNECT,
                        ExecutionStepStatus.SUCCESS,
                    )
                    for item in items:
                        if await self._cancel_requested(task):
                            item.status = ChangeItemStatus.SKIPPED.value
                            outcome["skipped"] += 1
                            continue
                        result = await self._run_item(task, execution, device, driver, item)
                        await self.locks.renew(device_id, execution.id)
                        outcome[result] += 1
                        await self.session.commit()
                finally:
                    await driver.close()
                    await self._step(
                        execution,
                        device_id,
                        None,
                        ExecutionStepStage.DISCONNECT,
                        ExecutionStepStatus.SUCCESS,
                    )
            finally:
                await self.locks.release(device_id, execution.id)
                self._active_device = None

        event = (
            AuditEventType.EXECUTION_DEVICE_SUCCEEDED
            if outcome["failed"] == 0
            else AuditEventType.EXECUTION_DEVICE_FAILED
        )
        await self.audit.record(
            event, task_id=task.id, execution_id=execution.id, device_id=device_id
        )
        return outcome

    # ------------------------------------------------------------- per item

    async def _run_item(self, task, execution, device, driver, item) -> str:
        """Returns one of: verified | failed | skipped | applied."""
        if item.resource_type != "interface":
            return await self._run_non_interface_item(task, execution, device, driver, item)

        item.status = ChangeItemStatus.EXECUTING.value
        await self.session.flush()
        capability = item.capability_name
        params = self._item_params(item)

        # Fresh pre-check (EXEC-001/002)
        try:
            if capability in {"port_security.set_max", "port_security.set"}:
                current = await driver.get_interface(item.resource_id)
                if current is not None:
                    # Idempotency via per-port readback (verbose command — the
                    # summary table omits quiet ports and cannot verify them).
                    match = await driver.get_port_security_interface(current.name)
                    if self._portsec_matches(capability, match, params):
                        item.status = ChangeItemStatus.NO_CHANGE.value
                        await self.session.flush()
                        return "verified"
            elif capability in {
                "interface.set_voice_vlan",
                "spanningtree.portfast",
                "storm_control.set",
                "cdp.set",
                "lldp.set",
            }:
                current = await driver.get_interface(item.resource_id)
                if current is not None:
                    # Idempotency via interface config readback — these states
                    # are not carried by the normalized interface model.
                    lines = await driver.get_interface_config(current.name)
                    if self._ifconfig_matches(capability, lines, params):
                        item.status = ChangeItemStatus.NO_CHANGE.value
                        await self.session.flush()
                        return "verified"
            elif capability == "interface.set_trunk_vlans":
                current = await driver.get_interface(item.resource_id)
                if current is not None:
                    current_vlans = await driver.get_trunk_allowed_vlans(current.name)
                    # None = device default (all VLANs)
                    effective = current_vlans if current_vlans is not None else set(range(1, 4095))
                    if effective == set(params.get("allowed_vlans", [])):
                        item.status = ChangeItemStatus.NO_CHANGE.value
                        await self.session.flush()
                        return "verified"
            else:
                current = await driver.get_interface(item.resource_id)
        except Exception as exc:  # driver errors must fail the item, never the run
            code = exc.code.value if isinstance(exc, NetcomplyError) else "INTERNAL_ERROR"
            await self._fail_item(task, execution, item, code, str(exc)[:300])
            return "failed"
        await self._step(
            execution,
            device.id,
            item.id,
            ExecutionStepStage.PRECHECK,
            ExecutionStepStatus.SUCCESS,
            result={"observed": current.model_dump() if current else None},
        )

        if current is None:
            await self._fail_item(
                task, execution, item, "TARGET_NOT_FOUND", "Interface no longer exists."
            )
            return "failed"

        if self._desired_state_met(capability, current, params):
            item.status = ChangeItemStatus.NO_CHANGE.value  # idempotency (EXEC-009/PLAN-008)
            await self.session.flush()
            return "verified"

        evaluation = (
            evaluate_interface_shutdown(device, current)
            if capability
            in {
                "interface.shutdown",
                "interface.set_vlan",
                "interface.set_mode",
                "spanningtree.portfast",
            }
            else self._evaluate_non_shutdown(device, current)
        )
        if evaluation.blocked:
            item.status = ChangeItemStatus.SKIPPED.value
            item.reason = "Blocked at pre-check: " + " ".join(evaluation.block_reasons)
            item.prechecks_json = list(evaluation.prechecks)
            await self.session.flush()
            await self.audit.record(
                AuditEventType.CHANGE_FAILED,
                task_id=task.id,
                execution_id=execution.id,
                device_id=device.id,
                metadata={"item": item.resource_id, "reason": "blocked_at_precheck"},
            )
            return "skipped"

        before = item.before_state_json or {}
        compare_field = (
            "description" if capability == "interface.set_description" else "oper_status"
        )
        if before.get(compare_field) is not None and before.get(compare_field) != getattr(
            current, compare_field
        ):
            item.status = ChangeItemStatus.STALE.value
            item.reason = "STATE_CHANGED_AFTER_PLANNING"
            await self.session.flush()
            return "skipped"

        # Pre-change evidence (EXEC-005)
        await self._snapshot(task, execution, device, item, "PRE_CHANGE", current.model_dump())

        # Deterministic apply (EXEC-006) — capability dispatch, never raw CLI.
        try:
            await self._apply(driver, capability, current.name, params)
        except Exception as exc:
            code = exc.code.value if isinstance(exc, NetcomplyError) else "COMMAND_REJECTED"
            await self._fail_item(task, execution, item, code, str(exc)[:300])
            return "failed"
        await self._step(
            execution, device.id, item.id, ExecutionStepStage.EXECUTION, ExecutionStepStatus.SUCCESS
        )
        item.status = ChangeItemStatus.APPLIED.value
        await self.audit.record(
            AuditEventType.CHANGE_EXECUTED,
            task_id=task.id,
            execution_id=execution.id,
            device_id=device.id,
            metadata={"item": item.resource_id, "capability": capability},
        )

        # Verification (EXEC-007/VER-001/VER-002)
        try:
            if capability in {"port_security.set_max", "port_security.set"}:
                match = await driver.get_port_security_interface(current.name)
                verified = self._portsec_matches(capability, match, params)
                after = current  # verified via match; snapshot the interface state
            elif capability == "interface.set_speed_duplex":
                after = await driver.get_interface(item.resource_id)
                verified = after is not None and self._speed_duplex_verified(after, params)
            elif capability == "interface.clear_counters":
                after = await driver.get_interface(item.resource_id)
                verified = after is not None
            elif capability in {
                "interface.set_voice_vlan",
                "spanningtree.portfast",
                "storm_control.set",
                "cdp.set",
                "lldp.set",
            }:
                after = await driver.get_interface(item.resource_id)
                lines = await driver.get_interface_config(item.resource_id)
                verified = after is not None and self._ifconfig_matches(capability, lines, params)
            elif capability == "interface.set_trunk_vlans":
                after = await driver.get_interface(item.resource_id)
                current_vlans = await driver.get_trunk_allowed_vlans(item.resource_id)
                effective = current_vlans if current_vlans is not None else set(range(1, 4095))
                verified = after is not None and effective == set(params.get("allowed_vlans", []))
            else:
                after = await driver.get_interface(item.resource_id)
                verified = after is not None and self._desired_state_met(capability, after, params)
        except Exception as exc:
            code = exc.code.value if isinstance(exc, NetcomplyError) else "INTERNAL_ERROR"
            await self._fail_item(task, execution, item, code, str(exc)[:300])
            return "failed"

        if not verified:
            await self._fail_item(
                task,
                execution,
                item,
                "VERIFICATION_FAILED",
                "Command accepted but the intended state is not observed.",
            )
            await self.audit.record(
                AuditEventType.EXECUTION_VERIFICATION_FAILED,
                task_id=task.id,
                execution_id=execution.id,
                device_id=device.id,
                metadata={"item": item.resource_id},
            )
            return "failed"

        await self._step(
            execution,
            device.id,
            item.id,
            ExecutionStepStage.VERIFY,
            ExecutionStepStatus.SUCCESS,
            result={"observed": after.model_dump()},
        )
        await self._snapshot(task, execution, device, item, "POST_CHANGE", after.model_dump())
        item.status = ChangeItemStatus.VERIFIED.value
        await self.audit.record(
            AuditEventType.CHANGE_VERIFIED,
            task_id=task.id,
            execution_id=execution.id,
            device_id=device.id,
            metadata={"item": item.resource_id},
        )
        return "verified"

    # ------------------------------------------------------------- helpers

    async def _run_non_interface_item(self, task, execution, device, driver, item) -> str:
        """Device/VLAN/config-scope writes (Wave 2). Same contract: fresh
        pre-check, snapshot, deterministic apply, verification."""
        capability = item.capability_name
        params = item.proposed_state_json or {}
        if capability in {"server.power_on", "server.power_off"}:
            return await self._run_server_power_item(task, execution, device, driver, item)
        item.status = ChangeItemStatus.EXECUTING.value
        await self.session.flush()

        try:
            if capability == "vlan.create":
                vlans = await driver.list_vlans()
                if any(v.vlan_id == int(item.resource_id) for v in vlans):
                    item.status = ChangeItemStatus.NO_CHANGE.value
                    await self.session.flush()
                    return "verified"
                await self._snapshot(
                    task,
                    execution,
                    device,
                    item,
                    "PRE_CHANGE",
                    {"existing_vlans": [v.vlan_id for v in vlans]},
                )
                await driver.create_vlan(int(item.resource_id), params.get("name", ""))
                await self._step(
                    execution,
                    device.id,
                    item.id,
                    ExecutionStepStage.EXECUTION,
                    ExecutionStepStatus.SUCCESS,
                )
                after = await driver.list_vlans()
                created = next((v for v in after if v.vlan_id == int(item.resource_id)), None)
                if created is None or (params.get("name") and created.name != params["name"]):
                    await self._fail_item(
                        task,
                        execution,
                        item,
                        "VERIFICATION_FAILED",
                        "VLAN was not created with the requested name.",
                    )
                    return "failed"
            elif capability == "vlan.delete":
                vlans = await driver.list_vlans()
                if not any(v.vlan_id == int(item.resource_id) for v in vlans):
                    item.status = ChangeItemStatus.NO_CHANGE.value
                    await self.session.flush()
                    return "verified"
                await self._snapshot(
                    task,
                    execution,
                    device,
                    item,
                    "PRE_CHANGE",
                    {"existing_vlans": [v.vlan_id for v in vlans]},
                )
                await driver.delete_vlan(int(item.resource_id))
                await self._step(
                    execution,
                    device.id,
                    item.id,
                    ExecutionStepStage.EXECUTION,
                    ExecutionStepStatus.SUCCESS,
                )
                after = await driver.list_vlans()
                if any(v.vlan_id == int(item.resource_id) for v in after):
                    await self._fail_item(
                        task,
                        execution,
                        item,
                        "VERIFICATION_FAILED",
                        "VLAN still exists after delete.",
                    )
                    return "failed"
            elif capability == "config.save":
                await driver.save_config()
                await self._step(
                    execution,
                    device.id,
                    item.id,
                    ExecutionStepStage.EXECUTION,
                    ExecutionStepStatus.SUCCESS,
                )
            elif capability == "device.reload":
                await driver.reload_device(int(params.get("reload_scheduled_in_minutes", 5)))
                await self._step(
                    execution,
                    device.id,
                    item.id,
                    ExecutionStepStage.EXECUTION,
                    ExecutionStepStatus.SUCCESS,
                )
            elif capability in {"ntp.set_servers", "dns.set_servers", "syslog.set_servers"}:
                await self._apply_service_set(driver, capability, params)
                await self._step(
                    execution,
                    device.id,
                    item.id,
                    ExecutionStepStage.EXECUTION,
                    ExecutionStepStatus.SUCCESS,
                )
                if not await self._verify_service_set(driver, capability, params):
                    await self._fail_item(
                        task,
                        execution,
                        item,
                        "VERIFICATION_FAILED",
                        "Servers not present after set.",
                    )
                    return "failed"
            elif capability == "snmp.set_community":
                await driver.set_snmp_community(
                    params.get("community", ""), params.get("access", "RO")
                )
                await self._step(
                    execution,
                    device.id,
                    item.id,
                    ExecutionStepStage.EXECUTION,
                    ExecutionStepStatus.SUCCESS,
                )
                services = await driver.get_network_services()
                if not any(
                    c.get("access") == params.get("access", "RO") for c in services.snmp_communities
                ):
                    await self._fail_item(
                        task,
                        execution,
                        item,
                        "VERIFICATION_FAILED",
                        "Community not present after set.",
                    )
                    return "failed"
            elif capability == "banner.set":
                text = str(params.get("text", ""))
                if await driver.get_banner_motd() == text:
                    item.status = ChangeItemStatus.NO_CHANGE.value
                    await self.session.flush()
                    return "verified"
                await self._snapshot(
                    task,
                    execution,
                    device,
                    item,
                    "PRE_CHANGE",
                    {"banner": await driver.get_banner_motd()},
                )
                await driver.set_banner_motd(text)
                await self._step(
                    execution,
                    device.id,
                    item.id,
                    ExecutionStepStage.EXECUTION,
                    ExecutionStepStatus.SUCCESS,
                )
                if await driver.get_banner_motd() != text:
                    await self._fail_item(
                        task,
                        execution,
                        item,
                        "VERIFICATION_FAILED",
                        "Banner does not match the requested text after set.",
                    )
                    return "failed"
            elif capability == "address.create":
                existing = await driver.get_address(str(item.resource_id))
                if existing is not None:
                    item.status = ChangeItemStatus.NO_CHANGE.value
                    await self.session.flush()
                    return "verified"
                await self._snapshot(
                    task, execution, device, item, "PRE_CHANGE", {"existing": None}
                )
                await driver.create_address(
                    str(item.resource_id),
                    str(params.get("subnet", "")),
                    params.get("comment"),
                )
                await self._step(
                    execution,
                    device.id,
                    item.id,
                    ExecutionStepStage.EXECUTION,
                    ExecutionStepStatus.SUCCESS,
                )
                created = await driver.get_address(str(item.resource_id))
                if created is None:
                    await self._fail_item(
                        task,
                        execution,
                        item,
                        "VERIFICATION_FAILED",
                        "Address object not present after create.",
                    )
                    return "failed"
            elif capability == "address.delete":
                existing = await driver.get_address(str(item.resource_id))
                if existing is None:
                    item.status = ChangeItemStatus.NO_CHANGE.value
                    await self.session.flush()
                    return "verified"
                await self._snapshot(
                    task, execution, device, item, "PRE_CHANGE", {"existing": existing}
                )
                await driver.delete_address(str(item.resource_id))
                await self._step(
                    execution,
                    device.id,
                    item.id,
                    ExecutionStepStage.EXECUTION,
                    ExecutionStepStatus.SUCCESS,
                )
                if await driver.get_address(str(item.resource_id)) is not None:
                    await self._fail_item(
                        task,
                        execution,
                        item,
                        "VERIFICATION_FAILED",
                        "Address object still exists after delete.",
                    )
                    return "failed"
            elif capability in {"address_group.create", "address_group.delete"}:
                name = str(item.resource_id)
                existing = await driver.get_address_group(name)
                if capability == "address_group.create" and existing is not None:
                    current = sorted(
                        str(m.get("name"))
                        for m in (existing.get("member") or [])
                        if isinstance(m, dict)
                    )
                    if current == sorted(str(m) for m in params.get("members", [])):
                        item.status = ChangeItemStatus.NO_CHANGE.value
                        await self.session.flush()
                        return "verified"
                if capability == "address_group.delete" and existing is None:
                    item.status = ChangeItemStatus.NO_CHANGE.value
                    await self.session.flush()
                    return "verified"
                await self._snapshot(
                    task, execution, device, item, "PRE_CHANGE", {"existing": existing}
                )
                if capability == "address_group.create":
                    await driver.create_address_group(
                        name,
                        [str(m) for m in params.get("members", [])],
                        params.get("comment"),
                    )
                else:
                    await driver.delete_address_group(name)
                await self._step(
                    execution,
                    device.id,
                    item.id,
                    ExecutionStepStage.EXECUTION,
                    ExecutionStepStatus.SUCCESS,
                )
                after = await driver.get_address_group(name)
                ok = after is not None if capability == "address_group.create" else after is None
                if not ok:
                    await self._fail_item(
                        task,
                        execution,
                        item,
                        "VERIFICATION_FAILED",
                        "Address group state does not match the requested change.",
                    )
                    return "failed"
            elif capability in {
                "firewall.policy.create",
                "firewall.policy.delete",
                "firewall.policy.set_status",
            }:
                from app.devices.fortios.driver import FortiOSDriver

                name = str(item.resource_id)
                policies = (
                    await driver.get_firewall_policies()
                    if hasattr(driver, "get_firewall_policies")
                    else []
                )
                matches = [p for p in policies if p.get("name") == name]
                if capability == "firewall.policy.create":
                    if matches and FortiOSDriver._policy_core(matches[0]) == (
                        FortiOSDriver._policy_core(
                            {
                                "action": params.get("action"),
                                "src_interfaces": params.get("src_interfaces", []),
                                "dst_interfaces": params.get("dst_interfaces", []),
                                "src_addresses": params.get("src_addresses", []),
                                "dst_addresses": params.get("dst_addresses", []),
                                "services": params.get("services", []),
                            }
                        )
                    ):
                        item.status = ChangeItemStatus.NO_CHANGE.value
                        await self.session.flush()
                        return "verified"
                    await self._snapshot(
                        task, execution, device, item, "PRE_CHANGE", {"existing": None}
                    )
                    await driver.create_firewall_policy(params)
                    await self._step(
                        execution,
                        device.id,
                        item.id,
                        ExecutionStepStage.EXECUTION,
                        ExecutionStepStatus.SUCCESS,
                    )
                    after = await driver.get_firewall_policies()
                    if not any(p.get("name") == name for p in after):
                        await self._fail_item(
                            task,
                            execution,
                            item,
                            "VERIFICATION_FAILED",
                            "Policy not present after create.",
                        )
                        return "failed"
                else:
                    if not matches:
                        item.status = ChangeItemStatus.NO_CHANGE.value
                        await self.session.flush()
                        return "verified"
                    target = matches[0]
                    await self._snapshot(
                        task, execution, device, item, "PRE_CHANGE", {"existing": target}
                    )
                    if capability == "firewall.policy.delete":
                        await driver.delete_firewall_policy(int(target["policy_id"]))
                    else:  # set_status
                        await driver.set_firewall_policy_status(
                            int(target["policy_id"]), params.get("status") == "enable"
                        )
                    await self._step(
                        execution,
                        device.id,
                        item.id,
                        ExecutionStepStage.EXECUTION,
                        ExecutionStepStatus.SUCCESS,
                    )
                    after = await driver.get_firewall_policies()
                    after_match = next((p for p in after if p.get("name") == name), None)
                    ok = (
                        after_match is None
                        if capability == "firewall.policy.delete"
                        else after_match is not None
                        and after_match.get("status") == params.get("status")
                    )
                    if not ok:
                        await self._fail_item(
                            task,
                            execution,
                            item,
                            "VERIFICATION_FAILED",
                            "Policy state does not match the requested change.",
                        )
                        return "failed"
            elif capability in {"span.add", "span.remove"}:
                session_id = int(params.get("session", item.resource_id))
                existing = await driver.get_span_sessions()
                current_session = next((s for s in existing if s.session_id == session_id), None)
                if capability == "span.remove" and current_session is None:
                    item.status = ChangeItemStatus.NO_CHANGE.value
                    await self.session.flush()
                    return "verified"
                if (
                    capability == "span.add"
                    and current_session is not None
                    and current_session.destination_interface
                    == str(params.get("destination_interface", ""))
                ):
                    item.status = ChangeItemStatus.NO_CHANGE.value
                    await self.session.flush()
                    return "verified"
                await self._snapshot(
                    task,
                    execution,
                    device,
                    item,
                    "PRE_CHANGE",
                    {
                        "sessions": [
                            {
                                "session_id": s.session_id,
                                "destination": s.destination_interface,
                            }
                            for s in existing
                        ]
                    },
                )
                if capability == "span.add":
                    await driver.add_span_session(
                        session_id,
                        [str(s) for s in params.get("source_interfaces", [])],
                        str(params.get("destination_interface", "")),
                    )
                else:
                    await driver.remove_span_session(session_id)
                await self._step(
                    execution,
                    device.id,
                    item.id,
                    ExecutionStepStage.EXECUTION,
                    ExecutionStepStatus.SUCCESS,
                )
                after_sessions = await driver.get_span_sessions()
                after_session = next(
                    (s for s in after_sessions if s.session_id == session_id), None
                )
                ok = (
                    after_session is not None and after_session.destination_interface is not None
                    if capability == "span.add"
                    else after_session is None
                )
                if not ok:
                    await self._fail_item(
                        task,
                        execution,
                        item,
                        "VERIFICATION_FAILED",
                        "SPAN session state does not match the requested change.",
                    )
                    return "failed"
            elif capability == "waf.server_pool.set_member_status":
                pool_name = str(params.get("pool_name", ""))
                member_ip = str(params.get("member_ip", ""))
                target_status = str(params.get("status", ""))
                pools = await driver.list_waf_server_pools(pool_name=pool_name)
                pool = next((p for p in pools if p.get("name") == pool_name), None)
                members = (pool.get("members") or []) if pool else []
                member = next(
                    (m for m in members if m.get("ip") == member_ip or m.get("id") == member_ip),
                    None,
                )
                if pool is None or member is None:
                    await self._fail_item(
                        task,
                        execution,
                        item,
                        "TARGET_NOT_FOUND",
                        f"WAF member '{member_ip}' in pool '{pool_name}' was not found.",
                    )
                    return "failed"
                if member.get("status") == target_status:
                    item.status = ChangeItemStatus.NO_CHANGE.value
                    await self.session.flush()
                    return "verified"
                if target_status != "enable":
                    other_healthy = sum(
                        1
                        for m in members
                        if m.get("id") != member.get("id")
                        and m.get("status") == "enable"
                        and m.get("health") in {"up", "healthy", "ok", "enable"}
                    )
                    if other_healthy == 0:
                        await self._fail_item(
                            task,
                            execution,
                            item,
                            "SAFETY_BLOCKED",
                            f"Cannot disable the only healthy member in pool '{pool_name}'.",
                        )
                        return "failed"
                await self._snapshot(
                    task, execution, device, item, "PRE_CHANGE", {"existing": member}
                )
                await driver.set_waf_pool_member_status(pool_name, str(member["id"]), target_status)
                await self._step(
                    execution,
                    device.id,
                    item.id,
                    ExecutionStepStage.EXECUTION,
                    ExecutionStepStatus.SUCCESS,
                )
                after_pools = await driver.list_waf_server_pools(pool_name=pool_name)
                after_pool = next((p for p in after_pools if p.get("name") == pool_name), None)
                after_member = next(
                    (
                        m
                        for m in ((after_pool or {}).get("members") or [])
                        if m.get("id") == member.get("id")
                    ),
                    None,
                )
                if not after_member or after_member.get("status") != target_status:
                    await self._fail_item(
                        task,
                        execution,
                        item,
                        "VERIFICATION_FAILED",
                        "WAF pool member status does not match requested change.",
                    )
                    return "failed"
            elif capability in {"waf.ip_list.add", "waf.ip_list.remove"}:
                list_name = str(params.get("list_name", "default"))
                ip = str(params.get("ip", ""))
                entry_type = str(params.get("entry_type", "black-ip"))
                entries = await driver.get_waf_ip_list(list_name)
                existing = next((e for e in entries if e.get("ip") == ip), None)
                if capability == "waf.ip_list.remove" and existing is None:
                    item.status = ChangeItemStatus.NO_CHANGE.value
                    await self.session.flush()
                    return "verified"
                if capability == "waf.ip_list.add" and existing is not None:
                    if existing.get("type") == entry_type:
                        item.status = ChangeItemStatus.NO_CHANGE.value
                        await self.session.flush()
                        return "verified"
                    await self._fail_item(
                        task,
                        execution,
                        item,
                        "SAFETY_BLOCKED",
                        f"IP '{ip}' already exists in '{list_name}' as '{existing.get('type')}'.",
                    )
                    return "failed"
                if (
                    capability == "waf.ip_list.add"
                    and entry_type == "black-ip"
                    and ip.split("/")[0] == str(device.management_ip)
                ):
                    await self._fail_item(
                        task,
                        execution,
                        item,
                        "SAFETY_BLOCKED",
                        "Refusing to blacklist device management IP.",
                    )
                    return "failed"
                await self._snapshot(
                    task, execution, device, item, "PRE_CHANGE", {"existing": existing}
                )
                if capability == "waf.ip_list.add":
                    await driver.add_waf_ip_list_entry(list_name, ip, entry_type)
                else:
                    assert existing is not None
                    await driver.remove_waf_ip_list_entry(
                        list_name, str(existing.get("id") or existing["ip"])
                    )
                await self._step(
                    execution,
                    device.id,
                    item.id,
                    ExecutionStepStage.EXECUTION,
                    ExecutionStepStatus.SUCCESS,
                )
                after_entries = await driver.get_waf_ip_list(list_name)
                after_match = next((e for e in after_entries if e.get("ip") == ip), None)
                ok = (
                    (after_match is not None and after_match.get("type") == entry_type)
                    if capability == "waf.ip_list.add"
                    else after_match is None
                )
                if not ok:
                    await self._fail_item(
                        task,
                        execution,
                        item,
                        "VERIFICATION_FAILED",
                        "WAF IP list entry does not match requested state.",
                    )
                    return "failed"
            elif capability == "waf.policy.set_status":
                name = str(params.get("name", item.resource_id))
                target_status = str(params.get("status", "enable"))
                policies = await driver.get_waf_policies()
                existing = next((p for p in policies if p.get("name") == name), None)
                if existing is None:
                    await self._fail_item(
                        task,
                        execution,
                        item,
                        "TARGET_NOT_FOUND",
                        f"WAF policy '{name}' not found.",
                    )
                    return "failed"
                if existing.get("status") == target_status:
                    item.status = ChangeItemStatus.NO_CHANGE.value
                    await self.session.flush()
                    return "verified"
                await self._snapshot(
                    task, execution, device, item, "PRE_CHANGE", {"existing": existing}
                )
                await driver.set_waf_policy_status(name, target_status == "enable")
                await self._step(
                    execution,
                    device.id,
                    item.id,
                    ExecutionStepStage.EXECUTION,
                    ExecutionStepStatus.SUCCESS,
                )
                after_policies = await driver.get_waf_policies()
                after_match = next((p for p in after_policies if p.get("name") == name), None)
                if not after_match or after_match.get("status") != target_status:
                    await self._fail_item(
                        task,
                        execution,
                        item,
                        "VERIFICATION_FAILED",
                        "WAF policy status does not match requested change.",
                    )
                    return "failed"
            else:
                await self._fail_item(
                    task,
                    execution,
                    item,
                    "UNSUPPORTED_CAPABILITY",
                    f"No executor for {capability}.",
                )
                return "failed"
        except Exception as exc:
            code = exc.code.value if isinstance(exc, NetcomplyError) else "COMMAND_REJECTED"
            await self._fail_item(task, execution, item, code, str(exc)[:300])
            return "failed"

        await self._step(
            execution, device.id, item.id, ExecutionStepStage.VERIFY, ExecutionStepStatus.SUCCESS
        )
        await self._snapshot(
            task, execution, device, item, "POST_CHANGE", {"capability": capability}
        )
        item.status = ChangeItemStatus.VERIFIED.value
        await self.audit.record(
            AuditEventType.CHANGE_VERIFIED,
            task_id=task.id,
            execution_id=execution.id,
            device_id=device.id,
            metadata={"item": item.resource_id, "capability": capability},
        )
        return "verified"

    @staticmethod
    def _item_params(item: ChangeItem) -> dict[str, Any]:
        proposed = item.proposed_state_json or {}
        return dict(proposed)

    @staticmethod
    def _desired_state_met(capability: str, interface: InterfaceState, params: dict) -> bool:
        if capability == "interface.shutdown":
            return interface.admin_status == "down"
        if capability == "interface.no_shutdown":
            return interface.admin_status == "up"
        if capability == "interface.set_description":
            return interface.description == params.get("description")
        if capability == "interface.set_vlan":
            return interface.access_vlan == params.get("access_vlan")
        if capability == "interface.errdisable_recovery":
            return interface.admin_status == "up"
        if capability == "interface.set_speed_duplex":
            return ExecutionEngine._speed_duplex_met(interface, params, idempotency=True)
        if capability == "interface.set_mode":
            return interface.mode == params.get("mode")
        return False

    @staticmethod
    def _speed_duplex_met(interface: InterfaceState, params: dict, *, idempotency: bool) -> bool:
        """'auto' is not observable in normalized state: for idempotency it
        always counts as not-met (apply again); for verification it passes."""
        speed = params.get("speed")
        duplex = params.get("duplex")
        if speed:
            if speed == "auto":
                if idempotency:
                    return False
            elif interface.speed_mbps != int(speed):
                return False
        if duplex:
            if duplex == "auto":
                if idempotency:
                    return False
            elif interface.duplex != duplex:
                return False
        return True

    @staticmethod
    def _speed_duplex_verified(interface: InterfaceState, params: dict) -> bool:
        return ExecutionEngine._speed_duplex_met(interface, params, idempotency=False)

    @staticmethod
    def _ifconfig_matches(capability: str, lines: list[str], params: dict) -> bool:
        """Idempotency/verification for config-line-backed interface writes."""
        if capability == "interface.set_voice_vlan":
            vlan_id = params.get("voice_vlan")
            if vlan_id is None:
                return not any(line.startswith("switchport voice vlan") for line in lines)
            return f"switchport voice vlan {vlan_id}" in lines
        if capability == "spanningtree.portfast":
            present = any(line.startswith("spanning-tree portfast") for line in lines)
            return present is bool(params.get("portfast", True))
        if capability == "storm_control.set":
            broadcast = params.get("broadcast")
            if broadcast is None:
                return not any(line.startswith("storm-control broadcast") for line in lines)
            return f"storm-control broadcast level {broadcast}" in lines
        if capability == "cdp.set":
            disabled = any(line == "no cdp enable" for line in lines)
            return disabled is (not bool(params.get("cdp", True)))
        if capability == "lldp.set":
            disabled = any(line == "no lldp transmit" for line in lines) and any(
                line == "no lldp receive" for line in lines
            )
            return disabled is (not bool(params.get("lldp", True)))
        return False

    @staticmethod
    def _portsec_matches(capability: str, match: Any, params: dict) -> bool:
        """Idempotency/verification for port-security writes via readback."""
        if capability == "port_security.set_max":
            return match is not None and match.maximum == int(params.get("maximum", 1))
        # port_security.set
        if params.get("enabled", True) is False:
            return match is None
        if match is None:
            return False
        maximum = params.get("maximum")
        if maximum is not None and match.maximum != int(maximum):
            return False
        violation = params.get("violation")
        return not (
            violation is not None and match.violation_mode.lower() != str(violation).lower()
        )

    async def _run_server_power_item(self, task, execution, device, driver, item) -> str:
        """Server power writes: fresh power-state pre-check, graceful action,
        polled verification, and pre/post-change snapshots."""
        capability = item.capability_name
        desired = "On" if capability == "server.power_on" else "Off"
        expected = "Off" if capability == "server.power_on" else "On"
        item.status = ChangeItemStatus.EXECUTING.value
        await self.session.flush()

        try:
            current = await driver.get_power_state()
        except Exception as exc:
            code = exc.code.value if isinstance(exc, NetcomplyError) else "INTERNAL_ERROR"
            await self._fail_item(task, execution, item, code, str(exc)[:300])
            return "failed"
        if current.casefold() == desired.casefold():
            item.status = ChangeItemStatus.NO_CHANGE.value
            await self.session.flush()
            return "verified"
        if device.protected:
            item.status = ChangeItemStatus.SKIPPED.value
            item.reason = f"Blocked at pre-check: Device '{device.hostname}' is protected."
            await self.session.flush()
            await self.audit.record(
                AuditEventType.CHANGE_FAILED,
                task_id=task.id,
                execution_id=execution.id,
                device_id=device.id,
                metadata={"item": item.resource_id, "reason": "blocked_at_precheck"},
            )
            return "skipped"
        if current.casefold() != expected.casefold():
            await self._fail_item(
                task,
                execution,
                item,
                "TARGET_STATE_CONFLICT",
                f"Server power state is {current}; expected {expected} for this action.",
            )
            return "failed"
        await self._step(
            execution,
            device.id,
            item.id,
            ExecutionStepStage.PRECHECK,
            ExecutionStepStatus.SUCCESS,
            result={"observed": {"power_state": current}},
        )
        await self._snapshot(task, execution, device, item, "PRE_CHANGE", {"power_state": current})
        try:
            if capability == "server.power_on":
                await driver.power_on()
            else:
                await driver.power_off()
        except Exception as exc:
            code = exc.code.value if isinstance(exc, NetcomplyError) else "COMMAND_REJECTED"
            await self._fail_item(task, execution, item, code, str(exc)[:300])
            return "failed"
        await self._step(
            execution, device.id, item.id, ExecutionStepStage.EXECUTION, ExecutionStepStatus.SUCCESS
        )
        item.status = ChangeItemStatus.APPLIED.value
        await self.session.flush()
        await self.audit.record(
            AuditEventType.CHANGE_EXECUTED,
            task_id=task.id,
            execution_id=execution.id,
            device_id=device.id,
            metadata={"item": item.resource_id, "capability": capability},
        )
        try:
            after = await driver.get_power_state()
        except Exception as exc:
            code = exc.code.value if isinstance(exc, NetcomplyError) else "INTERNAL_ERROR"
            await self._fail_item(task, execution, item, code, str(exc)[:300])
            return "failed"
        if after.casefold() != desired.casefold():
            await self._fail_item(
                task,
                execution,
                item,
                "VERIFICATION_FAILED",
                f"Server power state is {after}; expected {desired}.",
            )
            await self.audit.record(
                AuditEventType.EXECUTION_VERIFICATION_FAILED,
                task_id=task.id,
                execution_id=execution.id,
                device_id=device.id,
                metadata={"item": item.resource_id},
            )
            return "failed"
        await self._step(
            execution,
            device.id,
            item.id,
            ExecutionStepStage.VERIFY,
            ExecutionStepStatus.SUCCESS,
            result={"observed": {"power_state": after}},
        )
        await self._snapshot(task, execution, device, item, "POST_CHANGE", {"power_state": after})
        item.status = ChangeItemStatus.VERIFIED.value
        await self.session.flush()
        await self.audit.record(
            AuditEventType.CHANGE_VERIFIED,
            task_id=task.id,
            execution_id=execution.id,
            device_id=device.id,
            metadata={"item": item.resource_id, "capability": capability},
        )
        return "verified"

    @staticmethod
    async def _apply(driver, capability: str, name: str, params: dict) -> None:
        if capability == "interface.shutdown":
            await driver.shutdown_interface(name)
        elif capability == "interface.no_shutdown":
            await driver.no_shutdown_interface(name)
        elif capability == "interface.set_description":
            await driver.set_interface_description(name, params.get("description", ""))
        elif capability == "interface.set_vlan":
            await driver.set_interface_vlan(name, int(params.get("access_vlan", 0)))
        elif capability == "interface.errdisable_recovery":
            await driver.errdisable_recovery(name)
        elif capability == "port_security.set_max":
            await driver.set_port_security_max(name, int(params.get("maximum", 1)))
        elif capability == "port_security.set":
            maximum = params.get("maximum")
            await driver.set_port_security(
                name,
                enabled=bool(params.get("enabled", True)),
                maximum=int(maximum) if maximum is not None else None,
                violation=params.get("violation"),
            )
        elif capability == "interface.set_speed_duplex":
            await driver.set_speed_duplex(name, params.get("speed"), params.get("duplex"))
        elif capability == "interface.clear_counters":
            await driver.clear_interface_counters(name)
        elif capability == "interface.set_voice_vlan":
            vlan_id = params.get("voice_vlan")
            await driver.set_voice_vlan(name, int(vlan_id) if vlan_id is not None else None)
        elif capability == "interface.set_mode":
            await driver.set_interface_mode(name, str(params.get("mode", "access")))
        elif capability == "spanningtree.portfast":
            await driver.set_portfast(name, bool(params.get("portfast", True)))
        elif capability == "storm_control.set":
            await driver.set_storm_control(name, params.get("broadcast"))
        elif capability == "interface.set_trunk_vlans":
            await driver.set_trunk_allowed_vlans(
                name, [int(v) for v in params.get("allowed_vlans", [])]
            )
        elif capability == "cdp.set":
            await driver.set_cdp(name, bool(params.get("cdp", True)))
        elif capability == "lldp.set":
            await driver.set_lldp(name, bool(params.get("lldp", True)))
        else:
            raise NetcomplyError(
                f"No executor for capability {capability}.",
                code=ErrorCode.UNSUPPORTED_CAPABILITY,
                http_status=422,
            )

    @staticmethod
    async def _apply_service_set(driver, capability: str, params: dict) -> None:
        servers = [str(s) for s in params.get("servers", [])]
        if capability == "ntp.set_servers":
            await driver.set_ntp_servers(servers)
        elif capability == "dns.set_servers":
            await driver.set_dns_servers(servers)
        elif capability == "syslog.set_servers":
            await driver.set_syslog_servers(servers)

    @staticmethod
    async def _verify_service_set(driver, capability: str, params: dict) -> bool:
        services = await driver.get_network_services()
        servers = [str(s) for s in params.get("servers", [])]
        current = {
            "ntp.set_servers": services.ntp_servers,
            "dns.set_servers": services.dns_servers,
            "syslog.set_servers": services.syslog_servers,
        }.get(capability, ())
        return all(s in current for s in servers)

    @staticmethod
    def _evaluate_non_shutdown(device, interface):
        from app.planning.service import PlanningService

        return PlanningService._evaluate_non_shutdown(device, interface)

    async def _approved_plan(self, task: Task) -> ChangePlan:
        result = await self.session.execute(
            select(ChangePlan)
            .options(selectinload(ChangePlan.items))
            .where(ChangePlan.task_id == task.id)
            .order_by(ChangePlan.version.desc())
            .limit(1)
        )
        plan = result.scalar_one_or_none()
        if plan is None or plan.status != ChangePlanStatus.APPROVED.value:
            raise NetcomplyError(
                "No approved plan exists for this task.",
                code=ErrorCode.TASK_STATE_CONFLICT,
                http_status=409,
            )
        return plan

    async def _fail_item(self, task, execution, item, code: str, message: str) -> None:
        message = redact_text(message)[:1024]
        item.status = ChangeItemStatus.FAILED.value
        item.reason = f"{code}: {message}"[:1100]
        await self._step(
            execution,
            item.device_id,
            item.id,
            ExecutionStepStage.EXECUTION,
            ExecutionStepStatus.FAILED,
            error_code=code,
            error_message=message,
        )
        await self.audit.record(
            AuditEventType.CHANGE_FAILED,
            task_id=task.id,
            execution_id=execution.id,
            device_id=item.device_id,
            metadata={"item": item.resource_id, "error_code": code},
        )
        await self.session.flush()

    async def _step(
        self,
        execution,
        device_id,
        item_id,
        stage,
        status,
        result: dict | None = None,
        error_code=None,
        error_message=None,
    ) -> None:
        self._sequence += 1
        now = datetime.now(UTC)
        self.session.add(
            ExecutionStep(
                execution_id=execution.id,
                device_id=device_id,
                change_item_id=item_id,
                stage=stage.value,
                status=status.value,
                sequence=self._sequence,
                started_at=now,
                finished_at=now,
                result_json=redact_deep(result) if result else None,
                error_code=error_code,
                error_message=error_message,
            )
        )
        await self.session.flush()

    async def _snapshot(
        self, task, execution, device, item, snapshot_type: str, data: dict
    ) -> None:
        payload = redact_deep(data)
        digest = hashlib.sha256(str(sorted(payload.items())).encode()).hexdigest()
        self.session.add(
            Snapshot(
                device_id=device.id,
                task_id=task.id,
                execution_id=execution.id,
                snapshot_type=snapshot_type,
                resource_type=item.resource_type,
                resource_id=item.resource_id,
                captured_at=datetime.now(UTC),
                data_json=payload,
                content_hash=digest,
            )
        )
        await self.session.flush()

    async def _cancel_requested(self, task: Task) -> bool:
        await self.session.refresh(task, attribute_names=["cancel_requested_at"])
        return task.cancel_requested_at is not None

    async def _abort_expired(self, task: Task, execution: Execution, plan: ChangePlan) -> None:
        execution.status = ExecutionStatus.FAILED.value
        execution.error_code = ErrorCode.PLAN_EXPIRED.value
        execution.error_message = "The approved plan expired before execution."
        execution.finished_at = datetime.now(UTC)
        validate_transition(TaskStatus(task.status), TaskStatus.EXPIRED)
        task.status = TaskStatus.EXPIRED.value
        task.completed_at = execution.finished_at
        await self.session.commit()

    async def _finalize(
        self, task: Task, execution: Execution, *, verified: int, failed: int, skipped: int
    ) -> None:
        now = datetime.now(UTC)
        cancelled = await self._cancel_requested(task)

        if cancelled:
            final = TaskStatus.CANCELLED
            exec_final = ExecutionStatus.CANCELLED
        elif failed == 0:
            final = TaskStatus.SUCCESS
            exec_final = ExecutionStatus.SUCCESS
        elif verified > 0:
            final = TaskStatus.PARTIAL
            exec_final = ExecutionStatus.PARTIAL
        else:
            final = TaskStatus.FAILED
            exec_final = ExecutionStatus.FAILED

        if task.status in (TaskStatus.PRECHECK.value, TaskStatus.APPROVED.value):
            validate_transition(TaskStatus(task.status), TaskStatus.EXECUTING)
            task.status = TaskStatus.EXECUTING.value
        validate_transition(TaskStatus(task.status), TaskStatus.VERIFYING)
        task.status = TaskStatus.VERIFYING.value
        validate_transition(TaskStatus.VERIFYING, final)
        task.status = final.value
        task.completed_at = now

        execution.status = exec_final.value
        execution.finished_at = now
        # The approved plan version is consumed by this attempt (STATES.md §5).
        plan = await self.session.get(ChangePlan, execution.change_plan_id)
        if plan is not None and plan.status == ChangePlanStatus.APPROVED.value:
            plan.status = ChangePlanStatus.EXECUTED.value
        await self.audit.record(
            AuditEventType.EXECUTION_COMPLETED,
            task_id=task.id,
            execution_id=execution.id,
            metadata={"verified": verified, "failed": failed, "skipped": skipped},
        )
        await self.session.commit()
