"""Approved execution submission shared by HTTP and internal tool adapters."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser
from app.core.enums import ChangePlanStatus, ExecutionStatus, TaskStatus
from app.core.errors import ErrorCode, NetcomplyError, NotFoundError
from app.models.execution import Execution
from app.models.planning import ChangePlan
from app.models.tasks import Task

_ACTIVE_EXECUTION_STATES = {
    ExecutionStatus.QUEUED.value,
    ExecutionStatus.PRECHECK.value,
    ExecutionStatus.EXECUTING.value,
    ExecutionStatus.VERIFYING.value,
}


class ExecutionSubmissionService:
    def __init__(self, session: AsyncSession, runner) -> None:
        self.session = session
        self.runner = runner

    async def submit_approved(self, *, task_id: uuid.UUID, actor: CurrentUser) -> Execution:
        actor.require("task.approve")
        task = await self.session.get(Task, task_id, with_for_update=True)
        if task is None:
            raise NotFoundError("Task not found.")

        if task.status != TaskStatus.APPROVED.value:
            raise NetcomplyError(
                f"Task is {task.status}; only APPROVED tasks can execute.",
                code=ErrorCode.TASK_STATE_CONFLICT,
                http_status=409,
            )
        plan = (
            await self.session.execute(
                select(ChangePlan)
                .where(ChangePlan.task_id == task_id)
                .order_by(ChangePlan.version.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if plan is None or plan.status != ChangePlanStatus.APPROVED.value:
            raise NetcomplyError(
                "No approved plan exists for this task.",
                code=ErrorCode.TASK_STATE_CONFLICT,
                http_status=409,
            )
        active = (
            await self.session.execute(
                select(Execution)
                .where(
                    Execution.task_id == task_id,
                    Execution.status.in_(_ACTIVE_EXECUTION_STATES),
                )
                .order_by(Execution.attempt_number.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if active is not None:
            return active

        if plan.expires_at < datetime.now(UTC):
            plan.status = ChangePlanStatus.EXPIRED.value
            task.status = TaskStatus.EXPIRED.value
            await self.session.commit()
            raise NetcomplyError(
                "The approved plan has expired; replanning is required.",
                code=ErrorCode.PLAN_EXPIRED,
                http_status=409,
            )

        attempt = (
            await self.session.execute(
                select(func.max(Execution.attempt_number)).where(Execution.task_id == task_id)
            )
        ).scalar_one_or_none() or 0
        execution = Execution(
            task_id=task_id,
            change_plan_id=plan.id,
            attempt_number=attempt + 1,
            triggered_by_user_id=actor.id,
        )
        self.session.add(execution)
        await self.session.commit()
        try:
            self.runner.submit(task_id, execution.id)
        except RuntimeError as exc:
            execution.status = ExecutionStatus.FAILED.value
            execution.error_code = ErrorCode.COLLECTION_QUEUE_UNAVAILABLE.value
            execution.error_message = "Task runner is unavailable; retry after startup completes."
            execution.finished_at = datetime.now(UTC)
            task.status = TaskStatus.FAILED.value
            task.error_code = execution.error_code
            task.error_message = execution.error_message
            task.completed_at = execution.finished_at
            await self.session.commit()
            raise NetcomplyError(
                execution.error_message,
                code=ErrorCode.COLLECTION_QUEUE_UNAVAILABLE,
                http_status=503,
            ) from exc
        return execution

    async def get(self, execution_id: uuid.UUID, *, actor: CurrentUser) -> Execution:
        actor.require("task.read")
        execution = await self.session.get(Execution, execution_id)
        if execution is None:
            raise NotFoundError("Execution not found.")
        return execution
