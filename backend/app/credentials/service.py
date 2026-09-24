"""Credential profile service: validation + storage. Secrets are encrypted
before they touch the database and never returned by this module."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.core.security import REDACTED
from app.credentials.crypto import encrypt
from app.models.inventory import CredentialProfile


class CredentialProfileService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        *,
        name: str,
        username: str,
        password: str,
        enable_secret: str | None = None,
    ) -> CredentialProfile:
        profile = CredentialProfile(
            name=name,
            username_hint=username,
            encrypted_secret_blob=encrypt(f"{username}\n{password}"),
            encrypted_enable_secret=encrypt(enable_secret) if enable_secret else None,
        )
        self.session.add(profile)
        await self.session.commit()
        await self.session.refresh(profile)
        return profile

    async def list(self) -> list[CredentialProfile]:
        result = await self.session.execute(
            select(CredentialProfile).order_by(CredentialProfile.name)
        )
        return list(result.scalars().all())

    async def get(self, profile_id) -> CredentialProfile:
        profile = await self.session.get(CredentialProfile, profile_id)
        if profile is None:
            raise NotFoundError("Credential profile not found.")
        return profile


def serialize_profile(profile: CredentialProfile) -> dict:
    """Public shape — never includes secret material (API.md §10)."""
    return {
        "id": str(profile.id),
        "name": profile.name,
        "provider": profile.provider_type,
        "username_hint": profile.username_hint,
        "has_enable_secret": profile.encrypted_enable_secret is not None,
        "secret": REDACTED if profile.encrypted_secret_blob else None,
        "enabled": profile.enabled,
        "created_at": profile.created_at.isoformat() if profile.created_at else None,
    }
