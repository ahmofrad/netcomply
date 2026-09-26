"""Authentication endpoints (API.md §8)."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.core.auth import (
    CurrentUser,
    get_current_user,
    issue_token,
    verify_password,
)
from app.core.enums import AuditEventType
from app.core.errors import ErrorCode, NetcomplyError
from app.core.ratelimit import rate_limit
from app.database.session import get_db
from app.models.rbac import User

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str
    password: str


class LoginResponse(BaseModel):
    user: dict
    access_token: str


class MeResponse(BaseModel):
    id: str | None
    username: str
    display_name: str | None = None
    permissions: list[str]


@router.post(
    "/login",
    response_model=LoginResponse,
    dependencies=[Depends(rate_limit("auth.login", per_minute=10))],
)
async def login(payload: LoginRequest, session: AsyncSession = Depends(get_db)):
    result = await session.execute(
        select(User).where(User.username == payload.username, User.enabled.is_(True))
    )
    user = result.scalar_one_or_none()
    audit = AuditService(session)
    if (
        user is None
        or user.password_hash is None
        or not verify_password(user.password_hash, payload.password)
    ):
        await audit.record(
            AuditEventType.USER_LOGIN, metadata={"result": "failed", "username": payload.username}
        )
        await session.commit()
        raise NetcomplyError(
            "Invalid username or password.",
            code=ErrorCode.AUTHENTICATION_FAILED,
            http_status=401,
        )

    user.last_login_at = datetime.now(UTC)
    token = issue_token(user)
    await audit.record(
        AuditEventType.USER_LOGIN,
        actor_user_id=user.id,
        metadata={"result": "success"},
    )
    await session.commit()
    return LoginResponse(
        user={
            "id": str(user.id),
            "username": user.username,
            "display_name": user.display_name,
        },
        access_token=token,
    )


@router.get("/me", response_model=MeResponse)
async def me(current: CurrentUser = Depends(get_current_user)):
    return MeResponse(
        id=str(current.id) if current.id else None,
        username=current.username,
        display_name=current.user.display_name if current.user else None,
        permissions=sorted(current.permissions),
    )
