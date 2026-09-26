"""Wave-2 write capability tests (v0.5): vlan.create/delete, set_vlan,
config.save, device.reload — full plan→approve→execute→verify path."""

from __future__ import annotations

import asyncio
import uuid

import pytest

pytestmark = pytest.mark.integration


async def _device(client, hostname: str, ip: str, **over) -> str:
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"W2 {uuid.uuid4().hex[:8]}", "secret": {"username": "u", "password": "p"}},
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


async def _wait_task(client, task_id: str, states: set[str], timeout_seconds: float = 20.0) -> dict:
    for _ in range(int(timeout_seconds * 10)):
        body = (await client.get(f"/api/v1/tasks/{task_id}")).json()
        if body["status"] in states:
            return body
        await asyncio.sleep(0.1)
    raise AssertionError(f"Task {task_id} stuck at {body['status']}")


async def _run_write(
    client, device_id: str, capability: str, parameters: dict
) -> tuple[dict, dict]:
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "CHANGE",
                "targets": {"device_ids": [device_id]},
                "actions": [{"capability": capability, "parameters": parameters}],
            },
        )
    ).json()
    planned = await _wait_task(client, task["id"], {"AWAITING_APPROVAL", "SUCCESS", "FAILED"})
    if planned["status"] != "AWAITING_APPROVAL":
        return planned, {}
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    await client.post(f"/api/v1/tasks/{task['id']}/approve", json={"plan_version": plan["version"]})
    await client.post(f"/api/v1/tasks/{task['id']}/execute")
    final = await _wait_task(client, task["id"], {"SUCCESS", "PARTIAL", "FAILED"})
    return final, (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()


async def test_vlan_create_verify(client):
    device_id = await _device(
        client, f"SW-W2-{uuid.uuid4().hex[:4]}", f"10.97.{uuid.uuid4().int % 200 + 1}.1"
    )
    final, plan = await _run_write(
        client, device_id, "vlan.create", {"vlan_id": 300, "name": "TESTNET"}
    )
    assert final["status"] == "SUCCESS", final.get("error_message")
    assert plan["items"][0]["status"] == "VERIFIED"


async def test_vlan_create_idempotent(client):
    device_id = await _device(
        client, f"SW-W2-{uuid.uuid4().hex[:4]}", f"10.97.{uuid.uuid4().int % 200 + 1}.2"
    )
    final, _ = await _run_write(client, device_id, "vlan.create", {"vlan_id": 100, "name": "DATA"})
    assert final["status"] == "SUCCESS"  # NO_CHANGE path


async def test_vlan_delete_verify(client):
    device_id = await _device(
        client, f"SW-W2-{uuid.uuid4().hex[:4]}", f"10.97.{uuid.uuid4().int % 200 + 1}.3"
    )
    # 120 has no member ports in the fake driver; 100 does (after set_vlan below it's same)
    final, plan = await _run_write(client, device_id, "vlan.delete", {"vlan_id": 120})
    assert final["status"] == "SUCCESS"
    assert plan["items"][0]["status"] == "VERIFIED"


async def test_vlan_delete_nonexistent_is_no_change(client):
    device_id = await _device(
        client, f"SW-W2-{uuid.uuid4().hex[:4]}", f"10.97.{uuid.uuid4().int % 200 + 1}.4"
    )
    final, _ = await _run_write(client, device_id, "vlan.delete", {"vlan_id": 999})
    assert final["status"] == "SUCCESS"


async def test_set_vlan_verify(client):
    device_id = await _device(
        client, f"SW-W2-{uuid.uuid4().hex[:4]}", f"10.97.{uuid.uuid4().int % 200 + 1}.5"
    )
    final, plan = await _run_write(
        client, device_id, "interface.set_vlan", {"interface": "Gi1/0/15", "vlan_id": 120}
    )
    assert final["status"] == "SUCCESS"
    assert plan["items"][0]["status"] == "VERIFIED"


async def test_set_vlan_blocked_on_trunk(client):
    device_id = await _device(
        client, f"SW-W2-{uuid.uuid4().hex[:4]}", f"10.97.{uuid.uuid4().int % 200 + 1}.6"
    )
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "CHANGE",
                "targets": {"device_ids": [device_id]},
                "actions": [
                    {
                        "capability": "interface.set_vlan",
                        "parameters": {"interface": "Gi1/0/48", "vlan_id": 120},
                    }
                ],
            },
        )
    ).json()
    planned = await _wait_task(client, task["id"], {"AWAITING_APPROVAL", "FAILED"})
    assert planned["status"] == "AWAITING_APPROVAL"
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert plan["items"][0]["status"] == "BLOCKED"


async def test_config_save_no_change_when_clean(client):
    device_id = await _device(
        client, f"SW-W2-{uuid.uuid4().hex[:4]}", f"10.97.{uuid.uuid4().int % 200 + 1}.7"
    )
    final, _ = await _run_write(client, device_id, "config.save", {})
    assert final["status"] == "SUCCESS"  # fake driver: no unsaved changes → NO_CHANGE


async def test_reload_scheduled(client):
    device_id = await _device(
        client, f"SW-W2-{uuid.uuid4().hex[:4]}", f"10.97.{uuid.uuid4().int % 200 + 1}.8"
    )
    final, plan = await _run_write(client, device_id, "device.reload", {"in_minutes": 10})
    assert final["status"] == "SUCCESS"
    assert plan["items"][0]["status"] == "VERIFIED"
    assert plan["items"][0]["risk"] == "CRITICAL"


async def test_reload_blocked_on_protected_device(client):
    device_id = await _device(
        client,
        f"SW-W2-{uuid.uuid4().hex[:4]}",
        f"10.97.{uuid.uuid4().int % 200 + 1}.9",
        protected=True,
        protected_reason="core",
    )
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "CHANGE",
                "targets": {"device_ids": [device_id]},
                "actions": [{"capability": "device.reload", "parameters": {"in_minutes": 5}}],
            },
        )
    ).json()
    planned = await _wait_task(client, task["id"], {"AWAITING_APPROVAL", "FAILED"})
    assert planned["status"] == "AWAITING_APPROVAL"
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert plan["items"][0]["status"] == "BLOCKED"
    assert plan["items"][0]["risk"] == "CRITICAL"
