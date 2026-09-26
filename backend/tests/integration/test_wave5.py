"""Wave-5 capability tests: VTP/EtherChannel reads and the voice-VLAN /
switchport-mode / portfast / storm-control / banner write paths."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app.devices.cisco_ios.services import get_vtp_status, list_etherchannels

pytestmark = pytest.mark.integration


class _Conn:
    def __init__(self, output: str) -> None:
        self._output = output

    async def send_command(self, cmd: str):
        class R:
            failed = False

        r = R()
        r.result = self._output
        return r


@pytest.mark.asyncio
async def test_vtp_status_parser():
    output = (
        "VTP Version capable             : 1 to 3\n"
        "VTP version running             : 1\n"
        "VTP Domain Name                 : LAB\n"
        "VTP Pruning Mode                : Disabled\n"
        "Device ID                       : 84b8.02aa.bb00\n"
        "\n"
        "Feature VLAN:\n"
        "--------------\n"
        "VTP Operating Mode                : Server\n"
        "Maximum VLANs supported locally   : 1005\n"
        "Number of existing VLANs          : 12\n"
        "Configuration Revision            : 4\n"
    )
    vtp = await get_vtp_status(_Conn(output))
    assert vtp["domain"] == "LAB"
    assert vtp["mode"] == "Server"
    assert vtp["revision_number"] == "4"


@pytest.mark.asyncio
async def test_etherchannel_parser():
    output = (
        "Group  Port-channel  Protocol    Ports\n"
        "------+-------------+-----------+------------------------------------------\n"
        "1      Po1(SU)         LACP      Gi1/0/47(P)   Gi1/0/48(P)\n"
    )
    bundles = await list_etherchannels(_Conn(output))
    assert bundles[0]["bundle"] == "Po1"
    assert bundles[0]["protocol"] == "LACP"
    assert [m["interface"] for m in bundles[0]["members"]] == ["Gi1/0/47", "Gi1/0/48"]


async def _device(client, hostname: str, ip: str, **over) -> str:
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"W5 {uuid.uuid4().hex[:8]}", "secret": {"username": "u", "password": "p"}},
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


async def _run_read(client, device_id: str, capability: str) -> dict:
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "OBSERVE",
                "targets": {"device_ids": [device_id]},
                "actions": [{"capability": capability, "parameters": {}}],
            },
        )
    ).json()
    final = await _wait_task(client, task["id"], {"SUCCESS", "FAILED"})
    assert final["status"] == "SUCCESS", final.get("error_message")
    results = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()
    return results["items"][0]["data"]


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


@pytest.mark.asyncio
async def test_wave5_reads(client):
    device_id = await _device(
        client, f"SW-W5-{uuid.uuid4().hex[:4]}", f"10.91.{uuid.uuid4().int % 200 + 1}.1"
    )
    for capability, key in [("vtp.get", "vtp"), ("etherchannel.list", "bundles")]:
        data = await _run_read(client, device_id, capability)
        assert key in data, f"{capability} missing {key}"


@pytest.mark.asyncio
async def test_set_voice_vlan_set_and_remove(client):
    device_id = await _device(
        client, f"SW-W5-{uuid.uuid4().hex[:4]}", f"10.91.{uuid.uuid4().int % 200 + 1}.2"
    )
    final, plan = await _run_write(
        client, device_id, "interface.set_voice_vlan", {"interface": "Gi1/0/15", "vlan_id": 120}
    )
    item = plan["items"][0] if plan.get("items") else {}
    assert final["status"] == "SUCCESS", f"set item={item.get('status')} {item.get('reason')}"
    assert plan["items"][0]["status"] == "VERIFIED"

    final, plan = await _run_write(
        client, device_id, "interface.set_voice_vlan", {"interface": "Gi1/0/15", "vlan_id": None}
    )
    item = plan["items"][0] if plan.get("items") else {}
    assert final["status"] == "SUCCESS", f"remove item={item.get('status')} {item.get('reason')}"
    assert plan["items"][0]["status"] == "VERIFIED"


@pytest.mark.asyncio
async def test_set_mode_full_path(client):
    device_id = await _device(
        client, f"SW-W5-{uuid.uuid4().hex[:4]}", f"10.91.{uuid.uuid4().int % 200 + 1}.3"
    )
    final, plan = await _run_write(
        client, device_id, "interface.set_mode", {"interface": "Gi1/0/15", "mode": "trunk"}
    )
    item = plan["items"][0] if plan.get("items") else {}
    assert final["status"] == "SUCCESS", f"item={item.get('status')} {item.get('reason')}"
    assert plan["items"][0]["status"] == "VERIFIED"


@pytest.mark.asyncio
async def test_set_mode_blocked_on_uplink(client):
    device_id = await _device(
        client, f"SW-W5-{uuid.uuid4().hex[:4]}", f"10.91.{uuid.uuid4().int % 200 + 1}.4"
    )
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "CHANGE",
                "targets": {"device_ids": [device_id]},
                "actions": [
                    {
                        "capability": "interface.set_mode",
                        "parameters": {"interface": "Gi1/0/48", "mode": "access"},
                    }
                ],
            },
        )
    ).json()
    planned = await _wait_task(client, task["id"], {"AWAITING_APPROVAL", "FAILED"})
    assert planned["status"] == "AWAITING_APPROVAL"
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert plan["items"][0]["status"] == "BLOCKED"


@pytest.mark.asyncio
async def test_portfast_full_path_and_trunk_block(client):
    device_id = await _device(
        client, f"SW-W5-{uuid.uuid4().hex[:4]}", f"10.91.{uuid.uuid4().int % 200 + 1}.5"
    )
    final, plan = await _run_write(
        client, device_id, "spanningtree.portfast", {"interface": "Gi1/0/15", "enabled": True}
    )
    item = plan["items"][0] if plan.get("items") else {}
    assert final["status"] == "SUCCESS", f"item={item.get('status')} {item.get('reason')}"
    assert plan["items"][0]["status"] == "VERIFIED"

    # Portfast on the trunk/uplink must be blocked at planning.
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "CHANGE",
                "targets": {"device_ids": [device_id]},
                "actions": [
                    {
                        "capability": "spanningtree.portfast",
                        "parameters": {"interface": "Gi1/0/48", "enabled": True},
                    }
                ],
            },
        )
    ).json()
    planned = await _wait_task(client, task["id"], {"AWAITING_APPROVAL", "FAILED"})
    assert planned["status"] == "AWAITING_APPROVAL"
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert plan["items"][0]["status"] == "BLOCKED"


@pytest.mark.asyncio
async def test_storm_control_set_and_remove(client):
    device_id = await _device(
        client, f"SW-W5-{uuid.uuid4().hex[:4]}", f"10.91.{uuid.uuid4().int % 200 + 1}.6"
    )
    final, plan = await _run_write(
        client, device_id, "storm_control.set", {"interface": "Gi1/0/15", "broadcast": "5.00"}
    )
    item = plan["items"][0] if plan.get("items") else {}
    assert final["status"] == "SUCCESS", f"set item={item.get('status')} {item.get('reason')}"
    assert plan["items"][0]["status"] == "VERIFIED"

    final, plan = await _run_write(
        client, device_id, "storm_control.set", {"interface": "Gi1/0/15", "broadcast": None}
    )
    item = plan["items"][0] if plan.get("items") else {}
    assert final["status"] == "SUCCESS", f"remove item={item.get('status')} {item.get('reason')}"
    assert plan["items"][0]["status"] == "VERIFIED"


@pytest.mark.asyncio
async def test_banner_set_full_path(client):
    device_id = await _device(
        client, f"SW-W5-{uuid.uuid4().hex[:4]}", f"10.91.{uuid.uuid4().int % 200 + 1}.7"
    )
    final, plan = await _run_write(
        client, device_id, "banner.set", {"text": "Authorized access only."}
    )
    item = plan["items"][0] if plan.get("items") else {}
    assert final["status"] == "SUCCESS", f"item={item.get('status')} {item.get('reason')}"
    assert plan["items"][0]["status"] == "VERIFIED"


@pytest.mark.asyncio
async def test_task_executions_listing(client):
    device_id = await _device(
        client, f"SW-W5-{uuid.uuid4().hex[:4]}", f"10.91.{uuid.uuid4().int % 200 + 1}.9"
    )
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "CHANGE",
                "targets": {"device_ids": [device_id]},
                "actions": [
                    {
                        "capability": "interface.clear_counters",
                        "parameters": {"interface": "Gi1/0/15"},
                    }
                ],
            },
        )
    ).json()
    planned = await _wait_task(client, task["id"], {"AWAITING_APPROVAL", "FAILED"})
    assert planned["status"] == "AWAITING_APPROVAL"
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    await client.post(f"/api/v1/tasks/{task['id']}/approve", json={"plan_version": plan["version"]})
    await client.post(f"/api/v1/tasks/{task['id']}/execute")
    final = await _wait_task(client, task["id"], {"SUCCESS", "PARTIAL", "FAILED"})
    assert final["status"] == "SUCCESS"
    attempts = (await client.get(f"/api/v1/tasks/{task['id']}/executions")).json()
    assert len(attempts) == 1
    assert attempts[0]["attempt_number"] == 1
    assert attempts[0]["status"] in {"SUCCESS", "COMPLETED"}
    steps = (await client.get(f"/api/v1/executions/{attempts[0]['id']}/steps")).json()
    assert any(s["stage"] == "CONNECT" for s in steps)


@pytest.mark.asyncio
async def test_banner_rejects_delimiter_char(client):
    device_id = await _device(
        client, f"SW-W5-{uuid.uuid4().hex[:4]}", f"10.91.{uuid.uuid4().int % 200 + 1}.8"
    )
    resp = await client.post(
        "/api/v1/tasks",
        json={
            "type": "CHANGE",
            "targets": {"device_ids": [device_id]},
            "actions": [{"capability": "banner.set", "parameters": {"text": "bad # banner"}}],
        },
    )
    assert resp.status_code == 422
