"""Crypto round-trip tests for the local secret provider (SECURITY.md §8)."""

import os

import pytest

os.environ.setdefault(
    "NETCOMPLY_SECRET_ENCRYPTION_KEY", "Zm9vYmFyZm9vYmFyZm9vYmFyZm9vYmFyZm9vYmFyZm8="
)

from cryptography.fernet import Fernet

from app.core.config import get_settings
from app.credentials import crypto


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.setenv("NETCOMPLY_SECRET_ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_encrypt_decrypt_roundtrip():
    ciphertext = crypto.encrypt("my-secret-password")
    assert ciphertext != "my-secret-password"
    assert crypto.decrypt(ciphertext) == "my-secret-password"


def test_decrypt_with_wrong_key_fails(monkeypatch):
    ciphertext = crypto.encrypt("payload")
    monkeypatch.setenv("NETCOMPLY_SECRET_ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    with pytest.raises(crypto.SecretEncryptionError):
        crypto.decrypt(ciphertext)


def test_missing_key_fails_closed(monkeypatch):
    monkeypatch.delenv("NETCOMPLY_SECRET_ENCRYPTION_KEY", raising=False)
    get_settings.cache_clear()
    try:
        with pytest.raises(crypto.SecretEncryptionError):
            crypto.encrypt("anything")
    finally:
        # Restore the env var and rebuild the cached settings so later test
        # modules don't inherit the cleared-key state (suite-order coupling).
        monkeypatch.setenv("NETCOMPLY_SECRET_ENCRYPTION_KEY", Fernet.generate_key().decode())
        get_settings.cache_clear()
