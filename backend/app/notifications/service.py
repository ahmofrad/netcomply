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
    ids = list(result.scalars().all())
    # Item 11: while a delegation is active, the delegate also gets notified.
    from app.approvals.delegation import active_delegate_ids

    delegates = await active_delegate_ids(session, ids)
    for user_id in delegates:
        if user_id not in ids:
            ids.append(user_id)
    return ids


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
    await _enqueue_external(
        session,
        recipients=recipients,
        kind="approval_waiting",
        title=title,
        body=body,
        task_id=task_id,
    )


async def _enqueue_external(
    session: AsyncSession,
    *,
    recipients: list[uuid.UUID],
    kind: str,
    title: str,
    body: str | None,
    task_id: uuid.UUID | None,
) -> None:
    """Queue email and webhook copies for a notification event (Items 3, 5).

    Rows are written in the caller's transaction and sent by the runner's
    delivery loop, which retries failures with a growing delay.
    """
    if not recipients:
        return
    try:
        from app.notifications import delivery

        targets = await delivery.targets_for_users(session, recipients)
        payloads = delivery.deliveries_for(
            kind=kind, title=title, body=body, task_id=task_id, targets=targets
        )
        delivery.enqueue(session, payloads)
    except Exception:
        import structlog

        structlog.get_logger(__name__).warning(
            "notification_delivery_enqueue_failed", exc_info=True
        )


async def alert_recipient_ids(
    session: AsyncSession, permission: str = "device.read"
) -> list[uuid.UUID]:
    result = await session.execute(
        select(User.id)
        .join(UserRole, UserRole.user_id == User.id)
        .join(RolePermission, RolePermission.role_id == UserRole.role_id)
        .join(Permission, Permission.id == RolePermission.permission_id)
        .where(Permission.name == permission, User.enabled.is_(True))
        .distinct()
    )
    return list(result.scalars().all())


async def notify_alert(
    session: AsyncSession,
    *,
    kind: str,
    title: str,
    body: str | None,
    permission: str = "device.read",
    task_id: uuid.UUID | None = None,
) -> int:
    """Create in-app alerts and queue external delivery for a device event."""
    recipients = await alert_recipient_ids(session, permission)
    title = title[:256]
    body = body[:500] if body else body
    if recipients:
        for user_id in recipients:
            session.add(
                Notification(
                    user_id=user_id, kind=kind, title=title, body=body, task_id=task_id
                )
            )
    else:
        session.add(
            Notification(user_id=None, kind=kind, title=title, body=body, task_id=task_id)
        )
    await session.flush()
    await _enqueue_external(
        session,
        recipients=recipients,
        kind=kind,
        title=title,
        body=body,
        task_id=task_id,
    )
    return len(recipients) or 1


async def notify_camera_checks(
    session: AsyncSession,
    *,
    device_id: uuid.UUID,
    hostname: str,
    previous: dict[str, str] | None,
    checks: list[dict],
) -> int:
    """Notify only when a camera check is new or becomes worse."""
    rank = {"ok": 0, "unknown": 1, "warning": 2, "critical": 3}
    changed: list[dict] = []
    for check in checks:
        status = str(check.get("status") or "")
        if status not in {"warning", "critical"}:
            continue
        before = (previous or {}).get(str(check.get("id")))
        if before is None or rank.get(status, 0) > rank.get(before, 0):
            changed.append(check)
    if not changed:
        return 0
    worst = "critical" if any(c.get("status") == "critical" for c in changed) else "warning"
    lines = [
        f"{c.get('label') or c.get('id')}: {c.get('status')} - {c.get('message')}"
        for c in changed
    ]
    return await notify_alert(
        session,
        kind="camera_check",
        title=f"Camera alert ({worst}): {hostname}",
        body=f"Device {device_id}: " + "; ".join(lines),
    )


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
        await session.flush()
        await _enqueue_external(
            session,
            recipients=recipients,
            kind="approval_expiring",
            title=title,
            body=body,
            task_id=plan.task_id,
        )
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
