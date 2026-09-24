"""Runbook tests (v0.3): CRUD, variable substitution, launch pipeline,
save-from-task, audit linkage."""
from __future__ import annotations

import asyncio
import uuid

import pytest

pytestmark = pytest.mark.integration


async def _device(client, hostname: str, ip: str) -> str:
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"RB {uuid.uuid4().hex[:8]}", "secret": {"username": "u", "password": "p"}},
    )
    resp = await client.post(
        "/api/v1/devices",
        json={
            "hostname": hostname,
            "management_ip": ip,
            "vendor": "fake",
            "platform": "fake",
            "device_type": "switch",
            "site": "HQ",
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


async def _create_read_runbook(client, name: str, hostname: str) -> dict:
    resp = await client.post(
        "/api/v1/runbooks",
        json={
            "name": name,
            "description": "Down interfaces check",
            "target_selector": {"devices": [hostname]},
            "actions": [
                {"capability": "interface.list", "parameters": {"oper_status": "down"}}
            ],
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def test_runbook_crud(client):
    rb = await _create_read_runbook(client, f"down-ports-{uuid.uuid4().hex[:6]}", "SW-RB-01")
    assert rb["actions"][0]["capability"] == "interface.list"
    assert rb["required_variables"] == []

    listed = (await client.get("/api/v1/runbooks")).json()
    assert any(r["id"] == rb["id"] for r in listed["items"])

    fetched = (await client.get(f"/api/v1/runbooks/{rb['id']}")).json()
    assert fetched["name"] == rb["name"]

    assert (await client.delete(f"/api/v1/runbooks/{rb['id']}")).status_code == 204
    listed_after = (await client.get("/api/v1/runbooks")).json()
    assert not any(r["id"] == rb["id"] for r in listed_after["items"])


async def test_read_runbook_launch_executes(client):
    await _device(client, "SW-RB-01", "10.30.0.1")
    rb = await _create_read_runbook(client, f"launch-read-{uuid.uuid4().hex[:6]}", "SW-RB-01")
    resp = await client.post(f"/api/v1/runbooks/{rb['id']}/launch", json={"variables": {}})
    assert resp.status_code == 201, resp.text
    task_id = resp.json()["task_id"]
    final = await _wait_task(client, task_id, {"SUCCESS", "FAILED"})
    assert final["status"] == "SUCCESS"

    results = (await client.get(f"/api/v1/tasks/{task_id}/results")).json()
    assert any(i["result_type"] == "interfaces" for i in results["items"])


async def test_write_runbook_goes_through_approval(client):
    await _device(client, "SW-RB-02", "10.30.0.2")
    rb = await client.post(
        "/api/v1/runbooks",
        json={
            "name": f"shut-port-{uuid.uuid4().hex[:6]}",
            "description": "Shut a chosen port",
            "target_selector": {"devices": ["SW-RB-02"]},
            "actions": [
                {"capability": "interface.shutdown", "parameters": {"interface": "{{port}}"}}
            ],
        },
    )
    assert rb.status_code == 201, rb.text
    assert rb.json()["required_variables"] == ["port"]

    launch = await client.post(
        f"/api/v1/runbooks/{rb.json()['id']}/launch", json={"variables": {"port": "Gi1/0/15"}}
    )
    assert launch.status_code == 201
    task_id = launch.json()["task_id"]
    final = await _wait_task(client, task_id, {"AWAITING_APPROVAL", "FAILED"})
    assert final["status"] == "AWAITING_APPROVAL"
    plan = (await client.get(f"/api/v1/tasks/{task_id}/plan")).json()
    assert plan["items"][0]["resource_id"] == "Gi1/0/15"


async def test_launch_missing_variable_rejected(client):
    rb = await client.post(
        "/api/v1/runbooks",
        json={
            "name": f"missing-var-{uuid.uuid4().hex[:6]}",
            "description": "",
            "target_selector": {"devices": ["SW-RB-02"]},
            "actions": [
                {"capability": "interface.shutdown", "parameters": {"interface": "{{port}}"}}
            ],
        },
    )
    assert rb.status_code == 201
    resp = await client.post(f"/api/v1/runbooks/{rb.json()['id']}/launch", json={"variables": {}})
    assert resp.status_code == 422
    assert "port" in resp.json()["error"]["message"]


async def test_save_task_as_runbook_and_relaunch(client):
    device_id = await _device(client, "SW-RB-03", "10.30.0.3")
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "OBSERVE",
                "targets": {"device_ids": [device_id]},
                "actions": [
                    {"capability": "interface.list", "parameters": {"oper_status": "down"}}
                ],
            },
        )
    ).json()
    await _wait_task(client, task["id"], {"SUCCESS", "FAILED"})

    save = await client.post(
        f"/api/v1/tasks/{task['id']}/save-as-runbook",
        json={"name": f"saved-{uuid.uuid4().hex[:6]}", "description": "From a real task"},
    )
    assert save.status_code == 201, save.text
    rb = save.json()
    assert rb["actions"][0]["capability"] == "interface.list"

    launch = await client.post(f"/api/v1/runbooks/{rb['id']}/launch", json={"variables": {}})
    assert launch.status_code == 201
    final = await _wait_task(client, launch.json()["task_id"], {"SUCCESS", "FAILED"})
    assert final["status"] == "SUCCESS"


async def test_runbook_launch_audit_links_runbook(client):
    await _device(client, "SW-RB-04", "10.30.0.4")
    rb = await _create_read_runbook(client, f"audit-{uuid.uuid4().hex[:6]}", "SW-RB-04")
    launch = await client.post(f"/api/v1/runbooks/{rb['id']}/launch", json={"variables": {}})
    task_id = launch.json()["task_id"]
    await _wait_task(client, task_id, {"SUCCESS", "FAILED"})
    events = (await client.get("/api/v1/audit-events", params={"task_id": task_id})).json()
    created = next(e for e in events["items"] if e["event_type"] == "task.created")
    assert created["metadata"]["runbook_id"] == rb["id"]
