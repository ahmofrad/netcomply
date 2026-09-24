"""Startup seeding: permissions, roles, and the initial admin user.

Idempotent; safe to run on every boot. Production requires
NETCOMPLY_ADMIN_PASSWORD on first boot — fail closed otherwise.
"""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.core.auth import ALL_PERMISSIONS, ROLE_PERMISSIONS, hash_password
from app.core.config import get_settings
from app.core.enums import AuditEventType
from app.core.logging import get_logger
from app.models.rbac import Permission, Role, User

log = get_logger(__name__)


async def seed_rbac(session: AsyncSession) -> None:
    existing = {
        p.name: p for p in (await session.execute(select(Permission))).scalars().all()
    }
    for name in ALL_PERMISSIONS:
        if name not in existing:
            session.add(Permission(name=name, description=f"Permission: {name}"))
    await session.flush()
    existing = {p.name: p for p in (await session.execute(select(Permission))).scalars().all()}

    from sqlalchemy.orm import selectinload

    for role_name, permission_names in ROLE_PERMISSIONS.items():
        result = await session.execute(
            select(Role)
            .where(Role.name == role_name)
            .options(selectinload(Role.permissions))
        )
        role = result.scalar_one_or_none()
        if role is None:
            role = Role(
                name=role_name,
                description=f"Built-in role: {role_name}",
                created_at=datetime.now(UTC),
            )
            session.add(role)
        # Assign while pending or eagerly loaded — never trigger lazy IO here.
        role.permissions = [existing[p] for p in permission_names if p in existing]
    await session.commit()


async def seed_admin(session: AsyncSession) -> None:
    settings = get_settings()
    user_count = (
        await session.execute(select(func.count(User.id)))
    ).scalar_one()
    if user_count > 0:
        return

    password = settings.admin_password
    if not password:
        if settings.environment == "development":
            password = "netcomply-dev"  # noqa: S105 - documented dev-only default, loudly logged
            log.warning(
                "dev_admin_created",
                note="Default development admin password in use; set NETCOMPLY_ADMIN_PASSWORD.",
            )
        else:
            log.error(
                "admin_bootstrap_missing",
                note="No users exist and NETCOMPLY_ADMIN_PASSWORD is not set. "
                "The system has no administrator; set it and restart.",
            )
            return

    role = (await session.execute(select(Role).where(Role.name == "admin"))).scalar_one()
    admin = User(
        username=settings.admin_username,
        display_name="Administrator",
        password_hash=hash_password(password),
        auth_provider="local",
        enabled=True,
    )
    admin.roles = [role]  # assign while pending — never lazy-load in async
    session.add(admin)
    await session.flush()
    await AuditService(session).record(
        AuditEventType.SYSTEM_ADMIN_SEEDED,
        metadata={"username": admin.username},
    )
    await session.commit()
    log.info("admin_user_seeded", username=settings.admin_username)


async def run_seeds(session: AsyncSession) -> None:
    await seed_rbac(session)
    await seed_admin(session)
