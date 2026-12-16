"""Approvals history endpoint: decision records with approver identity."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.auth import CurrentUser, require
from app.database.session import get_db
from app.models.planning import Approval
from app.models.rbac import User
from app.models.tasks import Task

router = APIRouter(prefix="/approvals", tags=["approvals"])


@router.get("")
async def list_approvals(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
) -> dict:
    delegated_user = aliased(User)
    result = await session.execute(
        select(Approval, Task, User, delegated_user)
        .join(Task, Approval.task_id == Task.id)
        .outerjoin(User, Approval.approver_id == User.id)
        .outerjoin(delegated_user, Approval.delegated_from_user_id == delegated_user.id)
        .order_by(Approval.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    items = []
    for approval, task, approver, delegated in result.all():
        items.append(
            {
                "id": str(approval.id),
                "task_id": str(approval.task_id),
                "task_prompt": task.original_prompt or "API task",
                "plan_version": approval.plan_version,
                "decision": approval.decision,
                "comment": approval.comment,
                "approver": approver.username if approver else None,
                "delegated_from": delegated.username if delegated else None,
                "created_at": approval.created_at.isoformat(),
            }
        )
    return {"items": items}
