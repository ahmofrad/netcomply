"""Approver notification API: in-app bell plus delivery preferences (Item 3)."""

from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, get_current_user, require
from app.core.errors import ErrorCode, NetcomplyError, NotFoundError
from app.database.session import get_db
from app.models.notifications import Notification
from app.models.rbac import User
from app.notifications.service import list_notifications_stmt, serialize_notification

router = APIRouter(prefix="/notifications", tags=["notifications"])

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class NotificationPreferencesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str | None = None
    email_enabled: bool = True
    webhook_url: str | None = None


def _serialize_preferences(user: User) -> dict:
    return {
        "email": user.email,
        "email_enabled": user.notify_email,
        "webhook_url": user.notify_webhook_url,
    }


@router.get("/preferences")
async def get_preferences(
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(get_current_user),
):
    if current.id is None:
        return {"email": None, "email_enabled": False, "webhook_url": None}
    user = await session.get(User, current.id)
    if user is None:
        raise NotFoundError("User not found.")
    return _serialize_preferences(user)


@router.put("/preferences")
async def put_preferences(
    payload: NotificationPreferencesIn,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(get_current_user),
):
    if current.id is None:
        raise NetcomplyError(
            "Sign in to change notification preferences.",
            code=ErrorCode.PERMISSION_DENIED,
            http_status=403,
        )
    if payload.email is not None and payload.email != "" and not _EMAIL_RE.match(payload.email):
        raise NetcomplyError(
            "Enter a valid email address.",
            code=ErrorCode.VALIDATION_FAILED,
            http_status=422,
        )
    webhook = payload.webhook_url.strip() if payload.webhook_url else None
    if webhook and not (webhook.startswith("https://") or webhook.startswith("http://")):
        raise NetcomplyError(
            "Webhook URL must start with http:// or https://.",
            code=ErrorCode.VALIDATION_FAILED,
            http_status=422,
        )
    user = await session.get(User, current.id)
    if user is None:
        raise NotFoundError("User not found.")
    user.email = payload.email or None
    user.notify_email = payload.email_enabled
    user.notify_webhook_url = webhook or None
    await session.commit()
    return _serialize_preferences(user)


@router.get("")
async def list_notifications(
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("task.read")),
):
    stmt = list_notifications_stmt(current.id, unread_only=unread_only).limit(limit)
    rows: list[Notification] = list((await session.execute(stmt)).scalars().all())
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
