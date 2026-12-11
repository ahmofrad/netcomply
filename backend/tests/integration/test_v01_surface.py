"""Remaining v0.1 surface: explicit task API (API.md §12.1), config
capabilities (CAP-003), chat context follow-ups (CHAT-004/AI-008),
device-filtered task list."""

from __future__ import annotations

import asyncio
import uuid

import pytest

pytestmark = pytest.mark.integration


async def _device(client, hostname: str, ip: str) -> str:
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"X {uuid.uuid4().hex[:8]}", "secret": {"username": "u", "password": "p"}},
    )
    resp = await client.post(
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
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _wait_task(client, task_id: str, states: set[str], timeout_seconds: float = 15.0) -> dict:
    for _ in range(int(timeout_seconds * 10)):
        body = (await client.get(f"/api/v1/tasks/{task_id}")).json()
        if body["status"] in states:
            return body
        await asyncio.sleep(0.1)
    raise AssertionError(f"Task {task_id} stuck at {body['status']}")


async def test_explicit_observe_task_creation(client):
    device_id = await _device(client, "SW-EXP-01", "10.50.0.1")
    resp = await client.post(
        "/api/v1/tasks",
        json={
            "type": "OBSERVE",
            "targets": {"device_ids": [device_id]},
            "actions": [{"capability": "interface.list", "parameters": {"oper_status": "down"}}],
        },
    )
    assert resp.status_code == 201, resp.text
    task = resp.json()
    final = await _wait_task(client, task["id"], {"SUCCESS", "FAILED"})
    assert final["status"] == "SUCCESS"
    results = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()
    assert any(i["result_type"] == "interfaces" for i in results["items"])


async def test_explicit_task_unknown_capability_rejected(client):
    """Explicit API rejects unknown capabilities synchronously (programmatic
    clients get fail-fast 422; chat keeps the task-as-error-record pattern)."""
    device_id = await _device(client, "SW-EXP-02", "10.50.0.2")
    resp = await client.post(
        "/api/v1/tasks",
        json={
            "type": "OBSERVE",
            "targets": {"device_ids": [device_id]},
            "actions": [{"capability": "network.destroy", "parameters": {}}],
        },
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "UNKNOWN_CAPABILITY"


async def test_explicit_change_task_plans(client):
    device_id = await _device(client, "SW-EXP-03", "10.50.0.3")
    resp = await client.post(
        "/api/v1/tasks",
        json={
            "type": "CHANGE",
            "targets": {"device_ids": [device_id]},
            "actions": [
                {"capability": "interface.shutdown", "parameters": {"interface": "Gi1/0/15"}}
            ],
        },
    )
    task = resp.json()
    final = await _wait_task(client, task["id"], {"AWAITING_APPROVAL", "FAILED"})
    assert final["status"] == "AWAITING_APPROVAL"


async def test_get_config_redacted(client):
    await _device(client, "SW-EXP-04", "10.50.0.4")
    resp = await client.post(
        "/api/v1/chat/sessions",
    )
    session = resp.json()
    msg = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json={"content": "Show running config for SW-EXP-04"},
    )
    task = msg.json()["task"]
    final = await _wait_task(client, task["id"], {"SUCCESS", "FAILED"})
    assert final["status"] == "SUCCESS"
    results = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()
    config_item = next(i for i in results["items"] if i["result_type"] == "config")
    config_text = config_item["data"]["config"]
    assert "FAKEcommunity" not in config_text  # SNMP community redacted
    assert "$9$fakehashvalue" not in config_text  # user secret redacted
    assert "[REDACTED]" in config_text


async def test_config_backup_stores_snapshot_not_config(client):
    await _device(client, "SW-EXP-05", "10.50.0.5")
    session = (await client.post("/api/v1/chat/sessions")).json()
    msg = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json={"content": "Backup config for SW-EXP-05"},
    )
    task = msg.json()["task"]
    final = await _wait_task(client, task["id"], {"SUCCESS", "FAILED"})
    assert final["status"] == "SUCCESS"
    results = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()
    backup_item = next(i for i in results["items"] if i["result_type"] == "backup")
    assert backup_item["data"]["snapshot_id"]
    assert backup_item["data"]["config_hash"]
    assert "config" not in backup_item["data"]  # config text not in the result payload


async def test_chat_context_followup_reference(client):
    """CHAT-004: 'shutdown those two ports' inherits interfaces from context."""
    await _device(client, "SW-CTX-01", "10.50.1.1")
    session = (await client.post("/api/v1/chat/sessions")).json()
    first = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json={"content": "Show me interfaces Gi1/0/15 and Gi1/0/23 on SW-CTX-01"},
    )
    await _wait_task(client, first.json()["task"]["id"], {"SUCCESS", "FAILED"})

    followup = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json={"content": "Shutdown those two ports"},
    )
    task = followup.json()["task"]
    final = await _wait_task(client, task["id"], {"AWAITING_APPROVAL", "FAILED"})
    assert final["status"] == "AWAITING_APPROVAL"
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert {i["resource_id"] for i in plan["items"]} == {"Gi1/0/15", "Gi1/0/23"}


async def test_chat_sessions_list(client):
    created = await client.post("/api/v1/chat/sessions")
    assert created.status_code == 201
    resp = await client.get("/api/v1/chat/sessions")
    assert resp.status_code == 200
    assert any(s["id"] == created.json()["id"] for s in resp.json()["items"])


async def test_refresh_facts_endpoint(client):
    device_id = await _device(client, "SW-EXP-07", "10.50.3.1")
    resp = await client.post(f"/api/v1/devices/{device_id}/refresh-facts")
    assert resp.status_code == 202
    body = resp.json()
    assert body["status"] == "SUCCESS"
    device = (await client.get(f"/api/v1/devices/{device_id}")).json()
    assert device["connectivity_status"] == "REACHABLE"
    assert device["model"] == "FAKE-9000"


async def test_task_list_device_filter(client):
    device_id = await _device(client, "SW-EXP-06", "10.50.2.1")
    await client.post(f"/api/v1/devices/{device_id}/test")
    resp = await client.get("/api/v1/tasks", params={"device_id": device_id})
    assert resp.status_code == 200
    assert resp.json()["page"]["total"] >= 1
    resp_none = await client.get("/api/v1/tasks", params={"device_id": str(uuid.uuid4())})
    assert resp_none.json()["page"]["total"] == 0
