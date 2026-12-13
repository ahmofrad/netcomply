"""Create and list approver notifications.

Recipients are users holding task.approve. If no such user exists yet (for
example in a fresh install), the notification is stored with user_id NULL
and remains visible to approvers through the shared list endpoint.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.notifications import Notification
from app.models.rbac import Permission, RolePermission, User, UserRole

EXPIRY_WARNING_MINUTES = 5


async def approver_user_ids(session: AsyncSession) -> list[uuid.UUID]:
    result = await session.execute(
        select(User.id)
        .join(UserRole, UserRole.user_id == User.id)
        .join(RolePermission, RolePermission.role_id == UserRole.role_id)
        .join(Permission, Permission.id == RolePermission.permission_id)
        .where(Permission.name == "task.approve", User.enabled.is_(True))
        .distinct()
    )
    return list(result.scalars().all())


async def notify_approval_waiting(
    session: AsyncSession, *, task_id: uuid.UUID, prompt: str | None, expires_at: datetime
) -> None:
    """One notification per approver (or one shared row if none resolved)."""
    title = "Approval needed"
    body = (prompt or "A change plan is waiting for approval.")[:500]
    recipients = await approver_user_ids(session)
    if recipients:
        for user_id in recipients:
            session.add(
                Notification(
                    user_id=user_id,
                    kind="approval_waiting",
                    title=title,
                    body=body,
                    task_id=task_id,
                )
            )
    else:
        session.add(
            Notification(
                user_id=None, kind="approval_waiting", title=title, body=body, task_id=task_id
            )
        )
    await session.flush()


async def notify_expiring_soon(session: AsyncSession) -> int:
    """Create warnings for plans that expire within five minutes.

    Idempotent per task: a task that already has an expiry_warning row is
    skipped, so a periodic sweep does not spam approvers.
    """
    from app.models.planning import ChangePlan
    from app.models.tasks import Task

    now = datetime.now(UTC)
    horizon = now + timedelta(minutes=EXPIRY_WARNING_MINUTES)
    plans = (
        (
            await session.execute(
                select(ChangePlan)
                .join(Task, Task.id == ChangePlan.task_id)
                .where(
                    ChangePlan.status == "AWAITING_APPROVAL",
                    ChangePlan.expires_at > now,
                    ChangePlan.expires_at <= horizon,
                )
            )
        )
        .scalars()
        .all()
    )
    created = 0
    for plan in plans:
        existing = (
            await session.execute(
                select(func.count(Notification.id)).where(
                    Notification.task_id == plan.task_id,
                    Notification.kind == "approval_expiring",
                )
            )
        ).scalar_one()
        if existing:
            continue
        task = await session.get(Task, plan.task_id)
        prompt = task.original_prompt if task else None
        recipients = await approver_user_ids(session)
        title = "Approval expires soon"
        body = f"{(prompt or 'A change plan')} expires at {plan.expires_at.isoformat()}."
        if recipients:
            for user_id in recipients:
                session.add(
                    Notification(
                        user_id=user_id,
                        kind="approval_expiring",
                        title=title,
                        body=body,
                        task_id=plan.task_id,
                    )
                )
        else:
            session.add(
                Notification(
                    user_id=None,
                    kind="approval_expiring",
                    title=title,
                    body=body,
                    task_id=plan.task_id,
                )
            )
        created += 1
    if created:
        await session.flush()
    return created


def serialize_notification(row: Notification) -> dict:
    return {
        "id": str(row.id),
        "kind": row.kind,
        "title": row.title,
        "body": row.body,
        "task_id": str(row.task_id) if row.task_id else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "read_at": row.read_at.isoformat() if row.read_at else None,
    }


def list_notifications_stmt(user_id: uuid.UUID | None, *, unread_only: bool = False):
    stmt = select(Notification)
    if user_id is not None:
        from sqlalchemy import or_

        stmt = stmt.where(or_(Notification.user_id == user_id, Notification.user_id.is_(None)))
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    return stmt.order_by(Notification.created_at.desc())
