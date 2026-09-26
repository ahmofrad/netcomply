"""Audit events API (API.md §16). Append-only history, filterable."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, require
from app.database.session import get_db
from app.models.audit import AuditEvent

router = APIRouter(prefix="/audit-events", tags=["audit"])


class AuditEventOut(BaseModel):
    id: str
    event_type: str
    actor_user_id: str | None
    task_id: str | None
    execution_id: str | None
    device_id: str | None
    metadata: dict
    created_at: str


@router.get("")
async def list_audit_events(
    event_type: str | None = None,
    task_id: str | None = None,
    device_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("audit.read")),
) -> dict:
    stmt = select(AuditEvent)
    count_stmt = select(func.count(AuditEvent.id))
    if event_type:
        stmt = stmt.where(AuditEvent.event_type == event_type)
        count_stmt = count_stmt.where(AuditEvent.event_type == event_type)
    if task_id:
        stmt = stmt.where(AuditEvent.task_id == task_id)
        count_stmt = count_stmt.where(AuditEvent.task_id == task_id)
    if device_id:
        stmt = stmt.where(AuditEvent.device_id == device_id)
        count_stmt = count_stmt.where(AuditEvent.device_id == device_id)

    total = (await session.execute(count_stmt)).scalar_one()
    result = await session.execute(
        stmt.order_by(AuditEvent.created_at.desc()).limit(limit).offset(offset)
    )
    return {
        "items": [
            AuditEventOut(
                id=str(e.id),
                event_type=e.event_type,
                actor_user_id=str(e.actor_user_id) if e.actor_user_id else None,
                task_id=str(e.task_id) if e.task_id else None,
                execution_id=str(e.execution_id) if e.execution_id else None,
                device_id=str(e.device_id) if e.device_id else None,
                metadata=e.metadata_json,
                created_at=e.created_at.isoformat(),
            ).model_dump()
            for e in result.scalars().all()
        ],
        "page": {"limit": limit, "offset": offset, "total": total},
    }
