"""Approval delegation API (Item 11).

An approver names a backup approver for a date range. During the window the
delegate may approve or reject plans on the delegator's behalf; the approval
row stores ``delegated_from_user_id`` and the audit event carries
``delegated_from``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.core.auth import CurrentUser, require
from app.core.enums import AuditEventType
from app.core.errors import ErrorCode, NetcomplyError, NotFoundError
from app.database.session import get_db
from app.models.planning import ApprovalDelegation
from app.models.rbac import User

router = APIRouter(prefix="/approvals/delegations", tags=["approvals"])


class DelegationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    delegate_username: str
    starts_at: datetime | None = None
    ends_at: datetime


class DelegationOut(BaseModel):
    id: str
    delegator_id: str
    delegator_username: str | None
    delegate_id: str
    delegate_username: str | None
    starts_at: str
    ends_at: str
    created_at: str


def _out(row: ApprovalDelegation, delegator: str | None, delegate: str | None) -> DelegationOut:
    return DelegationOut(
        id=str(row.id),
        delegator_id=str(row.delegator_id),
        delegator_username=delegator,
        delegate_id=str(row.delegate_id),
        delegate_username=delegate,
        starts_at=row.starts_at.isoformat(),
        ends_at=row.ends_at.isoformat(),
        created_at=row.created_at.isoformat() if row.created_at else "",
    )


@router.get("", response_model=list[DelegationOut])
async def list_delegations(
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    rows = (await session.execute(select(ApprovalDelegation))).scalars().all()
    if "user.manage" not in current.permissions and current.id is not None:
        rows = [r for r in rows if current.id in (r.delegator_id, r.delegate_id)]
    names = {u.id: u.username for u in (await session.execute(select(User))).scalars().all()}
    return [_out(r, names.get(r.delegator_id), names.get(r.delegate_id)) for r in rows]


@router.post("", status_code=201, response_model=DelegationOut)
async def create_delegation(
    payload: DelegationCreate,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.approve")),
):
    if current.id is None:
        raise NetcomplyError(
            "Delegation needs an authenticated approver.",
            code=ErrorCode.PERMISSION_DENIED,
            http_status=403,
        )
    delegate = (
        await session.execute(
            select(User).where(User.username == payload.delegate_username, User.enabled.is_(True))
        )
    ).scalar_one_or_none()
    if delegate is None:
        raise NotFoundError("Delegate user not found.")
    if delegate.id == current.id:
        raise NetcomplyError(
            "You cannot delegate approval to yourself.",
            code=ErrorCode.VALIDATION_FAILED,
            http_status=422,
        )
    now = datetime.now(UTC)
    starts_at = payload.starts_at or now
    ends_at = payload.ends_at
    if starts_at.tzinfo is None:
        starts_at = starts_at.replace(tzinfo=UTC)
    if ends_at.tzinfo is None:
        ends_at = ends_at.replace(tzinfo=UTC)
    if ends_at <= starts_at:
        raise NetcomplyError(
            "ends_at must be after starts_at.",
            code=ErrorCode.VALIDATION_FAILED,
            http_status=422,
        )
    row = ApprovalDelegation(
        delegator_id=current.id,
        delegate_id=delegate.id,
        starts_at=starts_at,
        ends_at=ends_at,
    )
    session.add(row)
    await session.flush()
    await AuditService(session).record(
        AuditEventType.APPROVAL_DELEGATED,
        actor_user_id=current.id,
        metadata={
            "delegation_id": str(row.id),
            "delegate_id": str(delegate.id),
            "delegate_username": delegate.username,
            "starts_at": starts_at.isoformat(),
            "ends_at": ends_at.isoformat(),
        },
    )
    await session.commit()
    return _out(row, current.username, delegate.username)


@router.delete("/{delegation_id}", status_code=204)
async def revoke_delegation(
    delegation_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    row = await session.get(ApprovalDelegation, delegation_id)
    if row is None:
        raise NotFoundError("Delegation not found.")
    allowed = "user.manage" in current.permissions or (
        current.id is not None and (row.delegator_id == current.id or row.delegate_id == current.id)
    )
    if not allowed:
        raise NotFoundError("Delegation not found.")
    await session.delete(row)
    await AuditService(session).record(
        AuditEventType.APPROVAL_DELEGATION_REVOKED,
        actor_user_id=current.id,
        metadata={"delegation_id": str(delegation_id)},
    )
    await session.commit()
