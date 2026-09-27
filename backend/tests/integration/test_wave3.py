"""Wave-3 capability tests (v0.6): service reads, port security, QoS,
and the write path for service setters + errdisable recovery + port-security."""

from __future__ import annotations

import asyncio
import itertools
import uuid

import pytest

from app.devices.cisco_ios.services import get_network_services

pytestmark = pytest.mark.integration

# Deterministic per-file IP allocation (session DB persists across tests).
_ips = itertools.count(1)


async def _device(client, hostname: str, ip: str, **over) -> str:
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"W3 {uuid.uuid4().hex[:8]}", "secret": {"username": "u", "password": "p"}},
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
async def test_services_parser_from_running_config():
    """Config-line parsing covers ntp/dns/syslog/snmp uniformly."""
    config = (
        "hostname SW-X\n"
        "ntp server 10.10.0.5\n"
        "ntp server 10.10.0.6\n"
        "ip name-server 10.10.0.10 10.10.0.11\n"
        "logging host 10.10.0.20\n"
        "snmp-server community VerySecretString RO\n"
        "snmp-server community OtherOne RW\n"
    )
    services = await get_network_services(None, None) if False else None  # parser is pure

    # Call the module-level parse path directly via a fake conn.
    class FakeConn:
        async def send_command(self, cmd):
            class R:
                failed = False
                result = config

            return R()

    services = await get_network_services(FakeConn())
    assert services.ntp_servers == ("10.10.0.5", "10.10.0.6")
    assert services.dns_servers == ("10.10.0.10", "10.10.0.11")
    assert services.syslog_servers == ("10.10.0.20",)
    # Community strings are masked — never returned.
    assert all(c["community"] == "[REDACTED]" for c in services.snmp_communities)
    assert {c["access"] for c in services.snmp_communities} == {"RO", "RW"}


@pytest.mark.asyncio
async def test_wave3_reads(client):
    device_id = await _device(
        client, f"SW-W3-{uuid.uuid4().hex[:4]}", f"10.96.{next(_ips)}.1"
    )
    for capability, key in [
        ("ntp.get", "services"),
        ("dns.get", "services"),
        ("syslog.get_servers", "services"),
        ("snmp.get_community", "services"),
        ("port_security.list", "port_security"),
        ("qos.list", "policies"),
    ]:
        data = await _run_read(client, device_id, capability)
        assert key in data, f"{capability} missing {key}"


@pytest.mark.asyncio
async def test_snmp_communities_masked_in_read(client):
    device_id = await _device(
        client, f"SW-W3-{uuid.uuid4().hex[:4]}", f"10.96.{next(_ips)}.2"
    )
    data = await _run_read(client, device_id, "snmp.get_community")
    assert all(c["community"] == "[REDACTED]" for c in data["services"]["snmp_communities"])


@pytest.mark.asyncio
async def test_ntp_set_servers_full_path(client):
    device_id = await _device(
        client, f"SW-W3-{uuid.uuid4().hex[:4]}", f"10.96.{next(_ips)}.3"
    )
    final, plan = await _run_write(client, device_id, "ntp.set_servers", {"servers": ["10.10.0.5"]})
    item = plan["items"][0] if plan.get("items") else {}
    assert final["status"] == "SUCCESS", (
        f"{final.get('error_code')}: {final.get('error_message')} | "
        f"item={item.get('status')} {item.get('reason')}"
    )
    assert plan["items"][0]["status"] == "VERIFIED"


@pytest.mark.asyncio
async def test_errdisable_recovery_full_path(client):
    device_id = await _device(
        client, f"SW-W3-{uuid.uuid4().hex[:4]}", f"10.96.{next(_ips)}.4"
    )
    final, plan = await _run_write(
        client, device_id, "interface.errdisable_recovery", {"interface": "Gi1/0/22"}
    )
    item = plan["items"][0] if plan.get("items") else {}
    assert final["status"] == "SUCCESS", f"item={item.get('status')} {item.get('reason')}"
    assert plan["items"][0]["status"] == "VERIFIED"


@pytest.mark.asyncio
async def test_port_security_set_max_full_path(client):
    device_id = await _device(
        client, f"SW-W3-{uuid.uuid4().hex[:4]}", f"10.96.{next(_ips)}.5"
    )
    final, plan = await _run_write(
        client, device_id, "port_security.set_max", {"interface": "Gi1/0/15", "maximum": 2}
    )
    item = plan["items"][0] if plan.get("items") else {}
    assert final["status"] == "SUCCESS", (
        f"item={item.get('status')} {item.get('reason')} proposed={item.get('proposed')}"
    )
    assert plan["items"][0]["status"] == "VERIFIED"


@pytest.mark.asyncio
async def test_snmp_set_community_blocked_on_protected(client):
    device_id = await _device(
        client,
        f"SW-W3-{uuid.uuid4().hex[:4]}",
        f"10.96.{next(_ips)}.6",
        protected=True,
        protected_reason="core",
    )
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "CHANGE",
                "targets": {"device_ids": [device_id]},
                "actions": [
                    {
                        "capability": "snmp.set_community",
                        "parameters": {"community": "NewCommunity1", "access": "RO"},
                    }
                ],
            },
        )
    ).json()
    planned = await _wait_task(client, task["id"], {"AWAITING_APPROVAL", "FAILED"})
    assert planned["status"] == "AWAITING_APPROVAL"
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert plan["items"][0]["status"] == "BLOCKED"
    assert plan["items"][0]["risk"] == "HIGH"
