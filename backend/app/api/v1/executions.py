"""Execution API (API.md §15). Approval precedes execution; the backend
re-validates plan version, expiry, and task state before queueing work."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.auth import CurrentUser, require
from app.core.enums import ChangePlanStatus, TaskStatus
from app.core.errors import ErrorCode, NetcomplyError, NotFoundError
from app.database.session import get_db
from app.execution.runner import get_runner
from app.models.execution import Execution, ExecutionStep
from app.models.planning import ChangePlan
from app.models.tasks import Task

router = APIRouter(tags=["executions"])


class ExecutionOut(BaseModel):
    id: str
    task_id: str
    change_plan_id: str | None
    attempt_number: int
    status: str
    started_at: str | None = None
    finished_at: str | None = None
    error_code: str | None = None
    error_message: str | None = None


class StepOut(BaseModel):
    id: str
    device_id: str | None
    change_item_id: str | None
    stage: str
    status: str
    sequence: int
    started_at: str | None = None
    finished_at: str | None = None
    error_code: str | None = None
    error_message: str | None = None


@router.post("/tasks/{task_id}/execute", status_code=202, response_model=ExecutionOut)
async def execute_task(
    task_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.approve")),
):
    task = await session.get(Task, task_id)
    if task is None:
        raise NotFoundError("Task not found.")
    if task.status != TaskStatus.APPROVED.value:
        raise NetcomplyError(
            f"Task is {task.status}; only APPROVED tasks can execute.",
            code=ErrorCode.TASK_STATE_CONFLICT,
            http_status=409,
        )

    plan = (
        await session.execute(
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
    if plan.expires_at < datetime.now(UTC):
        plan.status = ChangePlanStatus.EXPIRED.value
        task.status = TaskStatus.EXPIRED.value
        await session.commit()
        raise NetcomplyError(
            "The approved plan has expired; replanning is required.",
            code=ErrorCode.PLAN_EXPIRED,
            http_status=409,
        )

    attempt = (
        await session.execute(
            select(func.max(Execution.attempt_number)).where(Execution.task_id == task_id)
        )
    ).scalar_one_or_none() or 0
    execution = Execution(
        task_id=task_id,
        change_plan_id=plan.id,
        attempt_number=attempt + 1,
        triggered_by_user_id=current.id,
    )
    session.add(execution)
    await session.commit()

    get_runner().submit(task_id, execution.id)
    return ExecutionOut(
        id=str(execution.id),
        task_id=str(execution.task_id),
        change_plan_id=str(execution.change_plan_id),
        attempt_number=execution.attempt_number,
        status=execution.status,
    )


@router.post("/tasks/{task_id}/rollback", status_code=201)
async def rollback_task(
    task_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.create")),
):
    """Create a rollback task from this task's VERIFIED items (RB-001/002/003).

    Rollback is only offered where a reliable inverse exists — items without
    rollback metadata are never faked into a rollback. The new task goes
    through the normal plan → approve → execute path.
    """
    from app.tasks.service import TaskService

    service = TaskService(session, get_runner())
    task = await service.create_rollback_task(task_id, current)
    return {"task_id": str(task.id), "status": task.status}


@router.post("/tasks/{task_id}/retry", status_code=202, response_model=ExecutionOut)
async def retry_failed(
    task_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.approve")),
):
    """Retry only FAILED items of a completed execution (EXEC-010).

    Successful/verified items are never re-run; the retry is a new execution
    attempt bound to the same approved plan version.
    """
    task = await session.get(Task, task_id)
    if task is None:
        raise NotFoundError("Task not found.")
    if task.status not in {TaskStatus.PARTIAL.value, TaskStatus.FAILED.value}:
        raise NetcomplyError(
            "Only PARTIAL or FAILED tasks can be retried.",
            code=ErrorCode.TASK_STATE_CONFLICT,
            http_status=409,
        )

    plan = (
        await session.execute(
            select(ChangePlan)
            .options(selectinload(ChangePlan.items))
            .where(ChangePlan.task_id == task_id)
            .order_by(ChangePlan.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if plan is None or plan.status not in {
        ChangePlanStatus.APPROVED.value,
        ChangePlanStatus.EXECUTED.value,
    }:
        raise NetcomplyError(
            "No approved plan exists for this task.",
            code=ErrorCode.TASK_STATE_CONFLICT,
            http_status=409,
        )
    if plan.expires_at < datetime.now(UTC):
        raise NetcomplyError(
            "The plan has expired; create a new task to replan.",
            code=ErrorCode.PLAN_EXPIRED,
            http_status=409,
        )

    from app.core.enums import ChangeItemStatus

    failed_items = [i for i in plan.items if i.status == ChangeItemStatus.FAILED.value]
    if not failed_items:
        raise NetcomplyError(
            "No failed items to retry.",
            code=ErrorCode.TASK_STATE_CONFLICT,
            http_status=409,
        )
    for item in failed_items:
        item.status = ChangeItemStatus.PLANNED.value
        item.reason = "Retry requested"

    attempt = (
        await session.execute(
            select(func.max(Execution.attempt_number)).where(Execution.task_id == task_id)
        )
    ).scalar_one_or_none() or 0
    execution = Execution(
        task_id=task_id,
        change_plan_id=plan.id,
        attempt_number=attempt + 1,
        triggered_by_user_id=current.id,
    )
    session.add(execution)
    # Task re-enters the write path at PRECHECK via the runner.
    task.status = TaskStatus.APPROVED.value
    task.completed_at = None
    await session.commit()

    get_runner().submit(task_id, execution.id)
    return ExecutionOut(
        id=str(execution.id),
        task_id=str(execution.task_id),
        change_plan_id=str(execution.change_plan_id),
        attempt_number=execution.attempt_number,
        status=execution.status,
    )


@router.get("/tasks/{task_id}/executions", response_model=list[ExecutionOut])
async def list_task_executions(
    task_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    """All execution attempts for a task, latest first."""
    task = await session.get(Task, task_id)
    if task is None:
        raise NotFoundError("Task not found.")
    result = await session.execute(
        select(Execution)
        .where(Execution.task_id == task_id)
        .order_by(Execution.attempt_number.desc())
    )
    return [
        ExecutionOut(
            id=str(e.id),
            task_id=str(e.task_id),
            change_plan_id=str(e.change_plan_id) if e.change_plan_id else None,
            attempt_number=e.attempt_number,
            status=e.status,
            started_at=e.started_at.isoformat() if e.started_at else None,
            finished_at=e.finished_at.isoformat() if e.finished_at else None,
            error_code=e.error_code,
            error_message=e.error_message,
        )
        for e in result.scalars().all()
    ]


@router.get("/executions/{execution_id}", response_model=ExecutionOut)
async def get_execution(
    execution_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    execution = await session.get(Execution, execution_id)
    if execution is None:
        raise NotFoundError("Execution not found.")
    return ExecutionOut(
        id=str(execution.id),
        task_id=str(execution.task_id),
        change_plan_id=str(execution.change_plan_id) if execution.change_plan_id else None,
        attempt_number=execution.attempt_number,
        status=execution.status,
        started_at=execution.started_at.isoformat() if execution.started_at else None,
        finished_at=execution.finished_at.isoformat() if execution.finished_at else None,
        error_code=execution.error_code,
        error_message=execution.error_message,
    )


@router.get("/executions/{execution_id}/steps", response_model=list[StepOut])
async def get_execution_steps(
    execution_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    execution = await session.get(Execution, execution_id)
    if execution is None:
        raise NotFoundError("Execution not found.")
    result = await session.execute(
        select(ExecutionStep)
        .where(ExecutionStep.execution_id == execution_id)
        .order_by(ExecutionStep.sequence)
    )
    return [
        StepOut(
            id=str(s.id),
            device_id=str(s.device_id) if s.device_id else None,
            change_item_id=str(s.change_item_id) if s.change_item_id else None,
            stage=s.stage,
            status=s.status,
            sequence=s.sequence,
            started_at=s.started_at.isoformat() if s.started_at else None,
            finished_at=s.finished_at.isoformat() if s.finished_at else None,
            error_code=s.error_code,
            error_message=s.error_message,
        )
        for s in result.scalars().all()
    ]
