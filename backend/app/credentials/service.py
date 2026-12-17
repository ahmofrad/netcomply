"""Credential profile service: validation + storage. Secrets are encrypted
before they touch the database and never returned by this module."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import SecretProviderType
from app.core.errors import ErrorCode, NetcomplyError, NotFoundError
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
        provider: str = SecretProviderType.DATABASE_ENCRYPTED.value,
        secret_reference: str | None = None,
        username: str | None = None,
        password: str | None = None,
        enable_secret: str | None = None,
    ) -> CredentialProfile:
        if provider == SecretProviderType.VAULT.value:
            ref = (secret_reference or "").strip()
            if not ref:
                raise NetcomplyError(
                    "secret_reference is required for Vault credential profiles.",
                    code=ErrorCode.VALIDATION_FAILED,
                    http_status=422,
                )
            profile = CredentialProfile(
                name=name,
                provider_type=SecretProviderType.VAULT.value,
                secret_reference=ref,
                username_hint=(username or "").strip() or None,
                encrypted_secret_blob=None,
                encrypted_enable_secret=None,
            )
        else:
            if not password:
                raise NetcomplyError(
                    "A password is required when creating a credential profile.",
                    code=ErrorCode.VALIDATION_FAILED,
                    http_status=422,
                )
            profile = CredentialProfile(
                name=name,
                provider_type=SecretProviderType.DATABASE_ENCRYPTED.value,
                username_hint=username or "",
                encrypted_secret_blob=encrypt(f"{username or ''}\n{password}"),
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

    async def update(
        self,
        profile_id,
        *,
        name: str | None = None,
        secret_reference: str | None = None,
        username: str | None = None,
        password: str | None = None,
        enable_secret: str | None = None,
    ) -> CredentialProfile:
        """Rename, update Vault reference, or rotate secrets."""
        profile = await self.get(profile_id)
        if name is not None:
            existing = (
                await self.session.execute(
                    select(CredentialProfile).where(
                        CredentialProfile.name == name, CredentialProfile.id != profile.id
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                raise NetcomplyError(
                    "A credential profile with this name already exists.",
                    code=ErrorCode.VALIDATION_FAILED,
                    http_status=409,
                )
            profile.name = name
        if secret_reference is not None:
            profile.secret_reference = secret_reference.strip() or None
        if username is not None:
            profile.username_hint = username
        if password is not None and profile.provider_type != SecretProviderType.VAULT.value:
            current_username = username or profile.username_hint or ""
            profile.encrypted_secret_blob = encrypt(f"{current_username}\n{password}")
        if enable_secret is not None and profile.provider_type != SecretProviderType.VAULT.value:
            profile.encrypted_enable_secret = encrypt(enable_secret) if enable_secret else None
        from datetime import UTC, datetime

        profile.last_rotated_at = datetime.now(UTC)
        await self.session.commit()
        await self.session.refresh(profile)
        return profile

    async def disable(self, profile_id) -> CredentialProfile:
        """Soft-disable; blocked while enabled devices reference the profile."""
        from sqlalchemy import select as sa_select

        from app.models.inventory import Device

        profile = await self.get(profile_id)
        referenced = (
            (
                await self.session.execute(
                    sa_select(Device).where(
                        Device.credential_profile_id == profile.id, Device.enabled.is_(True)
                    )
                )
            )
            .scalars()
            .all()
        )
        if referenced:
            raise NetcomplyError(
                "Credential profile is in use by enabled devices; reassign them first.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=409,
                details={"devices": [d.hostname for d in referenced]},
            )
        profile.enabled = False
        await self.session.commit()
        return profile


def serialize_profile(profile: CredentialProfile) -> dict:
    """Public shape — never includes secret material (API.md §10)."""
    return {
        "id": str(profile.id),
        "name": profile.name,
        "provider": profile.provider_type,
        "secret_reference": profile.secret_reference,
        "username_hint": profile.username_hint,
        "has_enable_secret": profile.encrypted_enable_secret is not None,
        "secret": REDACTED if (profile.encrypted_secret_blob or profile.secret_reference) else None,
        "enabled": profile.enabled,
        "created_at": profile.created_at.isoformat() if profile.created_at else None,
    }
