"""Secret provider abstraction (SECURITY.md §8, DATA_MODEL.md §12).

Application logic depends on SecretProvider, not on PostgreSQL storage.
Decrypted values must be used immediately and never logged or serialized.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.core.config import get_settings
from app.core.enums import SecretProviderType
from app.core.errors import ErrorCode, NetcomplyError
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


class VaultSecretProvider:
    """HashiCorp Vault KV v2/v1 secret provider using profile.secret_reference."""

    async def get_device_secret(self, profile: CredentialProfile) -> DeviceSecret:
        settings = get_settings()
        if not settings.vault_addr or not settings.vault_token:
            raise NetcomplyError(
                "HashiCorp Vault is not configured (NETCOMPLY_VAULT_ADDR / NETCOMPLY_VAULT_TOKEN).",
                code=ErrorCode.AI_PROVIDER_ERROR,
                http_status=503,
            )
        ref = (profile.secret_reference or "").strip().strip("/")
        if not ref:
            raise NetcomplyError(
                "Vault credential profile has no secret_reference path.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=422,
            )
        mount = (settings.vault_mount or "secret").strip("/")
        if ref.startswith(f"{mount}/data/"):
            api_path = f"v1/{ref}"
        elif "/data/" in ref:
            api_path = f"v1/{ref}"
        else:
            api_path = f"v1/{mount}/data/{ref}"
        url = f"{settings.vault_addr.rstrip('/')}/{api_path}"
        headers = {"X-Vault-Token": settings.vault_token}
        if settings.vault_namespace:
            headers["X-Vault-Namespace"] = settings.vault_namespace
        verify: bool | str = (
            settings.vault_ca_bundle if settings.vault_ca_bundle else settings.vault_verify_tls
        )
        try:
            import httpx

            async with httpx.AsyncClient(
                timeout=max(1, settings.vault_timeout_seconds), verify=verify
            ) as client:
                resp = await client.get(url, headers=headers)
                resp.raise_for_status()
                body = resp.json()
        except Exception as exc:
            raise NetcomplyError(
                f"Failed to retrieve secret from HashiCorp Vault: {type(exc).__name__}.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=502,
            ) from exc

        payload = body.get("data") if isinstance(body, dict) else None
        if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
            payload = payload["data"]  # KV v2 envelope
        if not isinstance(payload, dict):
            raise NetcomplyError(
                "Vault secret payload is missing or invalid.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=502,
            )
        username = str(payload.get("username") or profile.username_hint or "").strip()
        password = str(payload.get("password") or "")
        if not username or not password:
            raise NetcomplyError(
                "Vault secret must include 'username' and 'password' keys.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=422,
            )
        raw_enable = payload.get("enable_secret")
        enable_secret = str(raw_enable) if raw_enable else None
        return DeviceSecret(username=username, password=password, enable_secret=enable_secret)


def get_secret_provider(provider_type: str | None = None) -> SecretProvider:
    kind = (provider_type or SecretProviderType.DATABASE_ENCRYPTED.value).lower()
    if kind == SecretProviderType.DATABASE_ENCRYPTED.value:
        return LocalEncryptedSecretProvider()
    if kind == SecretProviderType.VAULT.value:
        return VaultSecretProvider()
    raise NetcomplyError(
        f"Unsupported secret provider '{provider_type}'.",
        code=ErrorCode.VALIDATION_FAILED,
        http_status=422,
    )
