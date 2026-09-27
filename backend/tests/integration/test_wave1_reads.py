"""Wave-1 read capability integration tests (v0.5): registry, dispatch,
normalized results through the fake driver."""

from __future__ import annotations

import asyncio
import itertools
import uuid

import pytest

pytestmark = pytest.mark.integration

# Deterministic per-file IP allocation (session DB persists across tests).
_ips = itertools.count(1)


async def _device(client, hostname: str, ip: str) -> str:
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"W1 {uuid.uuid4().hex[:8]}", "secret": {"username": "u", "password": "p"}},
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


async def _run_read(
    client, device_id: str, capability: str, parameters: dict | None = None
) -> dict:
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "OBSERVE",
                "targets": {"device_ids": [device_id]},
                "actions": [{"capability": capability, "parameters": parameters or {}}],
            },
        )
    ).json()
    for _ in range(150):
        body = (await client.get(f"/api/v1/tasks/{task['id']}")).json()
        if body["status"] in {"SUCCESS", "PARTIAL", "FAILED"}:
            break
        await asyncio.sleep(0.1)
    assert body["status"] == "SUCCESS", body.get("error_message")
    results = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()
    assert results["items"], "expected at least one result item"
    return results["items"][0]["data"]


@pytest.mark.parametrize(
    "capability,result_key",
    [
        ("neighbor.list", "neighbors"),
        ("vlan.list", "vlans"),
        ("mac.list", "mac_entries"),
        ("arp.list", "arp_entries"),
        ("spanningtree.list", "ports"),
        ("system.get_resources", "resources"),
        ("system.get_environment", "environment"),
        ("system.get_logs", "logs"),
        ("system.get_inventory", "items"),
        ("stack.list", "members"),
        ("interface.err_disabled", "interfaces"),
        ("interface.get_power", "interfaces"),
        ("routing.get_routes", "routes"),
        ("routing.get_neighbors", "neighbors"),
        ("dhcp.get_bindings", "bindings"),
        ("redundancy.list", "groups"),
    ],
)
async def test_wave1_reads_return_normalized_data(client, capability, result_key):
    device_id = await _device(
        client, f"SW-W1-{uuid.uuid4().hex[:4]}", f"10.98.{next(_ips)}.1"
    )
    data = await _run_read(client, device_id, capability)
    value = data[result_key]
    assert isinstance(value, list) or isinstance(value, dict), f"missing {result_key}"
    if isinstance(value, list):
        assert len(value) >= 1, f"{result_key} should not be empty"


async def test_config_diff_reports_clean(client):
    device_id = await _device(
        client, f"SW-W1-{uuid.uuid4().hex[:4]}", f"10.98.{next(_ips)}.5"
    )
    data = await _run_read(client, device_id, "config.diff")
    assert data["has_unsaved_changes"] is False
    assert data["changed_lines"] == 0


async def test_routing_neighbors_protocol_param(client):
    device_id = await _device(
        client, f"SW-W1-{uuid.uuid4().hex[:4]}", f"10.98.{next(_ips)}.6"
    )
    data = await _run_read(client, device_id, "routing.get_neighbors", {"protocol": "ospf"})
    assert data["neighbors"][0]["protocol"] == "ospf"


async def test_mac_list_filter(client):
    device_id = await _device(
        client, f"SW-W1-{uuid.uuid4().hex[:4]}", f"10.98.{next(_ips)}.7"
    )
    data = await _run_read(client, device_id, "mac.list", {"vlan": 100})
    assert all(e["vlan_id"] == 100 for e in data["mac_entries"])
    data_none = await _run_read(client, device_id, "mac.list", {"vlan": 999})
    assert data_none["mac_entries"] == []
