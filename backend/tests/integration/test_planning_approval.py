"""Planning + approval integration tests (PRD §16-§17, ADR-0004).

Covers the full M3 path: chat → intent → plan with pre-checks → approve /
reject / version-mismatch / expiry — against the fake driver.
"""
from __future__ import annotations

import asyncio
import uuid

import pytest

pytestmark = pytest.mark.integration


async def _device(client, hostname: str, ip: str, **over):
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"Plan {uuid.uuid4().hex[:8]}", "secret": {"username": "u", "password": "p"}},
    )
    body = {
        "hostname": hostname,
        "management_ip": ip,
        "vendor": "fake",
        "platform": "fake",
        "device_type": "switch",
        "site": "HQ",
        "role": "access",
        "credential_profile_id": profile.json()["id"],
    }
    body.update(over)
    resp = await client.post("/api/v1/devices", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _change_task(client, content: str) -> dict:
    session = (await client.post("/api/v1/chat/sessions")).json()
    resp = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages", json={"content": content}
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["task"]


async def _wait(client, task_id: str, states: set[str], timeout_seconds: float = 10.0) -> dict:
    for _ in range(int(timeout_seconds * 10)):
        body = (await client.get(f"/api/v1/tasks/{task_id}")).json()
        if body["status"] in states:
            return body
        await asyncio.sleep(0.1)
    raise AssertionError(f"Task {task_id} stuck at {body['status']}")


async def test_shutdown_request_produces_approvable_plan(client):
    await _device(client, "SW-PLAN-01", "10.55.0.1")
    task = await _change_task(client, "Shutdown Gi1/0/15 on SW-PLAN-01")

    final = await _wait(client, task["id"], {"AWAITING_APPROVAL", "FAILED", "UNSUPPORTED"})
    assert final["status"] == "AWAITING_APPROVAL"
    assert final["task_type"] == "CHANGE"

    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert plan["version"] == 1
    assert plan["risk"] in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}
    assert plan["summary"]["changes"] == 1

    item = plan["items"][0]
    assert item["capability"] == "interface.shutdown"
    assert item["resource_id"] == "Gi1/0/15"
    assert item["before"]["admin_status"] == "up"
    assert item["proposed"] == {"admin_status": "down"}
    assert item["status"] == "PLANNED"
    assert item["rollback"] == {"capability": "interface.no_shutdown", "interface": "Gi1/0/15"}
    assert any(p["name"] == "not_uplink" and p["status"] == "PASS" for p in item["prechecks"])


async def test_trunk_interface_blocked_in_plan(client):
    await _device(client, "SW-PLAN-02", "10.55.0.2")
    task = await _change_task(client, "Shutdown Gi1/0/48 on SW-PLAN-02")
    final = await _wait(client, task["id"], {"AWAITING_APPROVAL", "FAILED"})
    assert final["status"] == "AWAITING_APPROVAL"

    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    item = plan["items"][0]
    assert item["status"] == "BLOCKED"
    assert "trunk" in item["reason"].lower() or "port-channel" in item["reason"].lower()
    assert item["rollback"] is None
    assert plan["summary"]["blocked"] == 1


async def test_protected_device_blocked(client):
    await _device(client, "SW-PLAN-03", "10.55.0.3", protected=True, protected_reason="core switch")
    task = await _change_task(client, "Shutdown Gi1/0/15 on SW-PLAN-03")
    await _wait(client, task["id"], {"AWAITING_APPROVAL", "FAILED"})
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert plan["items"][0]["status"] == "BLOCKED"
    assert "protected" in plan["items"][0]["reason"].lower()
    assert plan["risk"] in {"HIGH", "CRITICAL"}


async def test_already_down_interface_is_no_change(client):
    await _device(client, "SW-PLAN-04", "10.55.0.4")
    task = await _change_task(client, "Shutdown Gi1/0/3 on SW-PLAN-04")
    final = await _wait(client, task["id"], {"SUCCESS", "AWAITING_APPROVAL", "FAILED"})
    # All items NO_CHANGE → task completes SUCCESS without approval (PLAN-008)
    assert final["status"] == "SUCCESS"
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert plan["items"][0]["status"] == "NO_CHANGE"


async def test_approve_binds_exact_plan_version(client):
    await _device(client, "SW-PLAN-05", "10.55.0.5")
    task = await _change_task(client, "Shutdown Gi1/0/15 on SW-PLAN-05")
    await _wait(client, task["id"], {"AWAITING_APPROVAL"})

    wrong = await client.post(
        f"/api/v1/tasks/{task['id']}/approve", json={"plan_version": 99}
    )
    assert wrong.status_code == 409
    assert wrong.json()["error"]["code"] == "PLAN_VERSION_MISMATCH"

    ok = await client.post(
        f"/api/v1/tasks/{task['id']}/approve",
        json={"plan_version": 1, "comment": "Approved for change window"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["decision"] == "APPROVED"

    final = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
    assert final["status"] == "APPROVED"

    # Approving twice is a state conflict.
    again = await client.post(
        f"/api/v1/tasks/{task['id']}/approve", json={"plan_version": 1}
    )
    assert again.status_code == 409


async def test_reject_path(client):
    await _device(client, "SW-PLAN-06", "10.55.0.6")
    task = await _change_task(client, "Shutdown Gi1/0/15 on SW-PLAN-06")
    await _wait(client, task["id"], {"AWAITING_APPROVAL"})

    resp = await client.post(
        f"/api/v1/tasks/{task['id']}/reject",
        json={"plan_version": 1, "comment": "Not during business hours"},
    )
    assert resp.status_code == 200
    assert resp.json()["decision"] == "REJECTED"
    final = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
    assert final["status"] == "REJECTED"


async def test_expired_plan_cannot_be_approved(client, monkeypatch):
    from app.core.config import get_settings

    await _device(client, "SW-PLAN-07", "10.55.0.7")
    # Force an already-expired TTL for this plan.
    monkeypatch.setenv("NETCOMPLY_WRITE_PLAN_TTL_MINUTES", "0")
    get_settings.cache_clear()
    try:
        task = await _change_task(client, "Shutdown Gi1/0/15 on SW-PLAN-07")
        await _wait(client, task["id"], {"AWAITING_APPROVAL"})
        resp = await client.post(
            f"/api/v1/tasks/{task['id']}/approve", json={"plan_version": 1}
        )
        assert resp.status_code == 409
        assert resp.json()["error"]["code"] == "PLAN_EXPIRED"
        final = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
        assert final["status"] == "EXPIRED"
    finally:
        monkeypatch.delenv("NETCOMPLY_WRITE_PLAN_TTL_MINUTES", raising=False)
        get_settings.cache_clear()
