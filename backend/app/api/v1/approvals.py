"""Plan + approval API (API.md §13-§14)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.approvals.service import ApprovalService
from app.core.auth import CurrentUser, get_current_user, require
from app.database.session import get_db

router = APIRouter(prefix="/tasks", tags=["tasks"])


async def require_approver(
    current: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> CurrentUser:
    """Allow task.approve holders and active delegates of an approver (Item 11)."""
    if "task.approve" in current.permissions:
        return current
    if current.id is not None:
        from app.approvals.delegation import acting_delegation

        if await acting_delegation(session, current.id) is not None:
            return current
    current.require("task.approve")
    return current


class PlanItemOut(BaseModel):
    id: str
    device_id: str
    resource_type: str
    resource_id: str
    capability: str
    before: dict | None
    proposed: dict
    prechecks: list[dict]
    risk: str
    status: str
    reason: str
    rollback: dict | None


class PlanOut(BaseModel):
    id: str
    task_id: str
    version: int
    status: str
    risk: str
    expires_at: str
    summary: dict
    items: list[PlanItemOut]


class ApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_version: int = Field(ge=1)
    comment: str | None = Field(default=None, max_length=2000)


class ApprovalOut(BaseModel):
    task_id: str
    plan_version: int
    decision: str
    created_at: str
    delegated_from_user_id: str | None = None


@router.get("/{task_id}/plan", response_model=PlanOut)
async def get_plan(
    task_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    service = ApprovalService(session)
    plan = await service.get_current_plan(task_id)
    return PlanOut(
        id=str(plan.id),
        task_id=str(plan.task_id),
        version=plan.version,
        status=plan.status,
        risk=plan.risk,
        expires_at=plan.expires_at.isoformat(),
        summary=plan.summary_json,
        items=[
            PlanItemOut(
                id=str(i.id),
                device_id=str(i.device_id),
                resource_type=i.resource_type,
                resource_id=i.resource_id,
                capability=i.capability_name,
                before=i.before_state_json,
                proposed=i.proposed_state_json,
                prechecks=i.prechecks_json,
                risk=i.risk,
                status=i.status,
                reason=i.reason,
                rollback=i.rollback_metadata_json,
            )
            for i in plan.items
        ],
    )


@router.post("/{task_id}/approve", response_model=ApprovalOut)
async def approve_task(
    task_id: uuid.UUID,
    payload: ApprovalRequest,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require_approver),
):
    service = ApprovalService(session)
    approval = await service.approve(
        task_id, plan_version=payload.plan_version, comment=payload.comment, approver_id=current.id
    )
    return ApprovalOut(
        task_id=str(approval.task_id),
        plan_version=approval.plan_version,
        decision=approval.decision,
        created_at=approval.created_at.isoformat(),
        delegated_from_user_id=(
            str(approval.delegated_from_user_id) if approval.delegated_from_user_id else None
        ),
    )


@router.post("/{task_id}/replan", status_code=201)
async def replan_task(
    task_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.create")),
):
    service = ApprovalService(session)
    new_task = await service.replan(task_id, requester_id=current.id)
    return {
        "id": str(new_task.id),
        "task_type": new_task.task_type,
        "status": new_task.status,
        "original_prompt": new_task.original_prompt,
        "created_at": new_task.created_at.isoformat() if new_task.created_at else None,
    }


@router.post("/{task_id}/reject", response_model=ApprovalOut)
async def reject_task(
    task_id: uuid.UUID,
    payload: ApprovalRequest,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require_approver),
):
    service = ApprovalService(session)
    approval = await service.reject(
        task_id, plan_version=payload.plan_version, comment=payload.comment, approver_id=current.id
    )
    return ApprovalOut(
        task_id=str(approval.task_id),
        plan_version=approval.plan_version,
        decision=approval.decision,
        created_at=approval.created_at.isoformat(),
        delegated_from_user_id=(
            str(approval.delegated_from_user_id) if approval.delegated_from_user_id else None
        ),
    )
