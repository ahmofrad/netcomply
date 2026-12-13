"""Approver notification API (in-app bell)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, require
from app.database.session import get_db
from app.models.notifications import Notification
from app.notifications.service import list_notifications_stmt, serialize_notification

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("")
async def list_notifications(
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    stmt = list_notifications_stmt(current.id, unread_only=unread_only).limit(limit)
    rows = (await session.execute(stmt)).scalars().all()
    return {"items": [serialize_notification(r) for r in rows]}


@router.post("/{notification_id}/read")
async def mark_read(
    notification_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    from datetime import UTC, datetime

    row = await session.get(Notification, notification_id)
    if row is None:
        from app.core.errors import NotFoundError

        raise NotFoundError("Notification not found.")
    if row.user_id is not None and current.id is not None and row.user_id != current.id:
        from app.core.errors import NotFoundError

        raise NotFoundError("Notification not found.")
    if row.read_at is None:
        row.read_at = datetime.now(UTC)
        await session.commit()
    return serialize_notification(row)
