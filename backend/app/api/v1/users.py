"""User administration (admin only). Minimal v0.1 surface."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.audit.service import AuditService
from app.core.auth import CurrentUser, hash_password, require
from app.core.enums import AuditEventType
from app.core.errors import (
    ErrorCode,
    NetcomplyError,
    NotFoundError,
    ValidationFailedError,
)
from app.database.session import get_db
from app.models.mcp import McpGroup, McpGroupMember
from app.models.rbac import Role, User

router = APIRouter(prefix="/users", tags=["users"])


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=8)
    display_name: str = Field(default="", max_length=256)
    email: str | None = None
    roles: list[str] = Field(default_factory=lambda: ["viewer"])


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, max_length=256)
    roles: list[str] | None = None
    password: str | None = Field(default=None, min_length=8)


class McpGroupCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=r"^[a-z][a-z0-9_\-]{0,63}$")
    description: str | None = Field(default=None, max_length=512)
    user_ids: list[uuid.UUID] = Field(default_factory=list, max_length=1000)


class McpGroupMembers(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_ids: list[uuid.UUID] = Field(max_length=1000)


class UserOut(BaseModel):
    id: str
    username: str
    display_name: str
    enabled: bool
    roles: list[str]
    auth_provider: str = "local"
    created_at: str | None = None


def _serialize(user: User) -> UserOut:
    return UserOut(
        id=str(user.id),
        username=user.username,
        display_name=user.display_name,
        enabled=user.enabled,
        roles=[r.name for r in user.roles],
        auth_provider=user.auth_provider,
        created_at=user.created_at.isoformat() if user.created_at else None,
    )


mcp_groups_router = APIRouter(prefix="/mcp-groups", tags=["mcp-access-groups"])


async def serialize_group(session: AsyncSession, group: McpGroup) -> dict:
    user_ids = (
        (
            await session.execute(
                select(McpGroupMember.user_id).where(McpGroupMember.group_id == group.id)
            )
        )
        .scalars()
        .all()
    )
    return {
        "id": str(group.id),
        "name": group.name,
        "description": group.description,
        "user_ids": [str(user_id) for user_id in user_ids],
        "built_in": group.name == "everyone",
    }


@mcp_groups_router.get("")
async def list_mcp_groups(
    session: AsyncSession = Depends(get_db), _: CurrentUser = Depends(require("mcp.manage"))
):
    groups = (await session.execute(select(McpGroup).order_by(McpGroup.name))).scalars()
    return {"items": [await serialize_group(session, group) for group in groups]}


@mcp_groups_router.post("", status_code=201)
async def create_mcp_group(
    payload: McpGroupCreate,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("mcp.manage")),
):
    existing = (
        await session.execute(select(McpGroup).where(McpGroup.name == payload.name))
    ).scalar_one_or_none()
    if existing is not None:
        raise ValidationFailedError("An MCP access group with this name already exists.")
    group = McpGroup(name=payload.name, description=payload.description)
    session.add(group)
    await session.flush()
    await replace_members(session, group, payload.user_ids)
    await AuditService(session).record(
        AuditEventType.MCP_ACCESS_GROUP_CREATED,
        actor_user_id=current.id,
        metadata={"access_group": group.name},
    )
    result = await serialize_group(session, group)
    await session.commit()
    return result


async def replace_members(
    session: AsyncSession, group: McpGroup, user_ids: list[uuid.UUID]
) -> None:
    if group.name == "everyone":
        raise ValidationFailedError("The Everyone group is managed automatically.")
    unique_ids = list(dict.fromkeys(user_ids))
    users = (await session.execute(select(User).where(User.id.in_(unique_ids)))).scalars().all()
    if len(users) != len(unique_ids):
        raise ValidationFailedError("One or more users do not exist.")
    await session.execute(delete(McpGroupMember).where(McpGroupMember.group_id == group.id))
    session.add_all([McpGroupMember(group_id=group.id, user_id=user_id) for user_id in unique_ids])


@mcp_groups_router.put("/{group_id}/members")
async def update_mcp_group_members(
    group_id: uuid.UUID,
    payload: McpGroupMembers,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("mcp.manage")),
):
    group = await session.get(McpGroup, group_id)
    if group is None:
        raise NotFoundError("MCP access group not found.")
    await replace_members(session, group, payload.user_ids)
    await AuditService(session).record(
        AuditEventType.MCP_ACCESS_GROUP_MEMBERS_UPDATED,
        actor_user_id=current.id,
        metadata={"access_group": group.name, "user_count": len(set(payload.user_ids))},
    )
    result = await serialize_group(session, group)
    await session.commit()
    return result


@router.get("", response_model=list[UserOut])
async def list_users(
    current: CurrentUser = Depends(require("user.manage")),
    session: AsyncSession = Depends(get_db),
):
    result = await session.execute(
        select(User).options(selectinload(User.roles)).order_by(User.username)
    )
    return [_serialize(u) for u in result.scalars().all()]


@router.post("", status_code=201, response_model=UserOut)
async def create_user(
    payload: UserCreate,
    current: CurrentUser = Depends(require("user.manage")),
    session: AsyncSession = Depends(get_db),
):
    existing = (
        await session.execute(select(User).where(User.username == payload.username))
    ).scalar_one_or_none()
    everyone = (
        await session.execute(select(McpGroup).where(McpGroup.name == "everyone"))
    ).scalar_one_or_none()
    if existing is not None:
        raise NetcomplyError(
            "A user with this username already exists.",
            code=ErrorCode.VALIDATION_FAILED,
            http_status=409,
        )

    role_result = await session.execute(select(Role).where(Role.name.in_(payload.roles)))
    roles = list(role_result.scalars().all())
    if len(roles) != len(set(payload.roles)):
        raise NetcomplyError(
            "One or more roles do not exist.",
            code=ErrorCode.VALIDATION_FAILED,
            http_status=422,
            details={"roles": payload.roles},
        )

    user = User(
        username=payload.username,
        display_name=payload.display_name or payload.username,
        email=payload.email,
        password_hash=hash_password(payload.password),
        auth_provider="local",
        enabled=True,
    )
    user.roles = roles  # assign before flush: no lazy collection load
    session.add(user)
    await session.flush()
    if everyone is not None:
        session.add(McpGroupMember(group_id=everyone.id, user_id=user.id))
    await AuditService(session).record(
        AuditEventType.USER_CREATED,
        actor_user_id=current.id,
        metadata={"username": user.username, "roles": payload.roles},
    )
    await session.commit()
    await session.refresh(user, attribute_names=["created_at"])
    return _serialize(user)


@router.patch("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: uuid.UUID,
    payload: UserUpdate,
    current: CurrentUser = Depends(require("user.manage")),
    session: AsyncSession = Depends(get_db),
):
    """Edit roles, display name, or reset a password (admin only).

    An admin cannot change their own roles: that is how an account locks
    itself out of user management. Password reset also kills no session; the
    user's next sign-in uses the new password.
    """
    result = await session.execute(
        select(User).where(User.id == user_id).options(selectinload(User.roles))
    )
    user = result.scalar_one_or_none()
    if user is None:
        raise NotFoundError("User not found.")

    changed: list[str] = []
    if payload.display_name is not None:
        user.display_name = payload.display_name.strip() or user.username
        changed.append("display_name")
    if payload.roles is not None:
        unique_roles = list(dict.fromkeys(payload.roles))
        role_rows = (
            (await session.execute(select(Role).where(Role.name.in_(unique_roles))))
            .scalars()
            .all()
        )
        if len(role_rows) != len(unique_roles):
            raise NetcomplyError(
                "One or more roles do not exist.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=422,
                details={"roles": unique_roles},
            )
        if current.id == user.id:
            raise ValidationFailedError("You cannot change your own roles.")
        was_admin = any(role.name == "admin" for role in user.roles)
        if was_admin and "admin" not in unique_roles:
            admin_count = (
                await session.execute(
                    select(func.count(User.id))
                    .join(User.roles)
                    .where(Role.name == "admin", User.enabled.is_(True))
                )
            ).scalar_one()
            if admin_count <= 1:
                raise ValidationFailedError("At least one administrator must remain.")
        user.roles = list(role_rows)
        changed.append("roles")
    if payload.password is not None:
        user.password_hash = hash_password(payload.password)
        # Invalidate every token issued before the reset.
        user.token_version = (user.token_version or 0) + 1
        changed.append("password")

    if not changed:
        raise ValidationFailedError("Nothing to update.")
    await AuditService(session).record(
        AuditEventType.USER_UPDATED,
        actor_user_id=current.id,
        metadata={"username": user.username, "fields": changed},
    )
    await session.commit()
    return _serialize(user)


@router.post("/{user_id}/enable", response_model=UserOut)
async def enable_user(
    user_id: uuid.UUID,
    current: CurrentUser = Depends(require("user.manage")),
    session: AsyncSession = Depends(get_db),
):
    """Re-enable a disabled account (the reverse of disable).

    The password hash and roles are unchanged by disable, so enabling restores
    the account exactly as it was. Tokens are not revived; the user signs in
    again.
    """
    result = await session.execute(
        select(User).where(User.id == user_id).options(selectinload(User.roles))
    )
    user = result.scalar_one_or_none()
    if user is None:
        raise NotFoundError("User not found.")
    user.enabled = True
    await AuditService(session).record(
        AuditEventType.USER_ENABLED,
        actor_user_id=current.id,
        metadata={"username": user.username},
    )
    await session.commit()
    return _serialize(user)


@router.post("/{user_id}/disable", response_model=UserOut)
async def disable_user(
    user_id: uuid.UUID,
    current: CurrentUser = Depends(require("user.manage")),
    session: AsyncSession = Depends(get_db),
):
    result = await session.execute(
        select(User).where(User.id == user_id).options(selectinload(User.roles))
    )
    user = result.scalar_one_or_none()
    if user is None:
        raise NotFoundError("User not found.")
    if current.id == user.id:
        raise NetcomplyError(
            "You cannot disable your own account.",
            code=ErrorCode.VALIDATION_FAILED,
            http_status=422,
        )
    user.enabled = False
    await AuditService(session).record(
        AuditEventType.USER_DISABLED,
        actor_user_id=current.id,
        metadata={"username": user.username},
    )
    await session.commit()
    return _serialize(user)
