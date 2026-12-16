"""Approval delegation (Item 11).

An approver names a backup approver for a date range. The delegate must
already hold ``task.approve``; approvals they make during the window record
``delegated_from_user_id`` so the audit trail shows who acted on whose
behalf. Delegates also receive the approver notifications in that window.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.planning import ApprovalDelegation
from app.models.rbac import Permission, RolePermission, User, UserRole


async def active_delegate_ids(
    session: AsyncSession, approver_ids: list[uuid.UUID], *, at: datetime | None = None
) -> list[uuid.UUID]:
    """Delegates of the given approvers whose window covers ``at``."""
    if not approver_ids:
        return []
    now = at or datetime.now(UTC)
    rows = (
        (
            await session.execute(
                select(ApprovalDelegation.delegate_id)
                .join(User, User.id == ApprovalDelegation.delegate_id)
                .where(
                    ApprovalDelegation.delegator_id.in_(approver_ids),
                    ApprovalDelegation.starts_at <= now,
                    ApprovalDelegation.ends_at > now,
                    User.enabled.is_(True),
                )
                .distinct()
            )
        )
        .scalars()
        .all()
    )
    return list(rows)


async def acting_delegation(
    session: AsyncSession, actor_id: uuid.UUID, *, at: datetime | None = None
) -> ApprovalDelegation | None:
    """Return an active delegation under which ``actor_id`` may act.

    The actor must be enabled and hold task.approve; the delegator must be
    an enabled approver.
    """
    now = at or datetime.now(UTC)
    row = (
        await session.execute(
            select(ApprovalDelegation)
            .join(User, User.id == ApprovalDelegation.delegator_id)
            .where(
                ApprovalDelegation.delegate_id == actor_id,
                ApprovalDelegation.starts_at <= now,
                ApprovalDelegation.ends_at > now,
                User.enabled.is_(True),
            )
            .order_by(ApprovalDelegation.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    if not await has_permission(session, row.delegator_id, "task.approve"):
        return None
    return row


async def has_permission(session: AsyncSession, user_id: uuid.UUID, permission: str) -> bool:
    row = (
        await session.execute(
            select(Permission.id)
            .join(RolePermission, RolePermission.permission_id == Permission.id)
            .join(UserRole, UserRole.role_id == RolePermission.role_id)
            .join(User, User.id == UserRole.user_id)
            .where(
                User.id == user_id,
                User.enabled.is_(True),
                Permission.name == permission,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return row is not None
