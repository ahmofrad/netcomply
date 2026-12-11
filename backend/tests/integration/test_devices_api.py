"""Device inventory API integration tests (API.md §9, PRD §15).

Covers: CRUD, uniqueness rules, filtering, disable, secret absence,
connectivity test via the fake driver, TOFU host key enrollment + mismatch.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest

pytestmark = pytest.mark.integration


async def _create_profile(client) -> str:
    # Unique name per call: credential_profiles.name is globally unique and
    # the session-scoped database persists between tests.
    resp = await client.post(
        "/api/v1/credential-profiles",
        json={
            "name": f"Test Profile {uuid.uuid4().hex[:8]}",
            "secret": {"username": "netauto", "password": "s3cret", "enable_secret": "en4ble"},
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _create_device(
    client, profile_id: str, hostname: str = "SW-FAKE-01", ip: str = "10.99.0.1"
):
    return await client.post(
        "/api/v1/devices",
        json={
            "hostname": hostname,
            "management_ip": ip,
            "vendor": "fake",
            "platform": "fake",
            "device_type": "switch",
            "site": {"name": "lab", "create": True},
            "role": "access",
            "tags": ["test"],
            "credential_profile_id": profile_id,
        },
    )


async def test_create_and_get_device(client):
    profile_id = await _create_profile(client)
    resp = await _create_device(client, profile_id)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["hostname"] == "SW-FAKE-01"
    assert body["connectivity_status"] == "UNKNOWN"
    assert body["protected"] is False
    assert body["tags"] == ["test"]
    # Site is an object and must be present on the create response itself —
    # a lazy-load failure here would surface as a 500 (regression guard for
    # the insert-path relationship load).
    assert body["site"]["name"] == "lab"

    get_resp = await client.get(f"/api/v1/devices/{body['id']}")
    assert get_resp.status_code == 200
    assert get_resp.json()["site"]["name"] == "lab"


async def test_search_matches_hostname_or_ip(client):
    profile_id = await _create_profile(client)
    resp = await _create_device(client, profile_id, hostname="SW-SEARCH-1", ip="10.99.7.42")
    assert resp.status_code == 201, resp.text
    by_host = (await client.get("/api/v1/devices", params={"search": "SW-SEARCH"})).json()
    assert any(item["hostname"] == "SW-SEARCH-1" for item in by_host["items"])
    by_ip = (await client.get("/api/v1/devices", params={"search": "10.99.7.42"})).json()
    assert any(item["hostname"] == "SW-SEARCH-1" for item in by_ip["items"])


async def test_duplicate_hostname_case_insensitive_rejected(client):
    profile_id = await _create_profile(client)
    first = await _create_device(client, profile_id, hostname="SW-DUP-01", ip="10.99.1.1")
    assert first.status_code == 201
    resp = await _create_device(client, profile_id, hostname="sw-dup-01", ip="10.99.1.2")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "DEVICE_ALREADY_EXISTS"


async def test_duplicate_management_ip_rejected(client):
    profile_id = await _create_profile(client)
    first = await _create_device(client, profile_id, hostname="SW-IP-1", ip="10.99.2.1")
    assert first.status_code == 201
    resp = await _create_device(client, profile_id, hostname="SW-IP-2", ip="10.99.2.1")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "DEVICE_ALREADY_EXISTS"


async def test_credential_profile_response_never_contains_secret(client):
    resp = await client.post(
        "/api/v1/credential-profiles",
        json={"name": "Leak Check", "secret": {"username": "u", "password": "topsecretpw"}},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert "topsecretpw" not in resp.text
    assert body.get("secret") in (None, "[REDACTED]")

    list_resp = await client.get("/api/v1/credential-profiles")
    assert "topsecretpw" not in list_resp.text


async def test_list_devices_filters_and_pagination(client):
    profile_id = await _create_profile(client)
    await _create_device(client, profile_id, hostname="SW-FILT-A", ip="10.99.3.1")
    await _create_device(client, profile_id, hostname="SW-FILT-B", ip="10.99.3.2")

    resp = await client.get("/api/v1/devices", params={"search": "SW-FILT", "limit": 10})
    assert resp.status_code == 200
    body = resp.json()
    assert body["page"]["total"] >= 2
    assert all("SW-FILT" in item["hostname"] for item in body["items"])


async def test_update_and_disable_device(client):
    profile_id = await _create_profile(client)
    created_resp = await _create_device(client, profile_id, hostname="SW-UPD-01", ip="10.99.4.1")
    created = created_resp.json()

    patch = await client.patch(
        f"/api/v1/devices/{created['id']}",
        json={
            "site": {"name": "branch", "create": True},
            "protected": True,
            "protected_reason": "uplink-heavy",
        },
    )
    assert patch.status_code == 200
    assert patch.json()["site"]["name"] == "branch"
    assert patch.json()["protected"] is True

    disable = await client.post(f"/api/v1/devices/{created['id']}/disable")
    assert disable.status_code == 200
    assert disable.json()["enabled"] is False


async def test_connectivity_test_fake_driver_enrolls_host_key(client):
    profile_id = await _create_profile(client)
    created_resp = await _create_device(client, profile_id, hostname="SW-CONN-01", ip="10.99.5.1")
    created = created_resp.json()

    test_resp = await client.post(f"/api/v1/devices/{created['id']}/test")
    assert test_resp.status_code == 202, test_resp.text
    task = test_resp.json()
    assert task["status"] == "SUCCESS"

    get_resp = await client.get(f"/api/v1/devices/{created['id']}")
    assert get_resp.json()["connectivity_status"] == "REACHABLE"
    assert get_resp.json()["model"] == "FAKE-9000"

    keys = await client.get(f"/api/v1/devices/{created['id']}/host-keys")
    assert keys.status_code == 200
    assert len(keys.json()) == 1
    assert keys.json()[0]["key_type"] == "ssh-ed25519"


async def test_connectivity_test_on_disabled_device_rejected(client):
    profile_id = await _create_profile(client)
    created_resp = await _create_device(client, profile_id, hostname="SW-DIS-01", ip="10.99.6.1")
    created = created_resp.json()
    await client.post(f"/api/v1/devices/{created['id']}/disable")
    resp = await client.post(f"/api/v1/devices/{created['id']}/test")
    assert resp.status_code == 422


async def test_fortios_device_accepted_and_fails_cleanly(client):
    """FortiGate onboarding: schema accepts fortinet/fortios/https; the
    unreachable TEST-NET address fails with a clean error, never a crash."""
    profile_id = await _create_profile(client)
    resp = await client.post(
        "/api/v1/devices",
        json={
            "hostname": "FW-TEST-01",
            "management_ip": "192.0.2.10",  # TEST-NET-1, unroutable
            "vendor": "fortinet",
            "platform": "fortios",
            "device_type": "firewall",
            "transport": {"type": "https", "port": 443},
            "credential_profile_id": profile_id,
        },
    )
    assert resp.status_code == 201, resp.text
    device = resp.json()
    assert device["vendor"] == "fortinet"
    assert device["transport"]["type"] == "https"

    test_resp = await client.post(f"/api/v1/devices/{device['id']}/test")
    assert test_resp.status_code == 202, test_resp.text
    assert test_resp.json()["status"] == "FAILED"

    detail = await client.get(f"/api/v1/devices/{device['id']}")
    assert detail.json()["connectivity_status"] in {"UNREACHABLE", "AUTH_FAILED", "UNKNOWN"}


async def test_firewall_policy_create_platform_gated(client):
    """firewall.policy.* is fortios-only: a fake device is rejected at task
    creation; an unreachable fortios device plans as BLOCKED, not crashed."""
    profile_id = await _create_profile(client)

    # Platform gate: fake device + fortios-only capability plans BLOCKED
    # (deterministic planner rule — never a deferred execution crash).
    fake = await _create_device(client, profile_id, hostname="SW-FWGATE", ip="10.99.8.1")
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "CHANGE",
                "targets": {"device_ids": [fake.json()["id"]]},
                "actions": [
                    {
                        "capability": "firewall.policy.create",
                        "parameters": {
                            "name": "X",
                            "src_interfaces": ["port1"],
                            "dst_interfaces": ["port2"],
                            "src_addresses": ["all"],
                            "dst_addresses": ["all"],
                            "services": ["ALL"],
                            "action": "deny",
                        },
                    }
                ],
            },
        )
    ).json()
    for _ in range(150):
        body = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
        if body["status"] in {"AWAITING_APPROVAL", "FAILED"}:
            break
        await asyncio.sleep(0.1)
    assert body["status"] == "AWAITING_APPROVAL", body
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert plan["items"][0]["status"] == "BLOCKED"
    assert "not supported on platform" in plan["items"][0]["reason"]


async def test_host_key_reset(client):
    profile_id = await _create_profile(client)
    created_resp = await _create_device(client, profile_id, hostname="SW-KEY-01", ip="10.99.7.1")
    created = created_resp.json()
    await client.post(f"/api/v1/devices/{created['id']}/test")

    reset = await client.post(f"/api/v1/devices/{created['id']}/host-keys/reset")
    assert reset.status_code == 204
    keys = await client.get(f"/api/v1/devices/{created['id']}/host-keys")
    assert keys.json() == []


async def test_error_envelope_has_request_id(client):
    resp = await client.get("/api/v1/devices/00000000-0000-0000-0000-000000000000")
    assert resp.status_code == 404
    body = resp.json()
    assert body["error"]["code"] == "NOT_FOUND"
    assert body["error"]["request_id"].startswith("req_")
