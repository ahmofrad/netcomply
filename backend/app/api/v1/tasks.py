"""Task API (API.md §12). Backend is authoritative for task state."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import TaskOut
from app.core.auth import CurrentUser, require
from app.core.idempotency import idempotency_lookup, idempotency_store
from app.database.session import get_db
from app.execution.runner import get_runner
from app.models.tasks import Task
from app.tasks.service import TaskService

router = APIRouter(prefix="/tasks", tags=["tasks"])


class TaskListOut(BaseModel):
    items: list[TaskOut]
    page: dict[str, int]


class TaskDetailOut(TaskOut):
    original_prompt: str | None = None
    intent: dict | None = None
    targets: list[dict] = []


class TaskTargetOut(BaseModel):
    device_id: str | None
    status: str
    target_type: str = "device"
    server_name: str | None = None
    tool: str | None = None


class ExplicitActionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capability: str
    parameters: dict = {}


class ExplicitTargetsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_ids: list[str] = Field(min_length=1)


class TaskCreateIn(BaseModel):
    """Explicit task creation (API.md §12.1). No AI involved; identical
    validation/planning/approval pipeline applies."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["OBSERVE", "PLAN", "CHANGE", "VERIFY"]
    targets: ExplicitTargetsIn
    actions: list[ExplicitActionIn] = Field(min_length=1)


def _serialize_task(task: Task) -> TaskOut:
    return TaskOut(
        id=str(task.id),
        task_type=task.task_type,
        status=task.status,
        original_prompt=task.original_prompt,
        error_code=task.error_code,
        error_message=task.error_message,
        created_at=task.created_at.isoformat() if task.created_at else None,
        completed_at=task.completed_at.isoformat() if task.completed_at else None,
    )


@router.post("", status_code=201, response_model=TaskOut)
async def create_task(
    payload: TaskCreateIn,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.create")),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    body = payload.model_dump(mode="json")
    replay = await idempotency_lookup(session, current, "tasks.create", idempotency_key, body)
    if replay is not None:
        return replay
    service = TaskService(session, get_runner())
    task = await service.create_explicit(
        task_type=payload.type,
        targets={"devices": payload.targets.device_ids},
        actions=[a.model_dump() for a in payload.actions],
        requester_id=current.id,
        current_user=current,
    )
    out = _serialize_task(task).model_dump(mode="json")
    await idempotency_store(session, current, "tasks.create", idempotency_key, body, out)
    await session.commit()
    return out


@router.get("", response_model=TaskListOut)
async def list_tasks(
    status: str | None = None,
    type: str | None = None,
    device_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    service = TaskService(session, get_runner())
    tasks, total = await service.list(
        status=status, task_type=type, device_id=device_id, limit=limit, offset=offset
    )
    return TaskListOut(
        items=[_serialize_task(t) for t in tasks],
        page={"limit": limit, "offset": offset, "total": total},
    )


@router.get("/{task_id}", response_model=TaskDetailOut)
async def get_task(
    task_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    service = TaskService(session, get_runner())
    task = await service.get(task_id)
    targets: list[dict] = []
    for target in task.targets:
        entry: dict = {
            "device_id": str(target.device_id) if target.device_id else None,
            "status": target.status,
        }
        selector = target.selector_metadata or {}
        if selector.get("target_type") == "mcp_server":
            entry.update(selector)
        targets.append(entry)
    return TaskDetailOut(
        **_serialize_task(task).model_dump(),
        intent=task.intent_json,
        targets=targets,
    )


@router.get("/{task_id}/results", response_model=dict)
async def get_task_results(
    task_id: uuid.UUID,
    include_followups: bool = Query(default=False),
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    service = TaskService(session, get_runner())
    return await service.results(task_id, include_followups=include_followups)


@router.post("/{task_id}/save-as-runbook", status_code=201)
async def save_as_runbook(
    task_id: uuid.UUID,
    payload: dict,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("runbook.manage")),
):
    """Save a task's intent as a reusable runbook (v0.3, PRD §42)."""
    from app.runbooks.service import RunbookService

    runbook = await RunbookService(session).save_from_task(
        task_id,
        name=payload.get("name", ""),
        description=payload.get("description", ""),
    )
    return {
        "id": str(runbook.id),
        "name": runbook.name,
        "actions": [
            {"capability": a.capability_name, "parameters": a.parameters_json}
            for a in runbook.actions
        ],
    }


@router.post("/{task_id}/cancel", response_model=dict)
async def cancel_task(
    task_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.create")),
):
    service = TaskService(session, get_runner())
    task = await service.cancel(task_id)
    return {
        "id": str(task.id),
        "status": task.status,
        "cancel_requested": task.cancel_requested_at is not None,
    }
