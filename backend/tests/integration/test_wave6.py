"""Wave-6 capability tests: ACL/VRF/license reads and the trunk-VLAN /
CDP / LLDP write paths."""

from __future__ import annotations

import asyncio
import itertools
import uuid

import pytest

from app.devices.cisco_ios.compliance import (
    expand_vlan_spec,
    get_acls,
    get_license_status,
    list_vrfs,
)

pytestmark = pytest.mark.integration

# Deterministic per-file IP allocation (session DB persists across tests).
_ips = itertools.count(1)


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
async def test_acl_parser_groups_entries():
    output = (
        "Extended IP access list BLOCK-GUEST\n"
        "    10 deny ip 10.20.0.0 0.0.255.255 any (42 matches)\n"
        "    20 permit ip any any (1234 matches)\n"
        "Standard IP access list 10\n"
        "    10 permit 10.10.0.0, wildcard bits 0.0.0.255\n"
        "    20 deny any log\n"
    )
    acls = await get_acls(_Conn(output))
    assert len(acls) == 2
    guest = next(a for a in acls if a.name == "BLOCK-GUEST")
    assert guest.acl_type == "Extended"
    assert len(guest.entries) == 2
    assert guest.entries[0].action == "deny"
    assert guest.entries[0].source == "10.20.0.0 0.0.255.255"
    assert guest.entries[0].matches == 42
    assert guest.entries[1].source == "any"
    standard = next(a for a in acls if a.name == "10")
    assert standard.acl_type == "Standard"
    assert standard.entries[1].log is True


@pytest.mark.asyncio
async def test_vrf_parser():
    output = (
        "  Name                             Default RD            Protocols   Interfaces\n"
        "  Mgmt-vrf                         <not set>             ipv4,ipv6   Gi0/0\n"
        "  GUEST                            65000:100             ipv4        Vl120\n"
    )
    vrfs = await list_vrfs(_Conn(output))
    assert len(vrfs) == 2
    assert vrfs[0].name == "Mgmt-vrf"
    assert vrfs[1].interfaces == ("Vl120",)


@pytest.mark.asyncio
async def test_license_status_parser():
    output = (
        "Smart Licensing is ENABLED\n"
        "Smart Licensing Using Policy is ENABLED\n"
        "\n"
        "Transport:\n"
        "  Type: Smart\n"
        "  URL: https://smartreceiver.cisco.com/licservice/license\n"
        "\n"
        "Registration:\n"
        "  Status: REGISTERED\n"
        "  Smart Account: Example Corp\n"
        "  Virtual Account: Network\n"
        "\n"
        "License Authorization:\n"
        "  Status: AUTHORIZED on Sep 24 2026 06:12:41 UTC\n"
    )
    status = await get_license_status(_Conn(output))
    assert status.smart_licensing_enabled is True
    assert status.registration_status == "REGISTERED"
    assert status.authorization_status.startswith("AUTHORIZED")
    assert status.smart_account == "Example Corp"


def test_vlan_spec_expansion():
    assert expand_vlan_spec("1-3,5,7-9") == {1, 2, 3, 5, 7, 8, 9}
    assert expand_vlan_spec("100") == {100}
    assert expand_vlan_spec("") == set()


async def _device(client, hostname: str, ip: str, **over) -> str:
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"W6 {uuid.uuid4().hex[:8]}", "secret": {"username": "u", "password": "p"}},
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
async def test_wave6_reads(client):
    device_id = await _device(
        client, f"SW-W6-{uuid.uuid4().hex[:4]}", f"10.85.{next(_ips)}.1"
    )
    for capability, key in [("acl.list", "acls"), ("vrf.list", "vrfs"), ("license.get", "license")]:
        data = await _run_read(client, device_id, capability)
        assert key in data, f"{capability} missing {key}"


@pytest.mark.asyncio
async def test_set_trunk_vlans_full_path(client):
    device_id = await _device(
        client, f"SW-W6-{uuid.uuid4().hex[:4]}", f"10.85.{next(_ips)}.2"
    )
    # Gi1/0/48 is the fake trunk.
    final, plan = await _run_write(
        client,
        device_id,
        "interface.set_trunk_vlans",
        {"interface": "Gi1/0/48", "vlans": [100, 120, 200]},
    )
    item = plan["items"][0] if plan.get("items") else {}
    assert final["status"] == "SUCCESS", f"item={item.get('status')} {item.get('reason')}"
    assert plan["items"][0]["status"] == "VERIFIED"

    # Idempotent re-run: same set → NO_CHANGE, task completes without approval.
    final, plan = await _run_write(
        client,
        device_id,
        "interface.set_trunk_vlans",
        {"interface": "Gi1/0/48", "vlans": [120, 100, 200]},
    )
    assert final["status"] == "SUCCESS"


@pytest.mark.asyncio
async def test_set_trunk_vlans_blocked_on_access_port(client):
    device_id = await _device(
        client, f"SW-W6-{uuid.uuid4().hex[:4]}", f"10.85.{next(_ips)}.3"
    )
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "CHANGE",
                "targets": {"device_ids": [device_id]},
                "actions": [
                    {
                        "capability": "interface.set_trunk_vlans",
                        "parameters": {"interface": "Gi1/0/15", "vlans": [100]},
                    }
                ],
            },
        )
    ).json()
    planned = await _wait_task(client, task["id"], {"AWAITING_APPROVAL", "FAILED"})
    assert planned["status"] == "AWAITING_APPROVAL"
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert plan["items"][0]["status"] == "BLOCKED"
    assert "not a trunk" in plan["items"][0]["reason"]


@pytest.mark.asyncio
async def test_cdp_and_lldp_full_path(client):
    device_id = await _device(
        client, f"SW-W6-{uuid.uuid4().hex[:4]}", f"10.85.{next(_ips)}.4"
    )
    final, plan = await _run_write(
        client, device_id, "cdp.set", {"interface": "Gi1/0/15", "enabled": False}
    )
    item = plan["items"][0] if plan.get("items") else {}
    assert final["status"] == "SUCCESS", f"cdp item={item.get('status')} {item.get('reason')}"
    assert plan["items"][0]["status"] == "VERIFIED"

    final, plan = await _run_write(
        client, device_id, "lldp.set", {"interface": "Gi1/0/15", "enabled": False}
    )
    item = plan["items"][0] if plan.get("items") else {}
    assert final["status"] == "SUCCESS", f"lldp item={item.get('status')} {item.get('reason')}"
    assert plan["items"][0]["status"] == "VERIFIED"
