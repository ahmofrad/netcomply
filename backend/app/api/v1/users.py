"""User administration (admin only). Minimal v0.1 surface."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.audit.service import AuditService
from app.core.auth import CurrentUser, hash_password, require
from app.core.enums import AuditEventType
from app.core.errors import ErrorCode, NetcomplyError, NotFoundError
from app.database.session import get_db
from app.models.rbac import Role, User

router = APIRouter(prefix="/users", tags=["users"])


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=8)
    display_name: str = Field(default="", max_length=256)
    email: str | None = None
    roles: list[str] = Field(default_factory=lambda: ["viewer"])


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
    await AuditService(session).record(
        AuditEventType.USER_CREATED,
        actor_user_id=current.id,
        metadata={"username": user.username, "roles": payload.roles},
    )
    await session.commit()
    await session.refresh(user, attribute_names=["created_at"])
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
    await session.commit()
    return _serialize(user)
