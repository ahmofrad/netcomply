"""Auto-approval policy (PRD §17a APR-006, ADR-0008).

Deterministic backend policy — never an AI decision. When enabled via
NETCOMPLY_AUTO_APPROVE (comma-separated capability names), a change plan is
auto-approved only when ALL of the following hold:

- every actionable (non-NO_CHANGE, non-BLOCKED) item's capability is on the
  configured allow-list;
- the plan's overall risk is LOW;
- no targeted device is protected;
- the plan has at least one actionable item (all-NO_CHANGE plans short-circuit
  to SUCCESS earlier and never reach this path).

The plan is still persisted and inspectable exactly like a human-approved one;
the only difference is who (or what) flipped the state, and that is recorded
in the audit trail as task.auto_approved with the policy basis.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.capabilities import registry as capability_registry
from app.core.enums import (
    ApprovalDecision,
    AuditEventType,
    ChangeItemStatus,
    ChangePlanStatus,
    RiskLevel,
    TaskStatus,
)
from app.core.errors import NetcomplyError
from app.models.inventory import Device
from app.models.planning import Approval, ChangeItem
from app.models.tasks import Task
from app.tasks.state import validate_transition


def parse_auto_approve_setting(raw: str) -> frozenset[str]:
    """Parse NETCOMPLY_AUTO_APPROVE into a capability-name set. Empty = off."""
    return frozenset(name.strip() for name in (raw or "").split(",") if name.strip())


class AutoApprovalPolicy:
    def __init__(self, session: AsyncSession, allowed_capabilities: frozenset[str]) -> None:
        self.session = session
        self.allowed = allowed_capabilities
        self.audit = AuditService(session)

    def is_enabled(self) -> bool:
        return bool(self.allowed)

    def _actionable_items(self, items: list[ChangeItem]) -> list[ChangeItem]:
        return [
            item
            for item in items
            if item.status not in (ChangeItemStatus.NO_CHANGE.value, ChangeItemStatus.BLOCKED.value)
        ]

    async def _plan_items(self, plan) -> list[ChangeItem]:
        """Load the plan's items explicitly.

        The runner's planning path does not guarantee `plan.items` is eagerly
        loaded, and lazy-loading it inside an async session raises
        MissingGreenlet. A direct query is safe in every call context.
        """
        result = await self.session.execute(
            select(ChangeItem).where(ChangeItem.change_plan_id == plan.id)
        )
        return list(result.scalars().all())

    async def evaluate(self, task: Task, plan) -> bool:
        """Auto-approve the plan if policy allows it. Returns True if the plan
        was approved (task left in APPROVED); False leaves state untouched."""
        if not self.is_enabled():
            return False
        if plan.risk != RiskLevel.LOW.value:
            return False

        items = self._actionable_items(await self._plan_items(plan))
        if not items:
            return False

        for item in items:
            capability_name = item.capability_name
            if capability_name not in self.allowed:
                return False
            # The capability must still exist and be a registered write with
            # LOW risk — an allow-list entry that drifted from the registry
            # fails closed.
            try:
                capability = capability_registry.get(capability_name)
            except NetcomplyError:
                return False
            if capability.access != "write" or capability.risk != RiskLevel.LOW:
                return False

        # No protected device may be touched by an auto-approved plan.
        device_ids = {item.device_id for item in items}
        rows = (
            (await self.session.execute(select(Device).where(Device.id.in_(device_ids))))
            .scalars()
            .all()
        )
        if any(device.protected for device in rows):
            return False

        return True

    async def apply(self, task: Task, plan) -> bool:
        """Evaluate and, if allowed, mark the plan approved and task APPROVED
        with a distinguishing audit event. Commit is the caller's job."""
        if not await self.evaluate(task, plan):
            return False
        if TaskStatus(task.status) != TaskStatus.AWAITING_APPROVAL:
            return False

        approval = Approval(
            task_id=task.id,
            change_plan_id=plan.id,
            plan_version=plan.version,
            approver_id=None,  # no human — policy approval, recorded as such
            decision=ApprovalDecision.APPROVED.value,
            comment="Auto-approved by policy (NETCOMPLY_AUTO_APPROVE).",
        )
        self.session.add(approval)
        plan.status = ChangePlanStatus.APPROVED.value
        validate_transition(TaskStatus.AWAITING_APPROVAL, TaskStatus.APPROVED)
        task.status = TaskStatus.APPROVED.value
        await self.audit.record(
            AuditEventType.TASK_AUTO_APPROVED,
            task_id=task.id,
            metadata={
                "plan_id": str(plan.id),
                "plan_version": plan.version,
                "policy": "auto_approve",
                "capabilities": sorted(self.allowed),
            },
        )
        return True
