"""Approver notification API: in-app bell plus delivery preferences (Item 3)."""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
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
    if webhook:
        from app.core.webhook_guard import validate_webhook_url

        webhook_error = validate_webhook_url(webhook)
        if webhook_error:
            raise NetcomplyError(
                webhook_error,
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


async def notification_event_stream(
    request: Request, user_id: uuid.UUID | None, *, initial_cursor: object | None = None
):
    """Yield server-sent events for new notifications of one user (follow-up 8).

    The cursor starts now, so only events created after the connection open
    are pushed. The client loads the list once on open to catch older rows.
    """
    from datetime import UTC, datetime

    from sqlalchemy import or_, select

    from app.core.config import get_settings
    from app.core.logging import get_logger
    from app.database.session import get_sessionmaker

    log = get_logger(__name__)
    poll = max(1, get_settings().notification_stream_poll_seconds)
    cursor = initial_cursor if isinstance(initial_cursor, datetime) else datetime.now(UTC)
    yield ": connected\n\n"
    last_keepalive = time.monotonic()
    while not await request.is_disconnected():
        rows: list[Notification] = []
        try:
            async with get_sessionmaker()() as session:
                stmt = select(Notification).where(Notification.created_at > cursor)
                if user_id is not None:
                    stmt = stmt.where(
                        or_(Notification.user_id == user_id, Notification.user_id.is_(None))
                    )
                stmt = stmt.order_by(Notification.created_at.asc(), Notification.id.asc()).limit(
                    100
                )
                rows = list((await session.execute(stmt)).scalars().all())
        except Exception:
            log.warning("notification_stream_query_failed", exc_info=True)
        for row in rows:
            if row.created_at > cursor:
                cursor = row.created_at
            data = json.dumps(serialize_notification(row), default=str)
            yield f"event: notification\ndata: {data}\n\n"
        if time.monotonic() - last_keepalive >= 15:
            yield ": keepalive\n\n"
            last_keepalive = time.monotonic()
        await asyncio.sleep(poll)


@router.get("/stream")
async def stream_notifications(
    request: Request,
    current: CurrentUser = Depends(require("task.read")),
) -> StreamingResponse:
    """Server-sent events stream of new notifications for the bell (follow-up 8).

    Auth works like other endpoints: Bearer header or ``?token=`` query
    parameter (EventSource cannot send custom headers).
    """
    return StreamingResponse(
        notification_event_stream(request, current.id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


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
