"""Topology endpoint test: managed/unmanaged nodes and merged edges."""

from __future__ import annotations

import uuid

import pytest

pytestmark = pytest.mark.integration


async def _device(client, hostname: str, ip: str) -> None:
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"TP {uuid.uuid4().hex[:8]}", "secret": {"username": "u", "password": "p"}},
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


async def test_topology_builds_graph(client):
    await _device(client, "SW-ACCESS-01", "10.99.9.1")
    await _device(client, "SW-CORE-01", "10.99.9.2")

    graph = (await client.post("/api/v1/topology/refresh")).json()
    nodes = {n["hostname"]: n for n in graph["nodes"]}
    assert "SW-ACCESS-01" in nodes and "SW-CORE-01" in nodes
    assert nodes["SW-ACCESS-01"]["managed"] is True
    assert "AP-FLOOR2-01" in nodes
    assert nodes["AP-FLOOR2-01"]["managed"] is False

    # SW-ACCESS-01 sees SW-CORE-01 and vice versa — one merged edge between them.
    core_edges = [
        e for e in graph["edges"] if {e["source"], e["target"]} == {"sw-access-01", "sw-core-01"}
    ]
    assert len(core_edges) == 1

    # Unmanaged host edge present too.
    ap_edges = [e for e in graph["edges"] if "ap-floor2-01" in {e["source"], e["target"]}]
    assert len(ap_edges) >= 1


async def test_topology_get_uses_cache(client, monkeypatch):
    # Even with cache cleared and drivers unavailable, GET loads the persisted snapshot.
    from app.topology.service import clear_topology_cache

    clear_topology_cache()

    async def _fail_if_swept(*_args, **_kwargs):
        raise AssertionError("GET /api/v1/topology unexpectedly swept live devices")

    monkeypatch.setattr("app.topology.service.open_device_driver", _fail_if_swept)
    first = (await client.get("/api/v1/topology")).json()
    assert first["nodes"]
    assert "sw-access-01" in {n["id"] for n in first["nodes"]}
    assert any(n.get("management_ip") == "10.99.9.1" for n in first["nodes"])
