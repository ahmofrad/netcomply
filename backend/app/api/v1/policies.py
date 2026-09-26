"""Policy API (v0.4). Policies evaluate on schedule; remediation creates
normal approval-gated tasks."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, require
from app.database.session import get_db
from app.models.policies import Policy
from app.policies.service import PolicyService

router = APIRouter(prefix="/policies", tags=["policies"])


class PolicyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=2000)
    target_selector: dict = Field(default_factory=dict)
    condition: dict
    remediation: dict | None = None
    enabled: bool = True
    schedule_seconds: int = Field(default=3600, ge=300)


class PolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


class PolicyOut(BaseModel):
    id: str
    name: str
    description: str
    target_selector: dict
    condition: dict
    remediation: dict | None
    enabled: bool
    schedule_seconds: int
    created_at: str | None = None


def _serialize(policy: Policy) -> PolicyOut:
    return PolicyOut(
        id=str(policy.id),
        name=policy.name,
        description=policy.description,
        target_selector=policy.target_selector,
        condition=policy.condition_json,
        remediation=policy.remediation_json,
        enabled=policy.enabled,
        schedule_seconds=policy.schedule_seconds,
        created_at=policy.created_at.isoformat() if policy.created_at else None,
    )


@router.post("", status_code=201, response_model=PolicyOut)
async def create_policy(
    payload: PolicyCreate,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("policy.manage")),
):
    policy = await PolicyService(session).create(
        name=payload.name,
        description=payload.description,
        target_selector=payload.target_selector,
        condition=payload.condition,
        remediation=payload.remediation,
        enabled=payload.enabled,
        schedule_seconds=payload.schedule_seconds,
        created_by=current.id,
    )
    return _serialize(policy)


@router.get("", response_model=dict)
async def list_policies(
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("policy.read")),
):
    policies = await PolicyService(session).list()
    return {"items": [_serialize(p) for p in policies]}


@router.get("/{policy_id}", response_model=PolicyOut)
async def get_policy(
    policy_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("policy.read")),
):
    return _serialize(await PolicyService(session).get(policy_id))


@router.patch("/{policy_id}", response_model=PolicyOut)
async def update_policy(
    policy_id: uuid.UUID,
    payload: PolicyUpdate,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("policy.manage")),
):
    return _serialize(await PolicyService(session).set_enabled(policy_id, payload.enabled))


@router.get("/{policy_id}/findings", response_model=dict)
async def list_findings(
    policy_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("policy.read")),
):
    findings = await PolicyService(session).findings(policy_id)
    return {
        "items": [
            {
                "id": str(f.id),
                "device_id": str(f.device_id),
                "resource_type": f.resource_type,
                "resource_id": f.resource_id,
                "status": f.status,
                "detail": f.detail_json,
                "first_seen_at": f.first_seen_at.isoformat(),
                "last_seen_at": f.last_seen_at.isoformat(),
                "resolved_at": f.resolved_at.isoformat() if f.resolved_at else None,
            }
            for f in findings
        ]
    }


@router.get("/{policy_id}/runs", response_model=dict)
async def list_runs(
    policy_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("policy.read")),
):
    runs = await PolicyService(session).runs(policy_id)
    return {
        "items": [
            {
                "id": str(r.id),
                "status": r.status,
                "trigger": r.trigger,
                "devices_evaluated": r.devices_evaluated,
                "findings_count": r.findings_count,
                "task_id": str(r.task_id) if r.task_id else None,
                "started_at": r.started_at.isoformat(),
                "finished_at": r.finished_at.isoformat() if r.finished_at else None,
            }
            for r in runs
        ]
    }


@router.post("/{policy_id}/evaluate", status_code=202)
async def evaluate_policy(
    policy_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("policy.manage")),
):
    run = await PolicyService(session).evaluate(policy_id, trigger="manual", actor=current)
    return {
        "id": str(run.id),
        "status": run.status,
        "devices_evaluated": run.devices_evaluated,
        "findings_count": run.findings_count,
        "task_id": str(run.task_id) if run.task_id else None,
    }
