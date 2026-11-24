"""Typed task, plan, and approved-execution operations over shared services."""

from __future__ import annotations

import uuid
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.approvals.service import ApprovalService
from app.execution.runner import get_runner
from app.execution.submission import ExecutionSubmissionService
from app.mcp.schemas import ExplicitAction, ExplicitTargets
from app.mcp.tools.serialization import serialize_execution, serialize_plan, serialize_task
from app.models.execution import Execution
from app.models.planning import Approval
from app.models.tasks import TaskAction
from app.tasks.service import TaskService


async def _execution_with_steps(session, execution_id: uuid.UUID) -> Execution:
    return (
        await session.execute(
            select(Execution)
            .options(selectinload(Execution.steps))
            .where(Execution.id == execution_id)
        )
    ).scalar_one()


async def create(
    *,
    type: Literal["OBSERVE", "PLAN", "CHANGE", "VERIFY"],
    targets: ExplicitTargets,
    actions: list[ExplicitAction],
    session,
    actor,
) -> dict[str, object]:
    actor.require("task.create")
    task = await TaskService(session, get_runner()).create_explicit(
        task_type=type,
        targets={"devices": [str(value) for value in targets["device_ids"]]},
        actions=actions,
        requester_id=actor.id,
        current_user=actor,
        source="mcp",
        source_metadata={"interface": "mcp"},
    )
    task = await TaskService(session, get_runner()).get(task.id)
    return serialize_task(task)


async def get(*, task_id: uuid.UUID, session, actor) -> dict[str, object]:
    actor.require("task.read")
    service = TaskService(session, get_runner())
    task = await service.get(task_id)
    actions = list(
        (
            await session.execute(
                select(TaskAction)
                .where(TaskAction.task_id == task_id)
                .order_by(TaskAction.sequence)
            )
        )
        .scalars()
        .all()
    )
    return serialize_task(task, actions, await service.results(task_id))


async def plan(*, task_id: uuid.UUID, session, actor) -> dict[str, object]:
    actor.require("task.read")
    current = await ApprovalService(session).get_current_plan(task_id)
    approvals = list(
        (
            await session.execute(
                select(Approval)
                .where(Approval.change_plan_id == current.id)
                .order_by(Approval.created_at)
            )
        )
        .scalars()
        .all()
    )
    return serialize_plan(current, approvals)


async def execute(*, task_id: uuid.UUID, session, actor) -> dict[str, object]:
    actor.require("task.approve")
    execution = await ExecutionSubmissionService(session, get_runner()).submit_approved(
        task_id=task_id, actor=actor
    )
    execution = await _execution_with_steps(session, execution.id)
    return serialize_execution(execution)


async def execution(*, execution_id: uuid.UUID, session, actor) -> dict[str, object]:
    actor.require("task.read")
    current = await ExecutionSubmissionService(session, get_runner()).get(execution_id, actor=actor)
    current = await _execution_with_steps(session, current.id)
    return serialize_execution(current)
