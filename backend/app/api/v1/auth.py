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

    if user is None:
        # No local account: the directory may know them (LDAP bind + group
        # mapping with JIT provisioning). Same 401 shape either way — the
        # response never reveals which path failed.
        from app.identity.ldap import LdapService

        user = await LdapService(session).authenticate(payload.username, payload.password)
    elif user.auth_provider == "ldap":
        # Known directory user: authenticate against LDAP with their DN.
        from app.identity.ldap import LdapService

        ldap_user = await LdapService(session).authenticate(payload.username, payload.password)
        user = ldap_user if ldap_user is not None and ldap_user.id == user.id else None

    if user is None or (
        user.auth_provider == "local"
        and (
            user.password_hash is None or not verify_password(user.password_hash, payload.password)
        )
    ):
        from app.core import alerts
        from app.core.config import get_settings
        from app.core.logging import get_logger
        from app.core.metrics import inc

        inc("netcomply_login_failures_total")
        get_logger(__name__).warning("login_failed", username=payload.username)
        settings = get_settings()
        alerts.record_burst(
            "login_failures",
            threshold=settings.login_failure_alert_threshold,
            window_seconds=settings.login_failure_window_seconds,
            event="alert_login_failure_burst",
        )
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
        metadata={"result": "success", "provider": user.auth_provider},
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
