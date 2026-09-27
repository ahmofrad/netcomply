"""Rate limiting and idempotency-key tests (SECURITY.md §19, API.md §22)."""

from __future__ import annotations

import itertools
import uuid

import pytest

from app.core.errors import NetcomplyError
from app.core.ratelimit import check_rate_limit, reset_rate_limits

pytestmark = pytest.mark.integration

# Deterministic per-file IP allocation (session DB persists across tests).
_ips = itertools.count(1)


def test_rate_limiter_allows_then_blocks():
    reset_rate_limits()
    for _ in range(5):
        check_rate_limit("test-scope:10.0.0.1", per_minute=5)
    with pytest.raises(NetcomplyError) as exc:
        check_rate_limit("test-scope:10.0.0.1", per_minute=5)
    assert exc.value.code.value == "RATE_LIMITED"
    reset_rate_limits()


def test_rate_limiter_scopes_are_independent():
    reset_rate_limits()
    check_rate_limit("a:10.0.0.1", per_minute=1)
    check_rate_limit("b:10.0.0.1", per_minute=1)  # different scope: allowed
    with pytest.raises(NetcomplyError):
        check_rate_limit("a:10.0.0.1", per_minute=1)
    reset_rate_limits()


async def test_idempotency_key_replays_device_creation(client):
    body = {
        "hostname": f"SW-IDEM-{uuid.uuid4().hex[:6]}",
        "management_ip": f"10.66.{next(_ips)}.1",
        "vendor": "fake",
        "platform": "fake",
    }
    key = uuid.uuid4().hex
    first = await client.post("/api/v1/devices", json=body, headers={"Idempotency-Key": key})
    assert first.status_code == 201, first.text
    replay = await client.post("/api/v1/devices", json=body, headers={"Idempotency-Key": key})
    assert replay.status_code == 201
    assert replay.json()["id"] == first.json()["id"]

    # Same key, different body → conflict
    other = dict(body, hostname=f"SW-OTHER-{uuid.uuid4().hex[:6]}")
    conflict = await client.post("/api/v1/devices", json=other, headers={"Idempotency-Key": key})
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


async def test_login_rate_limited(unauthed_client):
    from app.core.ratelimit import reset_rate_limits

    reset_rate_limits()
    for _ in range(10):
        await unauthed_client.post(
            "/api/v1/auth/login", json={"username": "admin", "password": "wrong-password"}
        )
    resp = await unauthed_client.post(
        "/api/v1/auth/login", json={"username": "admin", "password": "wrong-password"}
    )
    assert resp.status_code == 429
    assert resp.json()["error"]["code"] == "RATE_LIMITED"
    reset_rate_limits()
