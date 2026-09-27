"""Credential profile management: rotate, rename, disable, reference guard."""

from __future__ import annotations

import itertools
import uuid

import pytest

pytestmark = pytest.mark.integration

# Deterministic per-file IP allocation (session DB persists across tests).
_ips = itertools.count(1)


async def _profile(client, name: str) -> dict:
    resp = await client.post(
        "/api/v1/credential-profiles",
        json={
            "name": name,
            "secret": {"username": "netauto", "password": "first-secret", "enable_secret": None},
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def test_create_requires_password(client):
    resp = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"nopw-{uuid.uuid4().hex[:6]}", "secret": {"username": "u"}},
    )
    assert resp.status_code == 422


async def test_rotate_password_never_echoes_secret(client):
    profile = await _profile(client, f"rotate-{uuid.uuid4().hex[:6]}")
    resp = await client.patch(
        f"/api/v1/credential-profiles/{profile['id']}",
        json={"secret": {"username": "netauto", "password": "rotated-secret-999"}},
    )
    assert resp.status_code == 200, resp.text
    assert "rotated-secret-999" not in resp.text
    assert "first-secret" not in resp.text

    # The rotated secret actually decrypts to the new value.
    from sqlalchemy import select

    from app.credentials.provider import LocalEncryptedSecretProvider
    from app.database.session import get_sessionmaker
    from app.models.inventory import CredentialProfile

    async with get_sessionmaker()() as s:
        row = (
            await s.execute(
                select(CredentialProfile).where(CredentialProfile.id == uuid.UUID(profile["id"]))
            )
        ).scalar_one()
        secret = await LocalEncryptedSecretProvider().get_device_secret(row)
        assert secret.password == "rotated-secret-999"


async def test_rename_and_clear_enable_secret(client):
    profile = await _profile(client, f"ren-{uuid.uuid4().hex[:6]}")
    # Set an enable secret first.
    await client.patch(
        f"/api/v1/credential-profiles/{profile['id']}",
        json={"secret": {"username": "netauto", "enable_secret": "en-pass"}},
    )
    listed = (await client.get("/api/v1/credential-profiles")).json()
    entry = next(p for p in listed["items"] if p["id"] == profile["id"])
    assert entry["has_enable_secret"] is True

    # Clear it.
    resp = await client.patch(
        f"/api/v1/credential-profiles/{profile['id']}",
        json={"secret": {"username": "netauto", "enable_secret": ""}},
    )
    assert resp.json()["has_enable_secret"] is False


async def test_duplicate_rename_rejected(client):
    a = await _profile(client, f"dup-a-{uuid.uuid4().hex[:6]}")
    b = await _profile(client, f"dup-b-{uuid.uuid4().hex[:6]}")
    resp = await client.patch(f"/api/v1/credential-profiles/{b['id']}", json={"name": a["name"]})
    assert resp.status_code == 409


async def test_disable_blocked_when_in_use(client):
    profile = await _profile(client, f"inuse-{uuid.uuid4().hex[:6]}")
    device = await client.post(
        "/api/v1/devices",
        json={
            "hostname": f"SW-CR-{uuid.uuid4().hex[:4]}",
            "management_ip": f"10.92.{next(_ips)}.1",
            "vendor": "fake",
            "platform": "fake",
            "device_type": "switch",
            "credential_profile_id": profile["id"],
        },
    )
    assert device.status_code == 201, device.text
    resp = await client.post(f"/api/v1/credential-profiles/{profile['id']}/disable")
    assert resp.status_code == 409
    assert "in use" in resp.json()["error"]["message"]

    # Disable the device, then the profile can be disabled.
    await client.post(f"/api/v1/devices/{device.json()['id']}/disable")
    resp = await client.post(f"/api/v1/credential-profiles/{profile['id']}/disable")
    assert resp.status_code == 200
    assert resp.json()["enabled"] is False

    # Devices with a disabled profile fail connectivity with a clear error.
    test = await client.post(f"/api/v1/devices/{device.json()['id']}/test")
    # Device is disabled → targeting is refused.
    assert test.status_code == 422
