"""Runbook API (v0.3). Launching a runbook creates a Task through the
standard pipeline — identical safety, approval, and audit behavior."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, require
from app.database.session import get_db
from app.execution.runner import get_runner
from app.models.runbooks import Runbook
from app.runbooks.service import RunbookService
from app.tasks.service import TaskService

router = APIRouter(prefix="/runbooks", tags=["runbooks"])


class RunbookActionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capability: str
    parameters: dict = {}


class RunbookCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=2000)
    target_selector: dict = Field(default_factory=dict)
    actions: list[RunbookActionIn] = Field(min_length=1)


class RunbookOut(BaseModel):
    id: str
    name: str
    description: str
    target_selector: dict
    actions: list[dict]
    required_variables: list[str]
    created_at: str | None = None


class LaunchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    variables: dict = Field(default_factory=dict)


class SaveAsRunbookRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=2000)


def _serialize(runbook: Runbook) -> RunbookOut:
    return RunbookOut(
        id=str(runbook.id),
        name=runbook.name,
        description=runbook.description,
        target_selector=runbook.target_selector,
        actions=[
            {
                "capability": a.capability_name,
                "parameters": a.parameters_json,
            }
            for a in runbook.actions
        ],
        required_variables=sorted(RunbookService.required_variables(runbook)),
        created_at=runbook.created_at.isoformat() if runbook.created_at else None,
    )


@router.post("", status_code=201, response_model=RunbookOut)
async def create_runbook(
    payload: RunbookCreate,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("runbook.manage")),
):
    runbook = await RunbookService(session).create(
        name=payload.name,
        description=payload.description,
        target_selector=payload.target_selector,
        actions=[a.model_dump() for a in payload.actions],
        created_by=current.id,
    )
    return _serialize(runbook)


@router.get("", response_model=dict)
async def list_runbooks(
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    runbooks = await RunbookService(session).list()
    return {"items": [_serialize(r) for r in runbooks]}


@router.get("/{runbook_id}", response_model=RunbookOut)
async def get_runbook(
    runbook_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    return _serialize(await RunbookService(session).get(runbook_id))


@router.delete("/{runbook_id}", status_code=204)
async def archive_runbook(
    runbook_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("runbook.manage")),
):
    await RunbookService(session).archive(runbook_id)
    return None


@router.post("/{runbook_id}/launch", status_code=201)
async def launch_runbook(
    runbook_id: uuid.UUID,
    payload: LaunchRequest,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.create")),
):
    task = await RunbookService(session).launch(
        runbook_id,
        variables=payload.variables,
        current_user=current,
        task_service=TaskService(session, get_runner()),
    )
    return {"task_id": str(task.id), "status": task.status}
