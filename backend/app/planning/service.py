"""Change planning service (ARCHITECTURE.md §6.6, PRD §16).

Turns a validated CHANGE task into a persisted, versioned plan with current
state, proposed state, pre-checks, per-item risk, and rollback metadata.
Runs inside the TaskRunner (ADR-0007) — planning touches devices.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.capabilities.administration import apply_metadata
from app.capabilities.registry import Capability
from app.capabilities.registry import get as registry_get
from app.core.config import get_settings
from app.core.enums import AuditEventType, ChangeItemStatus, ChangePlanStatus
from app.core.errors import NetcomplyError
from app.core.logging import get_logger
from app.devices.base.models import InterfaceState
from app.devices.connect import open_device_driver
from app.models.inventory import Device
from app.models.planning import ChangeItem, ChangePlan
from app.models.tasks import Task, TaskAction, TaskTarget
from app.safety.interface_safety import evaluate_interface_shutdown
from app.safety.risk import assess_interface_item, assess_plan

log = get_logger(__name__)


def _policy_params_as_row(params: dict) -> dict:
    """Shape create-params like a normalized policy row for _policy_core."""
    return {
        "action": params.get("action"),
        "src_interfaces": params.get("src_interfaces", []),
        "dst_interfaces": params.get("dst_interfaces", []),
        "src_addresses": params.get("src_addresses", []),
        "dst_addresses": params.get("dst_addresses", []),
        "services": params.get("services", []),
    }


class PlanningService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.audit = AuditService(session)
        self._capability_metadata: dict[str, Capability] = {}

    async def _effective_capability(self, name: str) -> Capability:
        """Resolve administrator base risk in this planning transaction."""
        if name not in self._capability_metadata:
            resolved = await apply_metadata(self.session, [registry_get(name)])
            self._capability_metadata[name] = resolved[0]
        return self._capability_metadata[name]

    def _risk(self, name: str, minimum=None) -> str:
        from app.safety.risk import maximum_risk

        return maximum_risk(self._capability_metadata[name].risk, minimum).value

    async def build_plan(self, task: Task) -> ChangePlan:
        targets = (
            (await self.session.execute(select(TaskTarget).where(TaskTarget.task_id == task.id)))
            .scalars()
            .all()
        )
        actions = (
            (
                await self.session.execute(
                    select(TaskAction)
                    .where(TaskAction.task_id == task.id)
                    .order_by(TaskAction.sequence)
                )
            )
            .scalars()
            .all()
        )
        if not targets or not actions:
            raise NetcomplyError("Task has no targets or actions to plan.")

        version = await self._next_version(task.id)
        plan = ChangePlan(
            task_id=task.id,
            version=version,
            status=ChangePlanStatus.DRAFT.value,
            expires_at=datetime.now(UTC) + timedelta(minutes=get_settings().write_plan_ttl_minutes),
        )
        self.session.add(plan)
        await self.session.flush()

        items: list[ChangeItem] = []
        for target in targets:
            device = await self.session.get(Device, target.device_id)
            if device is None:
                continue
            for action in actions:
                items.extend(await self._plan_action(plan, task, device, action))

        plan.risk = self._plan_risk(items, len(targets))
        plan.summary_json = {
            "devices": len(targets),
            "changes": len(items),
            "blocked": sum(1 for i in items if i.status == ChangeItemStatus.BLOCKED.value),
            "no_change": sum(1 for i in items if i.status == ChangeItemStatus.NO_CHANGE.value),
            "actionable": sum(1 for i in items if i.status == ChangeItemStatus.PLANNED.value),
        }
        plan.status = ChangePlanStatus.AWAITING_APPROVAL.value
        await self.session.flush()

        await self.audit.record(
            AuditEventType.TASK_PLAN_CREATED,
            task_id=task.id,
            metadata={
                "plan_id": str(plan.id),
                "version": plan.version,
                "risk": plan.risk,
                **plan.summary_json,
            },
        )
        return plan

    async def _next_version(self, task_id: uuid.UUID) -> int:
        current = (
            await self.session.execute(
                select(func.max(ChangePlan.version)).where(ChangePlan.task_id == task_id)
            )
        ).scalar_one_or_none()
        return (current or 0) + 1

    async def _plan_action(
        self, plan: ChangePlan, task: Task, device: Device, action: TaskAction
    ) -> list[ChangeItem]:
        # Platform gate (deterministic): a capability unsupported on this
        # device platform plans as BLOCKED, never as a deferred execution error.
        capability = await self._effective_capability(action.capability_name)
        if device.platform.lower() not in capability.supported_platforms:
            return [
                self._item(
                    plan,
                    task,
                    device,
                    action,
                    "device",
                    device.hostname,
                    None,
                    action.parameters_json,
                    ChangeItemStatus.BLOCKED.value,
                    f"Capability {action.capability_name} is not supported on platform "
                    f"{device.platform}.",
                    [
                        {
                            "name": "platform_supported",
                            "status": "FAIL",
                        }
                    ],
                    risk=capability.risk.value,
                )
            ]
        if action.capability_name in {"server.power_on", "server.power_off"}:
            return await self._plan_server_power(plan, task, device, action)
        if action.capability_name in {
            "interface.shutdown",
            "interface.no_shutdown",
            "interface.set_description",
            "interface.set_vlan",
        }:
            return await self._plan_interface_change(plan, task, device, action)
        if action.capability_name in {"vlan.create", "vlan.delete"}:
            return await self._plan_vlan_change(plan, task, device, action)
        if action.capability_name == "config.save":
            return await self._plan_config_save(plan, task, device, action)
        if action.capability_name == "device.reload":
            return await self._plan_reload(plan, task, device, action)
        if action.capability_name in {
            "ntp.set_servers",
            "dns.set_servers",
            "syslog.set_servers",
            "snmp.set_community",
        }:
            return await self._plan_service_set(plan, task, device, action)
        if action.capability_name == "interface.errdisable_recovery":
            return await self._plan_errdisable_recovery(plan, task, device, action)
        if action.capability_name == "port_security.set_max":
            return await self._plan_port_security(plan, task, device, action)
        if action.capability_name in {
            "port_security.set",
            "interface.set_speed_duplex",
            "interface.clear_counters",
            "interface.set_voice_vlan",
            "interface.set_mode",
            "spanningtree.portfast",
            "storm_control.set",
            "interface.set_trunk_vlans",
            "cdp.set",
            "lldp.set",
        }:
            return await self._plan_interface_change(plan, task, device, action)
        if action.capability_name in {"span.add", "span.remove"}:
            return await self._plan_span(plan, task, device, action)
        if action.capability_name == "banner.set":
            return await self._plan_service_set(plan, task, device, action)
        if action.capability_name in {"address.create", "address.delete"}:
            return await self._plan_address(plan, task, device, action)
        if action.capability_name in {"address_group.create", "address_group.delete"}:
            return await self._plan_address_group(plan, task, device, action)
        if action.capability_name in {
            "firewall.policy.create",
            "firewall.policy.delete",
            "firewall.policy.set_status",
        }:
            return await self._plan_firewall_policy(plan, task, device, action)
        if action.capability_name == "waf.server_pool.set_member_status":
            return await self._plan_waf_pool_member(plan, task, device, action)
        if action.capability_name in {"waf.ip_list.add", "waf.ip_list.remove"}:
            return await self._plan_waf_ip_list(plan, task, device, action)
        if action.capability_name == "waf.policy.set_status":
            return await self._plan_waf_policy_status(plan, task, device, action)
        raise NetcomplyError(
            f"No planner for capability {action.capability_name}.",
            details={"capability": action.capability_name},
        )

    async def _plan_vlan_change(
        self, plan: ChangePlan, task: Task, device: Device, action: TaskAction
    ) -> list[ChangeItem]:
        capability = action.capability_name
        vlan_id = action.parameters_json.get("vlan_id")
        name = action.parameters_json.get("name", "")
        from app.devices.base.models import Vlan

        vlans: list[Vlan] = []
        collect_error: NetcomplyError | None = None
        try:
            driver, _ = await open_device_driver(self.session, device)
            try:
                vlans = await driver.list_vlans()
            finally:
                await driver.close()
        except NetcomplyError as exc:
            collect_error = exc

        existing = next((v for v in vlans if v.vlan_id == vlan_id), None)
        blocked_reasons: list[str] = []
        if collect_error is not None:
            blocked_reasons.append(f"device_unreachable: {collect_error.code.value}")
        if device.protected:
            blocked_reasons.append(
                f"Device '{device.hostname}' is protected"
                + (f" ({device.protected_reason})." if device.protected_reason else ".")
            )
        if capability == "vlan.delete":
            if existing is None:
                return [
                    self._item(
                        plan,
                        task,
                        device,
                        action,
                        "vlan",
                        str(vlan_id),
                        None,
                        {"absent": True},
                        ChangeItemStatus.NO_CHANGE.value,
                        "VLAN does not exist.",
                        [],
                    )
                ]
            if existing.interfaces:
                blocked_reasons.append(
                    f"VLAN {vlan_id} has member ports ({', '.join(existing.interfaces[:5])})."
                )
        else:  # vlan.create
            if existing is not None and existing.name == name:
                return [
                    self._item(
                        plan,
                        task,
                        device,
                        action,
                        "vlan",
                        str(vlan_id),
                        {"name": existing.name},
                        {"vlan_id": vlan_id, "name": name},
                        ChangeItemStatus.NO_CHANGE.value,
                        "VLAN already exists with this name.",
                        [],
                    )
                ]

        status = (
            ChangeItemStatus.BLOCKED.value if blocked_reasons else ChangeItemStatus.PLANNED.value
        )
        before = {"name": existing.name, "ports": existing.interfaces} if existing else None
        proposed = (
            {"vlan_id": vlan_id, "name": name} if capability == "vlan.create" else {"absent": True}
        )
        from app.core.enums import RiskLevel

        rollback: dict[str, Any] | None = None
        if status == ChangeItemStatus.PLANNED.value:
            if capability == "vlan.create" and existing is None:
                rollback = {"capability": "vlan.delete", "vlan_id": vlan_id}
            elif capability == "vlan.delete" and existing is not None:
                rollback = {"capability": "vlan.create", "vlan_id": vlan_id, "name": existing.name}

        risk = self._risk(capability, RiskLevel.HIGH if capability == "vlan.delete" else None)
        return [
            self._item(
                plan,
                task,
                device,
                action,
                "vlan",
                str(vlan_id),
                before,
                proposed,
                status,
                " ".join(blocked_reasons) or (task.original_prompt or "Requested change"),
                [
                    {
                        "name": "vlan_members_empty",
                        "status": "PASS"
                        if capability != "vlan.delete" or not (existing and existing.interfaces)
                        else "FAIL",
                    }
                ],
                risk=risk,
                rollback_metadata=rollback,
            )
        ]

    async def _plan_config_save(
        self, plan: ChangePlan, task: Task, device: Device, action: TaskAction
    ) -> list[ChangeItem]:
        collect_error: NetcomplyError | None = None
        diff: dict = {}
        try:
            driver, _ = await open_device_driver(self.session, device)
            try:
                diff = await driver.get_config_diff()
            finally:
                await driver.close()
        except NetcomplyError as exc:
            collect_error = exc

        if collect_error is not None:
            return [
                self._item(
                    plan,
                    task,
                    device,
                    action,
                    "config",
                    "running",
                    None,
                    {"persisted": True},
                    ChangeItemStatus.BLOCKED.value,
                    f"Pre-check failed: {collect_error.message}",
                    [],
                )
            ]
        if not diff.get("has_unsaved_changes"):
            return [
                self._item(
                    plan,
                    task,
                    device,
                    action,
                    "config",
                    "running",
                    {"changed_lines": 0},
                    {"persisted": True},
                    ChangeItemStatus.NO_CHANGE.value,
                    "Running config already matches startup config.",
                    [],
                )
            ]
        return [
            self._item(
                plan,
                task,
                device,
                action,
                "config",
                "running",
                {"changed_lines": diff.get("changed_lines", 0)},
                {"persisted": True},
                ChangeItemStatus.PLANNED.value,
                task.original_prompt or "Persist running config",
                [],
                risk=self._risk(action.capability_name),
            )
        ]

    async def _plan_reload(
        self, plan: ChangePlan, task: Task, device: Device, action: TaskAction
    ) -> list[ChangeItem]:
        in_minutes = action.parameters_json.get("in_minutes", 5)
        blocked: list[str] = []
        if device.protected:
            blocked.append(
                f"Device '{device.hostname}' is protected"
                + (f" ({device.protected_reason})." if device.protected_reason else ".")
            )
        status = ChangeItemStatus.BLOCKED.value if blocked else ChangeItemStatus.PLANNED.value
        return [
            self._item(
                plan,
                task,
                device,
                action,
                "device",
                device.hostname,
                {"state": "running"},
                {"reload_scheduled_in_minutes": in_minutes},
                status,
                " ".join(blocked) or (task.original_prompt or "Scheduled reload"),
                [
                    {
                        "name": "device_not_protected",
                        "status": "FAIL" if device.protected else "PASS",
                    }
                ],
                risk=self._risk(action.capability_name),
            )
        ]

    def _item(
        self,
        plan,
        task,
        device,
        action,
        resource_type,
        resource_id,
        before,
        proposed,
        status,
        reason,
        prechecks,
        risk: str | None = None,
        rollback_metadata: dict[str, Any] | None = None,
    ) -> ChangeItem:
        from app.models.planning import ChangeItem as _CI

        # Preserve specialized safety floors while applying effective base risk.
        risk = risk or self._risk(action.capability_name)

        item = _CI(
            change_plan_id=plan.id,
            device_id=device.id,
            action_id=action.id,
            resource_type=resource_type,
            resource_id=resource_id,
            capability_name=action.capability_name,
            before_state_json=before,
            proposed_state_json=proposed,
            prechecks_json=list(prechecks),
            risk=risk,
            status=status,
            reason=reason,
            rollback_metadata_json=rollback_metadata,
        )
        self.session.add(item)
        return item

    async def _plan_waf_pool_member(
        self, plan: ChangePlan, task: Task, device: Device, action: TaskAction
    ) -> list[ChangeItem]:
        from app.devices.fortiweb.driver import FortiWebDriver

        capability = action.capability_name
        params = action.parameters_json
        pool_name = str(params.get("pool_name", ""))
        member_ip = str(params.get("member_ip", ""))
        target_status = str(params.get("status", ""))

        pools: list[dict[str, Any]] = []
        collect_error: NetcomplyError | None = None
        try:
            driver, _ = await open_device_driver(self.session, device)
            try:
                if isinstance(driver, FortiWebDriver):
                    pools = await driver.list_waf_server_pools(pool_name=pool_name)
            finally:
                await driver.close()
        except NetcomplyError as exc:
            collect_error = exc

        pool = next((p for p in pools if p.get("name") == pool_name), None)
        members = (pool.get("members") or []) if pool else []
        member = next(
            (m for m in members if m.get("ip") == member_ip or m.get("id") == member_ip),
            None,
        )

        blocked: list[str] = []
        prechecks: list[dict[str, Any]] = [
            {"name": "device_not_protected", "status": "FAIL" if device.protected else "PASS"}
        ]
        if collect_error is not None:
            blocked.append(f"device_unreachable: {collect_error.code.value}")
        if device.protected:
            blocked.append(
                f"Device '{device.hostname}' is protected"
                + (f" ({device.protected_reason})." if device.protected_reason else ".")
            )
        if collect_error is None:
            if pool is None:
                blocked.append(f"WAF server pool '{pool_name}' was not found.")
                prechecks.append({"name": "pool_exists", "status": "FAIL"})
            elif member is None:
                blocked.append(f"Member '{member_ip}' was not found in pool '{pool_name}'.")
                prechecks.append({"name": "member_exists", "status": "FAIL"})
            else:
                prechecks.append({"name": "member_exists", "status": "PASS"})
                if member.get("status") == target_status:
                    return [
                        self._item(
                            plan,
                            task,
                            device,
                            action,
                            "waf_pool_member",
                            f"{pool_name}:{member_ip}",
                            {"status": member.get("status"), "member_id": member.get("id")},
                            params,
                            ChangeItemStatus.NO_CHANGE.value,
                            "WAF pool member already has the requested status.",
                            prechecks,
                        )
                    ]
                if target_status != "enable":
                    other_healthy = sum(
                        1
                        for m in members
                        if m.get("id") != member.get("id")
                        and m.get("status") == "enable"
                        and m.get("health") in {"up", "healthy", "ok", "enable"}
                    )
                    if other_healthy == 0:
                        blocked.append(
                            f"Cannot disable the only healthy active member in pool '{pool_name}'."
                        )
                        prechecks.append({"name": "last_active_member_guard", "status": "FAIL"})
                    else:
                        prechecks.append({"name": "last_active_member_guard", "status": "PASS"})

        status = ChangeItemStatus.BLOCKED.value if blocked else ChangeItemStatus.PLANNED.value
        rollback = (
            {
                "capability": capability,
                "parameters": {
                    "pool_name": pool_name,
                    "member_ip": member_ip,
                    "status": member.get("status"),
                },
            }
            if not blocked and member is not None
            else None
        )
        return [
            self._item(
                plan,
                task,
                device,
                action,
                "waf_pool_member",
                f"{pool_name}:{member_ip}",
                member,
                params,
                status,
                " ".join(blocked) or (task.original_prompt or "Requested WAF pool member update"),
                prechecks,
                risk=self._risk(capability),
                rollback_metadata=rollback,
            )
        ]

    async def _plan_waf_ip_list(
        self, plan: ChangePlan, task: Task, device: Device, action: TaskAction
    ) -> list[ChangeItem]:
        from app.devices.fortiweb.driver import FortiWebDriver

        capability = action.capability_name
        params = action.parameters_json
        list_name = str(params.get("list_name", "default"))
        ip = str(params.get("ip", ""))
        entry_type = str(params.get("entry_type", "black-ip"))

        entries: list[dict[str, Any]] = []
        collect_error: NetcomplyError | None = None
        try:
            driver, _ = await open_device_driver(self.session, device)
            try:
                if isinstance(driver, FortiWebDriver):
                    entries = await driver.get_waf_ip_list(list_name)
            finally:
                await driver.close()
        except NetcomplyError as exc:
            collect_error = exc

        existing = next((e for e in entries if e.get("ip") == ip), None)
        blocked: list[str] = []
        prechecks: list[dict[str, Any]] = [
            {"name": "device_not_protected", "status": "FAIL" if device.protected else "PASS"}
        ]
        if collect_error is not None:
            blocked.append(f"device_unreachable: {collect_error.code.value}")
        if device.protected:
            blocked.append(
                f"Device '{device.hostname}' is protected"
                + (f" ({device.protected_reason})." if device.protected_reason else ".")
            )
        if (
            capability == "waf.ip_list.add"
            and entry_type == "black-ip"
            and ip.split("/")[0] == str(device.management_ip)
        ):
            blocked.append("Refusing to blacklist the device's own management IP.")
            prechecks.append({"name": "management_ip_untouched", "status": "FAIL"})

        if collect_error is None:
            if capability == "waf.ip_list.remove" and existing is None:
                return [
                    self._item(
                        plan,
                        task,
                        device,
                        action,
                        "waf_ip_list",
                        f"{list_name}:{ip}",
                        None,
                        {"absent": True},
                        ChangeItemStatus.NO_CHANGE.value,
                        "IP entry is not present in the WAF IP list.",
                        prechecks,
                    )
                ]
            if capability == "waf.ip_list.add" and existing is not None:
                if existing.get("type") == entry_type:
                    return [
                        self._item(
                            plan,
                            task,
                            device,
                            action,
                            "waf_ip_list",
                            f"{list_name}:{ip}",
                            existing,
                            params,
                            ChangeItemStatus.NO_CHANGE.value,
                            "IP entry already exists in the WAF IP list.",
                            prechecks,
                        )
                    ]
                blocked.append(
                    f"IP '{ip}' already exists in '{list_name}' as '{existing.get('type')}'."
                )

        status = ChangeItemStatus.BLOCKED.value if blocked else ChangeItemStatus.PLANNED.value
        rollback: dict[str, Any] | None = None
        if not blocked:
            if capability == "waf.ip_list.add":
                rollback = {
                    "capability": "waf.ip_list.remove",
                    "parameters": {"list_name": list_name, "ip": ip},
                }
            elif existing is not None:
                rollback = {
                    "capability": "waf.ip_list.add",
                    "parameters": {
                        "list_name": list_name,
                        "ip": ip,
                        "entry_type": existing.get("type", "black-ip"),
                    },
                }
        return [
            self._item(
                plan,
                task,
                device,
                action,
                "waf_ip_list",
                f"{list_name}:{ip}",
                existing,
                params if capability == "waf.ip_list.add" else {"absent": True, **params},
                status,
                " ".join(blocked) or (task.original_prompt or "Requested WAF IP list change"),
                prechecks,
                risk=self._risk(capability),
                rollback_metadata=rollback,
            )
        ]

    async def _plan_waf_policy_status(
        self, plan: ChangePlan, task: Task, device: Device, action: TaskAction
    ) -> list[ChangeItem]:
        from app.devices.fortiweb.driver import FortiWebDriver

        capability = action.capability_name
        params = action.parameters_json
        name = str(params.get("name", ""))
        target_status = str(params.get("status", ""))

        policies: list[dict[str, Any]] = []
        collect_error: NetcomplyError | None = None
        try:
            driver, _ = await open_device_driver(self.session, device)
            try:
                if isinstance(driver, FortiWebDriver):
                    policies = await driver.get_waf_policies()
            finally:
                await driver.close()
        except NetcomplyError as exc:
            collect_error = exc

        existing = next((p for p in policies if p.get("name") == name), None)
        blocked: list[str] = []
        prechecks: list[dict[str, Any]] = [
            {"name": "device_not_protected", "status": "FAIL" if device.protected else "PASS"}
        ]
        if collect_error is not None:
            blocked.append(f"device_unreachable: {collect_error.code.value}")
        if device.protected:
            blocked.append(
                f"Device '{device.hostname}' is protected"
                + (f" ({device.protected_reason})." if device.protected_reason else ".")
            )
        if collect_error is None:
            if existing is None:
                blocked.append(f"WAF policy '{name}' was not found.")
                prechecks.append({"name": "policy_exists", "status": "FAIL"})
            else:
                prechecks.append({"name": "policy_exists", "status": "PASS"})
                if existing.get("status") == target_status:
                    return [
                        self._item(
                            plan,
                            task,
                            device,
                            action,
                            "waf_policy",
                            name,
                            existing,
                            params,
                            ChangeItemStatus.NO_CHANGE.value,
                            "WAF policy already has the requested status.",
                            prechecks,
                        )
                    ]

        status = ChangeItemStatus.BLOCKED.value if blocked else ChangeItemStatus.PLANNED.value
        rollback = (
            {
                "capability": capability,
                "parameters": {"name": name, "status": existing.get("status")},
            }
            if not blocked and existing is not None
            else None
        )
        return [
            self._item(
                plan,
                task,
                device,
                action,
                "waf_policy",
                name,
                existing,
                params,
                status,
                " ".join(blocked) or (task.original_prompt or "Requested WAF policy update"),
                prechecks,
                risk=self._risk(capability),
                rollback_metadata=rollback,
            )
        ]

    async def _plan_service_set(
        self, plan: ChangePlan, task: Task, device: Device, action: TaskAction
    ) -> list[ChangeItem]:
        blocked: list[str] = []
        if device.protected:
            blocked.append(
                f"Device '{device.hostname}' is protected"
                + (f" ({device.protected_reason})." if device.protected_reason else ".")
            )
        capability = action.capability_name
        status = ChangeItemStatus.BLOCKED.value if blocked else ChangeItemStatus.PLANNED.value
        return [
            self._item(
                plan,
                task,
                device,
                action,
                "device",
                device.hostname,
                None,
                action.parameters_json,
                status,
                " ".join(blocked) or (task.original_prompt or "Requested change"),
                [
                    {
                        "name": "device_not_protected",
                        "status": "FAIL" if device.protected else "PASS",
                    }
                ],
                risk=self._risk(capability),
            )
        ]

    async def _plan_errdisable_recovery(
        self, plan: ChangePlan, task: Task, device: Device, action: TaskAction
    ) -> list[ChangeItem]:
        return await self._plan_interface_change(plan, task, device, action)

    async def _plan_port_security(
        self, plan: ChangePlan, task: Task, device: Device, action: TaskAction
    ) -> list[ChangeItem]:
        return await self._plan_interface_change(plan, task, device, action)

    async def _plan_span(
        self, plan: ChangePlan, task: Task, device: Device, action: TaskAction
    ) -> list[ChangeItem]:
        """SPAN sessions are device-scope config (like service setters)."""
        blocked: list[str] = []
        if device.protected:
            blocked.append(
                f"Device '{device.hostname}' is protected"
                + (f" ({device.protected_reason})." if device.protected_reason else ".")
            )
        session = action.parameters_json.get("session")
        status = ChangeItemStatus.BLOCKED.value if blocked else ChangeItemStatus.PLANNED.value
        return [
            self._item(
                plan,
                task,
                device,
                action,
                "span",
                str(session),
                None,
                action.parameters_json,
                status,
                " ".join(blocked) or (task.original_prompt or "Requested change"),
                [
                    {
                        "name": "device_not_protected",
                        "status": "FAIL" if device.protected else "PASS",
                    }
                ],
                risk=self._risk(action.capability_name),
            )
        ]

    async def _plan_address(
        self, plan: ChangePlan, task: Task, device: Device, action: TaskAction
    ) -> list[ChangeItem]:
        """Firewall address objects are device-scope writes (like VLANs)."""
        capability = action.capability_name
        name = action.parameters_json.get("name", "")

        existing: dict | None = None
        collect_error: NetcomplyError | None = None
        try:
            driver, _ = await open_device_driver(self.session, device)
            try:
                existing = await driver.get_address(name)
            finally:
                await driver.close()
        except NetcomplyError as exc:
            collect_error = exc

        blocked: list[str] = []
        if collect_error is not None:
            blocked.append(f"device_unreachable: {collect_error.code.value}")
        if device.protected:
            blocked.append(
                f"Device '{device.hostname}' is protected"
                + (f" ({device.protected_reason})." if device.protected_reason else ".")
            )

        if capability == "address.delete" and existing is None and collect_error is None:
            return [
                self._item(
                    plan,
                    task,
                    device,
                    action,
                    "address",
                    name,
                    None,
                    {"absent": True},
                    ChangeItemStatus.NO_CHANGE.value,
                    "Address object does not exist.",
                    [],
                )
            ]
        if capability == "address.create" and existing is not None:
            return [
                self._item(
                    plan,
                    task,
                    device,
                    action,
                    "address",
                    name,
                    {"subnet": existing.get("subnet")},
                    action.parameters_json,
                    ChangeItemStatus.NO_CHANGE.value,
                    "Address object already exists.",
                    [],
                )
            ]

        status = ChangeItemStatus.BLOCKED.value if blocked else ChangeItemStatus.PLANNED.value
        proposed = action.parameters_json if capability == "address.create" else {"absent": True}
        addr_rollback: dict[str, Any] | None = None
        if status == ChangeItemStatus.PLANNED.value:
            if capability == "address.create" and existing is None:
                addr_rollback = {"capability": "address.delete", "name": name}
            elif capability == "address.delete" and existing is not None and existing.get("subnet"):
                addr_rollback = {
                    "capability": "address.create",
                    "name": name,
                    "subnet": str(existing["subnet"]),
                }
                if existing.get("comment"):
                    addr_rollback["comment"] = str(existing["comment"])
        return [
            self._item(
                plan,
                task,
                device,
                action,
                "address",
                name,
                {"subnet": existing.get("subnet")} if existing else None,
                proposed,
                status,
                " ".join(blocked) or (task.original_prompt or "Requested change"),
                [
                    {
                        "name": "device_not_protected",
                        "status": "FAIL" if device.protected else "PASS",
                    }
                ],
                risk=self._risk(capability),
                rollback_metadata=addr_rollback,
            )
        ]

    async def _plan_firewall_policy(
        self, plan: ChangePlan, task: Task, device: Device, action: TaskAction
    ) -> list[ChangeItem]:
        """FortiOS policy writes: device-scope, with two extra guards beyond
        the standard protected check:
        1. the policy must not name the interface carrying our management
           session (srcintf/dstintf), and
        2. name collisions must resolve to a deterministic outcome
           (identical fields → NO_CHANGE; different fields → BLOCKED).
        """
        from app.devices.fortios.driver import FortiOSDriver

        capability = action.capability_name
        params = action.parameters_json
        name = params.get("name", "")

        existing: list[dict] = []
        mgmt_interface: str | None = None
        collect_error: NetcomplyError | None = None
        try:
            driver, _ = await open_device_driver(self.session, device)
            try:
                if isinstance(driver, FortiOSDriver):
                    existing = await driver.find_policies_by_name(name)
                    mgmt_interface = await driver.find_interface_by_ip(str(device.management_ip))
            finally:
                await driver.close()
        except NetcomplyError as exc:
            collect_error = exc

        blocked: list[str] = []
        prechecks: list[dict[str, Any]] = []
        if collect_error is not None:
            blocked.append(f"device_unreachable: {collect_error.code.value}")
        if device.protected:
            blocked.append(
                f"Device '{device.hostname}' is protected"
                + (f" ({device.protected_reason})." if device.protected_reason else ".")
            )
        prechecks.append(
            {"name": "device_not_protected", "status": "FAIL" if device.protected else "PASS"}
        )

        # Management-plane guard: never let a policy reference the interface
        # our own management session rides on.
        named_interfaces = set(params.get("src_interfaces", [])) | set(
            params.get("dst_interfaces", [])
        )
        if mgmt_interface and mgmt_interface in named_interfaces:
            blocked.append(
                f"Policy references the management interface '{mgmt_interface}' "
                f"(holds {device.management_ip})."
            )
            prechecks.append({"name": "management_interface_untouched", "status": "FAIL"})
        else:
            prechecks.append({"name": "management_interface_untouched", "status": "PASS"})

        if capability == "firewall.policy.create":
            if len(existing) > 1:
                blocked.append(f"Multiple policies named '{name}' exist (ambiguous).")
            elif existing:
                same = FortiOSDriver._policy_core(existing[0]) == FortiOSDriver._policy_core(
                    _policy_params_as_row(params)
                )
                if same:
                    return [
                        self._item(
                            plan,
                            task,
                            device,
                            action,
                            "firewall_policy",
                            name,
                            existing[0],
                            params,
                            ChangeItemStatus.NO_CHANGE.value,
                            "An identical policy with this name already exists.",
                            prechecks,
                        )
                    ]
                blocked.append(
                    f"A policy named '{name}' exists with different fields (POLICY_CONFLICT)."
                )
        else:  # delete / set_status
            if not existing and collect_error is None:
                return [
                    self._item(
                        plan,
                        task,
                        device,
                        action,
                        "firewall_policy",
                        name,
                        None,
                        {"absent": True} if capability == "firewall.policy.delete" else params,
                        ChangeItemStatus.NO_CHANGE.value,
                        "No policy with this name exists.",
                        prechecks,
                    )
                ]
            if len(existing) > 1:
                blocked.append(f"Multiple policies named '{name}' exist (ambiguous).")
            elif existing and capability == "firewall.policy.set_status":
                current_status = "enable" if existing[0].get("status") == "enable" else "disable"
                if current_status == params.get("status"):
                    return [
                        self._item(
                            plan,
                            task,
                            device,
                            action,
                            "firewall_policy",
                            name,
                            existing[0],
                            params,
                            ChangeItemStatus.NO_CHANGE.value,
                            "Policy already has the requested status.",
                            prechecks,
                        )
                    ]

        status = ChangeItemStatus.BLOCKED.value if blocked else ChangeItemStatus.PLANNED.value
        before = existing[0] if existing else None
        proposed = params if capability != "firewall.policy.delete" else {"absent": True}
        fw_rollback: dict[str, Any] | None = None
        if status == ChangeItemStatus.PLANNED.value:
            if capability == "firewall.policy.create" and not existing:
                fw_rollback = {"capability": "firewall.policy.delete", "name": name}
            elif capability == "firewall.policy.set_status" and existing:
                prev = "enable" if existing[0].get("status") == "enable" else "disable"
                fw_rollback = {
                    "capability": "firewall.policy.set_status",
                    "name": name,
                    "status": prev,
                }
            elif capability == "firewall.policy.delete" and existing:
                row = existing[0]
                src_if = [
                    str(x.get("name"))
                    for x in (row.get("srcintf") or [])
                    if isinstance(x, dict) and x.get("name")
                ]
                dst_if = [
                    str(x.get("name"))
                    for x in (row.get("dstintf") or [])
                    if isinstance(x, dict) and x.get("name")
                ]
                src_ad = [
                    str(x.get("name"))
                    for x in (row.get("srcaddr") or [])
                    if isinstance(x, dict) and x.get("name")
                ]
                dst_ad = [
                    str(x.get("name"))
                    for x in (row.get("dstaddr") or [])
                    if isinstance(x, dict) and x.get("name")
                ]
                svcs = [
                    str(x.get("name"))
                    for x in (row.get("service") or [])
                    if isinstance(x, dict) and x.get("name")
                ]
                act = str(row.get("action") or "deny").lower()
                if src_if and dst_if and src_ad and dst_ad and svcs and act in {"accept", "deny"}:
                    fw_rollback = {
                        "capability": "firewall.policy.create",
                        "name": name,
                        "src_interfaces": src_if,
                        "dst_interfaces": dst_if,
                        "src_addresses": src_ad,
                        "dst_addresses": dst_ad,
                        "services": svcs,
                        "action": act,
                        "status": "enable" if row.get("status") == "enable" else "disable",
                        "nat": str(row.get("nat") or "").lower() == "enable",
                    }
        return [
            self._item(
                plan,
                task,
                device,
                action,
                "firewall_policy",
                name,
                before,
                proposed,
                status,
                " ".join(blocked) or (task.original_prompt or "Requested change"),
                prechecks,
                risk=self._risk(capability),
                rollback_metadata=fw_rollback,
            )
        ]

    async def _plan_address_group(
        self, plan: ChangePlan, task: Task, device: Device, action: TaskAction
    ) -> list[ChangeItem]:
        """Address groups: device-scope; members must already exist."""
        capability = action.capability_name
        name = action.parameters_json.get("name", "")
        members = [str(m) for m in action.parameters_json.get("members", [])]

        existing: dict | None = None
        missing_members: list[str] = []
        collect_error: NetcomplyError | None = None
        try:
            driver, _ = await open_device_driver(self.session, device)
            try:
                existing = await driver.get_address_group(name)
                if capability == "address_group.create":
                    for member in members:
                        if await driver.get_address(member) is None:
                            missing_members.append(member)
            finally:
                await driver.close()
        except NetcomplyError as exc:
            collect_error = exc

        blocked: list[str] = []
        if collect_error is not None:
            blocked.append(f"device_unreachable: {collect_error.code.value}")
        if device.protected:
            blocked.append(
                f"Device '{device.hostname}' is protected"
                + (f" ({device.protected_reason})." if device.protected_reason else ".")
            )
        if missing_members:
            blocked.append(
                "Address objects do not exist: " + ", ".join(sorted(missing_members)) + "."
            )

        if capability == "address_group.delete" and existing is None and collect_error is None:
            return [
                self._item(
                    plan,
                    task,
                    device,
                    action,
                    "address_group",
                    name,
                    None,
                    {"absent": True},
                    ChangeItemStatus.NO_CHANGE.value,
                    "Address group does not exist.",
                    [],
                )
            ]
        if capability == "address_group.create" and existing is not None:
            current = sorted(
                str(m.get("name")) for m in (existing.get("member") or []) if isinstance(m, dict)
            )
            if current == sorted(members):
                return [
                    self._item(
                        plan,
                        task,
                        device,
                        action,
                        "address_group",
                        name,
                        {"members": current},
                        action.parameters_json,
                        ChangeItemStatus.NO_CHANGE.value,
                        "Address group already exists with these members.",
                        [],
                    )
                ]
            blocked.append(f"Address group '{name}' exists with different members.")

        status = ChangeItemStatus.BLOCKED.value if blocked else ChangeItemStatus.PLANNED.value
        proposed = (
            action.parameters_json if capability == "address_group.create" else {"absent": True}
        )
        prior_members = (
            sorted(
                str(m.get("name"))
                for m in (existing.get("member") or [])
                if isinstance(m, dict) and m.get("name")
            )
            if existing
            else []
        )
        grp_rollback: dict[str, Any] | None = None
        if status == ChangeItemStatus.PLANNED.value:
            if capability == "address_group.create" and existing is None:
                grp_rollback = {"capability": "address_group.delete", "name": name}
            elif capability == "address_group.delete" and existing is not None and prior_members:
                grp_rollback = {
                    "capability": "address_group.create",
                    "name": name,
                    "members": prior_members,
                }
        return [
            self._item(
                plan,
                task,
                device,
                action,
                "address_group",
                name,
                ({"members": prior_members} if existing else None),
                proposed,
                status,
                " ".join(blocked) or (task.original_prompt or "Requested change"),
                [
                    {
                        "name": "device_not_protected",
                        "status": "FAIL" if device.protected else "PASS",
                    }
                ]
                + [
                    {
                        "name": "members_exist",
                        "status": "FAIL" if missing_members else "PASS",
                    }
                ],
                risk=self._risk(capability),
                rollback_metadata=grp_rollback,
            )
        ]

    async def _plan_server_power(
        self, plan: ChangePlan, task: Task, device: Device, action: TaskAction
    ) -> list[ChangeItem]:
        capability = action.capability_name
        desired = "On" if capability == "server.power_on" else "Off"
        expected = "Off" if capability == "server.power_on" else "On"
        current: str | None = None
        collect_error: NetcomplyError | None = None
        try:
            driver, _ = await open_device_driver(self.session, device)
            try:
                current = await driver.get_power_state()
            finally:
                await driver.close()
        except NetcomplyError as exc:
            collect_error = exc

        blocked: list[str] = []
        prechecks: list[dict[str, str]] = [
            {"name": "device_not_protected", "status": "FAIL" if device.protected else "PASS"}
        ]
        if device.protected:
            blocked.append(
                f"Device '{device.hostname}' is protected"
                + (f" ({device.protected_reason})." if device.protected_reason else ".")
            )
        if collect_error is not None:
            blocked.append(f"device_unreachable: {collect_error.code.value}")
            prechecks.append({"name": "power_state_reachable", "status": "FAIL"})
        else:
            prechecks.append({"name": "power_state_reachable", "status": "PASS"})

        if collect_error is None and current is not None:
            if current.casefold() == desired.casefold():
                return [
                    self._item(
                        plan,
                        task,
                        device,
                        action,
                        "server_power",
                        "power",
                        {"power_state": current},
                        {"power_state": desired},
                        ChangeItemStatus.NO_CHANGE.value,
                        f"Server is already powered {desired.lower()}.",
                        prechecks,
                        risk=self._risk(capability),
                    )
                ]
            if current.casefold() != expected.casefold():
                blocked.append(
                    f"Server power state is {current}; expected {expected} for this action."
                )
                prechecks.append({"name": "power_state_expected", "status": "FAIL"})
            else:
                prechecks.append({"name": "power_state_expected", "status": "PASS"})

        status = ChangeItemStatus.BLOCKED.value if blocked else ChangeItemStatus.PLANNED.value
        rollback: dict[str, Any] | None = None
        if status == ChangeItemStatus.PLANNED.value:
            inverse = "server.power_off" if capability == "server.power_on" else "server.power_on"
            rollback = {"capability": inverse}
        return [
            self._item(
                plan,
                task,
                device,
                action,
                "server_power",
                "power",
                {"power_state": current} if current is not None else None,
                {"power_state": desired},
                status,
                " ".join(blocked) or (task.original_prompt or "Requested change"),
                prechecks,
                risk=self._risk(capability),
                rollback_metadata=rollback,
            )
        ]

    async def _plan_interface_change(
        self, plan: ChangePlan, task: Task, device: Device, action: TaskAction
    ) -> list[ChangeItem]:
        interface_name = action.parameters_json.get("interface", "")
        interface: InterfaceState | None = None
        collect_error: NetcomplyError | None = None
        capability = action.capability_name

        try:
            driver, _ = await open_device_driver(self.session, device)
            try:
                interface = await driver.get_interface(interface_name)
            finally:
                await driver.close()
        except NetcomplyError as exc:
            collect_error = exc

        # Safety: shutdown, set_vlan and set_mode use the full blocking matrix
        # (all change forwarding behavior); no_shutdown, set_description and
        # config-only writes block on protected devices and missing interfaces
        # only. Portfast also uses the full matrix — enabling it on a trunk or
        # uplink is a loop risk, exactly what the matrix blocks.
        if capability in {
            "interface.shutdown",
            "interface.set_vlan",
            "interface.set_mode",
            "spanningtree.portfast",
        }:
            evaluation = evaluate_interface_shutdown(device, interface)
        else:
            evaluation = self._evaluate_non_shutdown(device, interface)

        # set_trunk_vlans inverts the usual matrix: it REQUIRES a trunk.
        if (
            capability == "interface.set_trunk_vlans"
            and interface is not None
            and interface.mode != "trunk"
        ):
            evaluation = type(evaluation)(
                blocked=True,
                block_reasons=evaluation.block_reasons + ("Interface is not a trunk.",),
                prechecks=evaluation.prechecks
                + ({"name": "interface_is_trunk", "status": "FAIL"},),
            )
        elif capability == "interface.set_trunk_vlans":
            evaluation = type(evaluation)(
                blocked=evaluation.blocked,
                block_reasons=evaluation.block_reasons,
                prechecks=evaluation.prechecks
                + ({"name": "interface_is_trunk", "status": "PASS"},),
            )
        item_risk = assess_interface_item(
            device, interface, capability, self._capability_metadata[capability].risk
        )

        proposed = self._proposed_state(capability, action.parameters_json)

        if collect_error is not None:
            status = ChangeItemStatus.BLOCKED.value
            reason = f"Pre-check failed: {collect_error.message}"
            evaluation = type(evaluation)(  # keep prechecks visible
                blocked=True,
                block_reasons=(f"device_unreachable: {collect_error.code.value}",),
                prechecks=evaluation.prechecks + ({"name": "device_reachable", "status": "FAIL"},),
            )
        elif interface is not None and self._already_in_desired_state(
            capability, interface, action
        ):
            status = ChangeItemStatus.NO_CHANGE.value
            reason = "Interface already matches the requested state."
        elif evaluation.blocked:
            status = ChangeItemStatus.BLOCKED.value
            reason = " ".join(evaluation.block_reasons)
        else:
            status = ChangeItemStatus.PLANNED.value
            reason = task.original_prompt or "Requested change"

        before = (
            {
                "admin_status": interface.admin_status,
                "oper_status": interface.oper_status,
                "mode": interface.mode,
                "description": interface.description,
                "shutdown_block_reason": interface.shutdown_block_reason,
            }
            if interface
            else None
        )
        rollback: dict[str, Any] | None = None
        if status == ChangeItemStatus.PLANNED.value and interface is not None:
            # Only generate rollback when a reliable inverse exists (RB-001/002/003).
            if capability == "interface.shutdown" and interface.admin_status == "up":
                rollback = {
                    "capability": "interface.no_shutdown",
                    "interface": interface.short_name,
                }
            elif capability == "interface.no_shutdown" and interface.admin_status == "down":
                rollback = {"capability": "interface.shutdown", "interface": interface.short_name}
            elif capability == "interface.set_description" and interface.description:
                rollback = {
                    "capability": "interface.set_description",
                    "interface": interface.short_name,
                    "description": interface.description,
                }
            elif capability == "interface.set_vlan" and interface.access_vlan is not None:
                rollback = {
                    "capability": "interface.set_vlan",
                    "interface": interface.short_name,
                    "vlan_id": interface.access_vlan,
                }
            elif capability == "interface.set_mode" and interface.mode in {"access", "trunk"}:
                rollback = {
                    "capability": "interface.set_mode",
                    "interface": interface.short_name,
                    "mode": interface.mode,
                }
            elif (
                capability == "interface.set_speed_duplex"
                and interface.speed_mbps in {10, 100, 1000}
                and interface.duplex in {"full", "half"}
            ):
                rollback = {
                    "capability": "interface.set_speed_duplex",
                    "interface": interface.short_name,
                    "speed": str(interface.speed_mbps),
                    "duplex": interface.duplex,
                }

        item = ChangeItem(
            change_plan_id=plan.id,
            device_id=device.id,
            action_id=action.id,
            resource_type="interface",
            resource_id=interface_name,
            capability_name=capability,
            before_state_json=before,
            proposed_state_json=proposed,
            prechecks_json=list(evaluation.prechecks),
            risk=item_risk.value,
            status=status,
            reason=reason,
            rollback_metadata_json=rollback,
        )
        self.session.add(item)
        await self.session.flush()
        return [item]

    @staticmethod
    def _proposed_state(capability: str, parameters: dict) -> dict:
        if capability == "interface.shutdown":
            return {"admin_status": "down"}
        if capability == "interface.no_shutdown":
            return {"admin_status": "up"}
        if capability == "interface.set_description":
            return {"description": parameters.get("description", "")}
        if capability == "interface.set_vlan":
            return {"access_vlan": parameters.get("vlan_id")}
        if capability == "port_security.set_max":
            return {"maximum": parameters.get("maximum")}
        if capability == "port_security.set":
            return {
                "enabled": parameters.get("enabled", True),
                "maximum": parameters.get("maximum"),
                "violation": parameters.get("violation"),
            }
        if capability == "interface.set_speed_duplex":
            return {
                "speed": parameters.get("speed"),
                "duplex": parameters.get("duplex"),
            }
        if capability == "interface.clear_counters":
            return {"counters_cleared": True}
        if capability == "interface.set_voice_vlan":
            return {"voice_vlan": parameters.get("vlan_id")}
        if capability == "interface.set_mode":
            return {"mode": parameters.get("mode")}
        if capability == "spanningtree.portfast":
            return {"portfast": parameters.get("enabled", True)}
        if capability == "storm_control.set":
            return {"broadcast": parameters.get("broadcast")}
        if capability == "interface.set_trunk_vlans":
            return {"allowed_vlans": sorted(parameters.get("vlans", []))}
        if capability == "cdp.set":
            return {"cdp": parameters.get("enabled", True)}
        if capability == "lldp.set":
            return {"lldp": parameters.get("enabled", True)}
        return {}

    @staticmethod
    def _already_in_desired_state(
        capability: str, interface: InterfaceState, action: TaskAction
    ) -> bool:
        if capability == "interface.shutdown":
            return interface.admin_status == "down"
        if capability == "interface.no_shutdown":
            return interface.admin_status == "up"
        if capability == "interface.set_description":
            return interface.description == action.parameters_json.get("description")
        if capability == "interface.set_vlan":
            return interface.access_vlan == action.parameters_json.get("vlan_id")
        if capability == "interface.set_speed_duplex":
            # 'auto' is not observable in normalized state — always apply it.
            speed = action.parameters_json.get("speed")
            duplex = action.parameters_json.get("duplex")
            if speed and speed != "auto" and interface.speed_mbps != int(speed):
                return False
            if duplex and duplex != "auto" and interface.duplex != duplex:
                return False
            concrete = (speed and speed != "auto") or (duplex and duplex != "auto")
            return bool(concrete)
        if capability == "interface.set_mode":
            return interface.mode == action.parameters_json.get("mode")
        return False

    @staticmethod
    def _evaluate_non_shutdown(device: Device, interface: InterfaceState | None):
        """no_shutdown / set_description safety: protected devices and missing
        interfaces block; trunk/uplink flags do not (nothing is disconnected)."""
        from app.safety.interface_safety import SafetyEvaluation

        prechecks = []
        reasons = []
        exists = interface is not None
        prechecks.append({"name": "interface_exists", "status": "PASS" if exists else "FAIL"})
        if not exists:
            reasons.append("Interface does not exist on the device.")
        if device.protected:
            prechecks.append({"name": "device_not_protected", "status": "FAIL"})
            reasons.append(
                f"Device '{device.hostname}' is protected"
                + (f" ({device.protected_reason})." if device.protected_reason else ".")
            )
        else:
            prechecks.append({"name": "device_not_protected", "status": "PASS"})
        return SafetyEvaluation(
            blocked=bool(reasons), block_reasons=tuple(reasons), prechecks=tuple(prechecks)
        )

    @staticmethod
    def _plan_risk(items: list[ChangeItem], device_count: int) -> str:
        from app.core.enums import RiskLevel

        return assess_plan(
            [RiskLevel(i.risk) for i in items],
            device_count=device_count,
            item_count=len(items),
        ).value
