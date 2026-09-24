"""Change planning service (ARCHITECTURE.md §6.6, PRD §16).

Turns a validated CHANGE task into a persisted, versioned plan with current
state, proposed state, pre-checks, per-item risk, and rollback metadata.
Runs inside the TaskRunner (ADR-0007) — planning touches devices.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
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
from app.safety.risk import assess_plan, assess_shutdown_item

log = get_logger(__name__)


class PlanningService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.audit = AuditService(session)

    async def build_plan(self, task: Task) -> ChangePlan:
        targets = (
            (
                await self.session.execute(
                    select(TaskTarget).where(TaskTarget.task_id == task.id)
                )
            )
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
            expires_at=datetime.now(UTC)
            + timedelta(minutes=get_settings().write_plan_ttl_minutes),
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
            "actionable": sum(
                1 for i in items if i.status == ChangeItemStatus.PLANNED.value
            ),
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
        if action.capability_name in {
            "interface.shutdown",
            "interface.no_shutdown",
            "interface.set_description",
        }:
            return await self._plan_interface_change(plan, task, device, action)
        raise NetcomplyError(
            f"No planner for capability {action.capability_name}.",
            details={"capability": action.capability_name},
        )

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

        # Safety: shutdown uses the full blocking matrix; no_shutdown and
        # set_description block on protected devices and missing interfaces
        # only (bringing an interface up or labeling it does not disconnect
        # anything that was previously up).
        if capability == "interface.shutdown":
            evaluation = evaluate_interface_shutdown(device, interface)
        else:
            evaluation = self._evaluate_non_shutdown(device, interface)
        item_risk = assess_shutdown_item(device, interface)

        proposed = self._proposed_state(capability, action.parameters_json)

        if collect_error is not None:
            status = ChangeItemStatus.BLOCKED.value
            reason = f"Pre-check failed: {collect_error.message}"
            evaluation = type(evaluation)(  # keep prechecks visible
                blocked=True,
                block_reasons=(f"device_unreachable: {collect_error.code.value}",),
                prechecks=evaluation.prechecks
                + ({"name": "device_reachable", "status": "FAIL"},),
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
            }
            if interface
            else None
        )
        rollback = None
        if status == ChangeItemStatus.PLANNED.value and interface is not None:
            # Only generate rollback when a reliable inverse exists (RB-001/002/003).
            if capability == "interface.shutdown" and interface.admin_status == "up":
                rollback = {
                    "capability": "interface.no_shutdown",
                    "interface": interface.short_name,
                }
            elif capability == "interface.no_shutdown" and interface.admin_status == "down":
                rollback = {"capability": "interface.shutdown", "interface": interface.short_name}
            elif capability == "interface.set_description":
                rollback = {
                    "capability": "interface.set_description",
                    "interface": interface.short_name,
                    "description": interface.description or "",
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
