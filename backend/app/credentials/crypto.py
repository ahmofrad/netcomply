"""Application-layer encryption for the local secret provider (SECURITY.md §8).

Key material comes from NETCOMPLY_SECRET_ENCRYPTION_KEY (outside the DB).
"""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings
from app.core.errors import NetcomplyError


class SecretEncryptionError(NetcomplyError):
    pass


def _fernet() -> Fernet:
    key = get_settings().secret_encryption_key
    if not key:
        raise SecretEncryptionError(
            "Secret encryption key is not configured. "
            "Set NETCOMPLY_SECRET_ENCRYPTION_KEY (Fernet key) outside the database."
        )
    try:
        return Fernet(key.encode() if isinstance(key, str) else key)
    except (ValueError, TypeError) as exc:
        raise SecretEncryptionError("Secret encryption key is not a valid Fernet key.") from exc


def encrypt(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt(ciphertext: str) -> str:
    try:
        return _fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise SecretEncryptionError(
            "Stored secret cannot be decrypted with the configured key."
        ) from exc
