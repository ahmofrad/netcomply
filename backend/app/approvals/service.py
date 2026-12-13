"""Approval service (PRD §17, TASK_LIFECYCLE.md §6, ADR-0004).

Every v0.1 write requires explicit approval bound to an exact plan version.
Replanning invalidates prior approvals. Expired plans cannot be approved
or executed.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.audit.service import AuditService
from app.core.enums import ApprovalDecision, AuditEventType, ChangePlanStatus, TaskStatus
from app.core.errors import ErrorCode, NetcomplyError, NotFoundError
from app.models.planning import Approval, ChangePlan
from app.models.tasks import Task
from app.tasks.state import validate_transition


class ApprovalService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.audit = AuditService(session)

    async def get_current_plan(self, task_id: uuid.UUID) -> ChangePlan:
        result = await self.session.execute(
            select(ChangePlan)
            .options(selectinload(ChangePlan.items))
            .where(ChangePlan.task_id == task_id)
            .order_by(ChangePlan.version.desc())
            .limit(1)
        )
        plan = result.scalar_one_or_none()
        if plan is None:
            raise NotFoundError("No change plan exists for this task.")
        return plan

    async def approve(
        self,
        task_id: uuid.UUID,
        *,
        plan_version: int,
        comment: str | None = None,
        approver_id: uuid.UUID | None = None,
    ) -> Approval:
        task = await self._task(task_id)
        plan = await self.get_current_plan(task_id)

        if plan.version != plan_version:
            raise NetcomplyError(
                f"Plan version mismatch: current is v{plan.version}, requested v{plan_version}.",
                code=ErrorCode.PLAN_VERSION_MISMATCH,
                http_status=409,
                details={"current_version": plan.version, "requested_version": plan_version},
            )
        if plan.expires_at < datetime.now(UTC):
            plan.status = ChangePlanStatus.EXPIRED.value
            validate_transition(TaskStatus(task.status), TaskStatus.EXPIRED)
            task.status = TaskStatus.EXPIRED.value
            await self.session.commit()
            raise NetcomplyError(
                "The change plan has expired; replanning is required.",
                code=ErrorCode.PLAN_EXPIRED,
                http_status=409,
            )
        if TaskStatus(task.status) != TaskStatus.AWAITING_APPROVAL:
            raise NetcomplyError(
                f"Task is {task.status}, not awaiting approval.",
                code=ErrorCode.TASK_STATE_CONFLICT,
                http_status=409,
            )

        approval = Approval(
            task_id=task.id,
            change_plan_id=plan.id,
            plan_version=plan.version,
            approver_id=approver_id,
            decision=ApprovalDecision.APPROVED.value,
            comment=comment,
        )
        self.session.add(approval)
        plan.status = ChangePlanStatus.APPROVED.value
        validate_transition(TaskStatus.AWAITING_APPROVAL, TaskStatus.APPROVED)
        task.status = TaskStatus.APPROVED.value
        await self.audit.record(
            AuditEventType.TASK_APPROVED,
            task_id=task.id,
            metadata={"plan_id": str(plan.id), "plan_version": plan.version, "comment": comment},
        )
        await self.session.commit()
        return approval

    async def reject(
        self,
        task_id: uuid.UUID,
        *,
        plan_version: int,
        comment: str | None = None,
        approver_id: uuid.UUID | None = None,
    ) -> Approval:
        task = await self._task(task_id)
        plan = await self.get_current_plan(task_id)

        if plan.version != plan_version:
            raise NetcomplyError(
                f"Plan version mismatch: current is v{plan.version}, requested v{plan_version}.",
                code=ErrorCode.PLAN_VERSION_MISMATCH,
                http_status=409,
            )
        if TaskStatus(task.status) != TaskStatus.AWAITING_APPROVAL:
            raise NetcomplyError(
                f"Task is {task.status}, not awaiting approval.",
                code=ErrorCode.TASK_STATE_CONFLICT,
                http_status=409,
            )

        approval = Approval(
            task_id=task.id,
            change_plan_id=plan.id,
            plan_version=plan.version,
            approver_id=approver_id,
            decision=ApprovalDecision.REJECTED.value,
            comment=comment,
        )
        self.session.add(approval)
        plan.status = ChangePlanStatus.REJECTED.value
        validate_transition(TaskStatus.AWAITING_APPROVAL, TaskStatus.REJECTED)
        task.status = TaskStatus.REJECTED.value
        await self.audit.record(
            AuditEventType.TASK_REJECTED,
            task_id=task.id,
            metadata={"plan_id": str(plan.id), "plan_version": plan.version, "comment": comment},
        )
        await self.session.commit()
        return approval

    async def replan(self, task_id: uuid.UUID, *, requester_id: uuid.UUID | None = None):
        """Create a fresh plan for an expired task (Item 4, one-click).

        The expired task is terminal, so a *new* CHANGE task is created from
        its intent and submitted to the runner. The new task's plan gets a
        fresh TTL. Returns the new Task.
        """
        from app.core.errors import ValidationFailedError
        from app.execution.runner import get_runner
        from app.models.tasks import TaskAction, TaskTarget
        from app.tasks.service import TaskService

        old = await self._task(task_id)
        if (
            old.status != TaskStatus.EXPIRED.value
            and old.status != TaskStatus.AWAITING_APPROVAL.value
        ):
            raise NetcomplyError(
                f"Task is {old.status}; only expired or awaiting-approval tasks can be replanned.",
                code=ErrorCode.TASK_STATE_CONFLICT,
                http_status=409,
            )
        # If still awaiting approval, the plan must actually be expired.
        plan = await self.get_current_plan(task_id)
        if old.status == TaskStatus.AWAITING_APPROVAL.value and plan.expires_at >= datetime.now(
            UTC
        ):
            raise NetcomplyError(
                "This plan has not expired yet.",
                code=ErrorCode.TASK_STATE_CONFLICT,
                http_status=409,
            )
        if old.status == TaskStatus.AWAITING_APPROVAL.value:
            plan.status = ChangePlanStatus.EXPIRED.value
            validate_transition(TaskStatus.AWAITING_APPROVAL, TaskStatus.EXPIRED)
            old.status = TaskStatus.EXPIRED.value
        await self.audit.record(
            AuditEventType.TASK_EXPIRED,
            task_id=old.id,
            metadata={"replan_requested_by": str(requester_id) if requester_id else None},
        )
        intent = old.intent_json or {}
        actions = intent.get("actions") or []
        if not actions:
            # Fall back to persisted task actions (explicit API tasks).
            rows = (
                (
                    await self.session.execute(
                        select(TaskAction)
                        .where(TaskAction.task_id == old.id)
                        .order_by(TaskAction.sequence)
                    )
                )
                .scalars()
                .all()
            )
            actions = [
                {"capability": r.capability_name, "parameters": r.parameters_json} for r in rows
            ]
        if not actions:
            raise ValidationFailedError("The expired task has no actions to replan.")
        targets = (
            (await self.session.execute(select(TaskTarget).where(TaskTarget.task_id == old.id)))
            .scalars()
            .all()
        )
        device_ids = [str(t.device_id) for t in targets if t.device_id is not None]
        if not device_ids:
            raise ValidationFailedError("The expired task has no device targets to replan.")
        service = TaskService(self.session, get_runner())
        # create_explicit validates capabilities again; intent targets are
        # replaced by the persisted explicit device list.
        new_task = await service.create_explicit(
            task_type="CHANGE",
            targets={"devices": device_ids},
            actions=actions,
            requester_id=requester_id or old.requester_id,
            current_user=None,
            source="replan",
            source_metadata={"replanded_from": str(old.id)},
        )
        # Preserve the original operator prompt for traceability.
        new_task.original_prompt = old.original_prompt
        await self.session.commit()
        return new_task

    async def _task(self, task_id: uuid.UUID) -> Task:
        task = await self.session.get(Task, task_id)
        if task is None:
            raise NotFoundError("Task not found.")
        return task
