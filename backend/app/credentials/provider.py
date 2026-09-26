"""Secret provider abstraction (SECURITY.md §8, DATA_MODEL.md §12).

Application logic depends on SecretProvider, not on PostgreSQL storage.
Decrypted values must be used immediately and never logged or serialized.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.credentials.crypto import decrypt
from app.models.inventory import CredentialProfile


@dataclass(frozen=True)
class DeviceSecret:
    """Decrypted credentials. Handle with care: never log, never serialize."""

    username: str
    password: str
    enable_secret: str | None = None


class SecretProvider(Protocol):
    async def get_device_secret(self, profile: CredentialProfile) -> DeviceSecret: ...


class LocalEncryptedSecretProvider:
    """v0.1 provider: application-layer Fernet encryption, stored in PostgreSQL."""

    async def get_device_secret(self, profile: CredentialProfile) -> DeviceSecret:
        if not profile.encrypted_secret_blob:
            from app.core.errors import ErrorCode, NetcomplyError

            raise NetcomplyError(
                "Credential profile has no stored secret.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=422,
            )
        blob = decrypt(profile.encrypted_secret_blob)
        username, _, password = blob.partition("\n")
        enable_secret = (
            decrypt(profile.encrypted_enable_secret) if profile.encrypted_enable_secret else None
        )
        return DeviceSecret(username=username, password=password, enable_secret=enable_secret)
