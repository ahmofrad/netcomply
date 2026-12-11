"""End-to-end read-task flow via chat (PRD §11.2, TESTING.md §29).

Uses the fake driver and mock AI provider: chat message → intent → targets →
capability → normalized results → audit trail. No network devices involved.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest

pytestmark = pytest.mark.integration


async def _setup_device(client, hostname: str, ip: str):
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"Chat {uuid.uuid4().hex[:8]}", "secret": {"username": "u", "password": "p"}},
    )
    assert profile.status_code == 201, profile.text
    device = await client.post(
        "/api/v1/devices",
        json={
            "hostname": hostname,
            "management_ip": ip,
            "vendor": "fake",
            "platform": "fake",
            "device_type": "switch",
            "site": {"name": "HQ", "create": True},
            "role": "access",
            "credential_profile_id": profile.json()["id"],
        },
    )
    assert device.status_code == 201, device.text
    return device.json()["id"]


async def _wait_for_task(
    client, task_id: str, timeout_seconds: float = 10.0, extra_states: set[str] | None = None
) -> dict:
    terminal = {"SUCCESS", "PARTIAL", "FAILED", "CANCELLED", "UNSUPPORTED"} | (
        extra_states or set()
    )
    for _ in range(int(timeout_seconds * 10)):
        resp = await client.get(f"/api/v1/tasks/{task_id}")
        body = resp.json()
        if body["status"] in terminal:
            return body
        await asyncio.sleep(0.1)
    raise AssertionError(f"Task {task_id} did not reach a terminal state in {timeout_seconds}s")


async def test_chat_read_task_end_to_end(client):
    await _setup_device(client, "SW-E2E-01", "10.88.0.1")

    session = (await client.post("/api/v1/chat/sessions")).json()
    resp = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json={"content": "Show me down interfaces on SW-E2E-01"},
    )
    assert resp.status_code == 201, resp.text
    task = resp.json()["task"]
    assert task["status"] in {"READY", "EXECUTING", "SUCCESS"}

    final = await _wait_for_task(client, task["id"])
    assert final["status"] == "SUCCESS"

    results = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()
    iface_items = [i for i in results["items"] if i["result_type"] == "interfaces"]
    assert iface_items, "expected interface.list results"
    interfaces = iface_items[0]["data"]["interfaces"]
    # Mock asks for oper_status=down; fake switch has 4 operationally-down ports
    assert len(interfaces) == 4
    assert all(i["oper_status"] == "down" for i in interfaces)
    assert {i["short_name"] for i in interfaces} == {
        "Gi1/0/3",
        "Gi1/0/15",
        "Gi1/0/23",
        "Gi1/0/31",
    }

    # Assistant reply references the task
    messages = (await client.get(f"/api/v1/chat/sessions/{session['id']}/messages")).json()
    assert any(m["task_id"] == task["id"] and m["role"] == "assistant" for m in messages)


async def test_chat_write_task_produces_plan_not_execution(client):
    """ADR-0004: write requests become change plans awaiting approval.
    No device mutation happens from chat alone."""
    await _setup_device(client, "SW-E2E-02", "10.88.0.2")
    session = (await client.post("/api/v1/chat/sessions")).json()
    resp = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json={"content": "Shutdown Gi1/0/15 on SW-E2E-02"},
    )
    assert resp.status_code == 201
    task = resp.json()["task"]

    final = await _wait_for_task(client, task["id"], extra_states={"AWAITING_APPROVAL"})
    assert final["status"] == "AWAITING_APPROVAL"
    assert final["task_type"] == "CHANGE"

    plan_resp = await client.get(f"/api/v1/tasks/{task['id']}/plan")
    assert plan_resp.status_code == 200
    assert plan_resp.json()["items"][0]["status"] == "PLANNED"


async def test_chat_uninterpretable_request_fails_visibly(client):
    await _setup_device(client, "SW-E2E-03", "10.88.0.3")
    session = (await client.post("/api/v1/chat/sessions")).json()
    resp = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json={"content": "Tell me a joke"},
    )
    assert resp.status_code == 201
    task = resp.json()["task"]
    final = await _wait_for_task(client, task["id"])
    assert final["status"] == "FAILED"
    assert final["error_code"] == "UNSUPPORTED_CAPABILITY"


async def test_capabilities_endpoint(client):
    resp = await client.get("/api/v1/capabilities")
    assert resp.status_code == 200
    names = {c["name"] for c in resp.json()["items"]}
    assert "interface.list" in names
    assert "interface.shutdown" in names
    shutdown = next(c for c in resp.json()["items"] if c["name"] == "interface.shutdown")
    assert shutdown["access"] == "write"
    assert shutdown["approval_required"] is True


async def test_partial_failure_across_devices(client):
    # One reachable fake device + one disabled device
    await _setup_device(client, "SW-E2E-OK", "10.88.1.1")

    bad_profile = await client.post(
        "/api/v1/credential-profiles",
        json={
            "name": f"Disabled {uuid.uuid4().hex[:8]}",
            "secret": {"username": "u", "password": "p"},
        },
    )
    bad = await client.post(
        "/api/v1/devices",
        json={
            "hostname": "SW-E2E-DISABLED",
            "management_ip": "10.88.1.2",
            "vendor": "fake",
            "platform": "fake",
            "device_type": "switch",
            "site": {"name": "HQ", "create": True},
            "role": "access",
            "credential_profile_id": bad_profile.json()["id"],
        },
    )
    assert bad.status_code == 201
    await client.post(f"/api/v1/devices/{bad.json()['id']}/disable")

    session = (await client.post("/api/v1/chat/sessions")).json()
    resp = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json={"content": "Show down interfaces on SW-E2E-OK and SW-E2E-DISABLED"},
    )
    assert resp.status_code == 201
    task = resp.json()["task"]
    final = await _wait_for_task(client, task["id"])
    # Disabled device fails resolution → task fails with DEVICE_DISABLED
    assert final["status"] == "FAILED"
    assert final["error_code"] == "DEVICE_DISABLED"


async def test_unknown_hostname_fails_visibly(client):
    session = (await client.post("/api/v1/chat/sessions")).json()
    resp = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json={"content": "Show down interfaces on NO-SUCH-SWITCH"},
    )
    task = resp.json()["task"]
    final = await _wait_for_task(client, task["id"])
    assert final["status"] == "FAILED"
    assert final["error_code"] in {"TARGET_NOT_FOUND", "DEVICE_DISABLED"}
