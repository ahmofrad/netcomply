"""Credential profile API (API.md §10). Secret material never round-trips."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import CredentialProfileCreate, CredentialProfileOut, SecretPayload
from app.core.auth import CurrentUser, require
from app.core.errors import ErrorCode, NetcomplyError
from app.core.idempotency import idempotency_lookup, idempotency_store
from app.credentials.service import CredentialProfileService, serialize_profile
from app.database.session import get_db

router = APIRouter(prefix="/credential-profiles", tags=["credential-profiles"])


class CredentialProfileUpdate(BaseModel):
    """Rename or rotate secrets. Empty fields stay untouched; pass
    enable_secret as "" to clear it."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=128)
    secret_reference: str | None = Field(default=None, max_length=512)
    username_hint: str | None = Field(default=None, max_length=128)
    secret: SecretPayload | None = None


@router.post("", status_code=201, response_model=CredentialProfileOut)
async def create_credential_profile(
    payload: CredentialProfileCreate,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("credential.create")),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    body = payload.model_dump(mode="json", exclude={"secret"})  # never hash secrets into keys
    replay = await idempotency_lookup(session, current, "credentials.create", idempotency_key, body)
    if replay is not None:
        return replay
    if payload.provider == "database_encrypted" and (
        not payload.secret or not payload.secret.password
    ):
        raise NetcomplyError(
            "A password is required when creating a credential profile.",
            code=ErrorCode.VALIDATION_FAILED,
            http_status=422,
        )
    service = CredentialProfileService(session)
    profile = await service.create(
        name=payload.name,
        provider=payload.provider,
        secret_reference=payload.secret_reference,
        username=payload.secret.username if payload.secret else payload.username_hint,
        password=payload.secret.password if payload.secret else None,
        enable_secret=payload.secret.enable_secret if payload.secret else None,
    )
    out = serialize_profile(profile)
    await idempotency_store(session, current, "credentials.create", idempotency_key, body, out)
    await session.commit()
    return out


@router.get("", response_model=dict)
async def list_credential_profiles(
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("credential.read")),
):
    service = CredentialProfileService(session)
    profiles = await service.list()
    return {"items": [serialize_profile(p) for p in profiles]}


@router.patch("/{profile_id}", response_model=CredentialProfileOut)
async def update_credential_profile(
    profile_id: uuid.UUID,
    payload: CredentialProfileUpdate,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("credential.create")),
):
    service = CredentialProfileService(session)
    profile = await service.update(
        profile_id,
        name=payload.name,
        secret_reference=payload.secret_reference,
        username=payload.secret.username if payload.secret else payload.username_hint,
        password=payload.secret.password if payload.secret else None,
        enable_secret=payload.secret.enable_secret if payload.secret else None,
    )
    return serialize_profile(profile)


@router.post("/{profile_id}/disable", response_model=CredentialProfileOut)
async def disable_credential_profile(
    profile_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("credential.create")),
):
    service = CredentialProfileService(session)
    return serialize_profile(await service.disable(profile_id))
