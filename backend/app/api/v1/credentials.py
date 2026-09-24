"""Credential profile API (API.md §10). Secret material never round-trips."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import CredentialProfileCreate, CredentialProfileOut
from app.core.auth import CurrentUser, require
from app.core.idempotency import idempotency_lookup, idempotency_store
from app.credentials.service import CredentialProfileService, serialize_profile
from app.database.session import get_db

router = APIRouter(prefix="/credential-profiles", tags=["credential-profiles"])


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
    service = CredentialProfileService(session)
    profile = await service.create(
        name=payload.name,
        username=payload.secret.username,
        password=payload.secret.password,
        enable_secret=payload.secret.enable_secret,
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
