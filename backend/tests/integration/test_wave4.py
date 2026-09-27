"""Wave-4 capability tests: AAA/SPAN/dot1x/transceiver reads and the
port-security/speed-duplex/clear-counters/SPAN write paths."""

from __future__ import annotations

import asyncio
import itertools
import uuid

import pytest

from app.devices.cisco_ios.services import (
    get_aaa_config,
    get_dot1x_sessions,
    get_span_sessions,
    get_transceivers,
)

pytestmark = pytest.mark.integration

# Deterministic per-file IP allocation (session DB persists across tests).
_ips = itertools.count(1)


class _Conn:
    """Minimal scrapli stand-in returning canned command output."""

    def __init__(self, output: str) -> None:
        self._output = output

    async def send_command(self, cmd: str):
        class R:
            failed = False

        r = R()
        r.result = self._output
        return r


@pytest.mark.asyncio
async def test_aaa_parser_masks_keys():
    config = (
        "aaa new-model\n"
        "tacacs server TAC-PRIMARY\n"
        " address ipv4 10.10.0.30\n"
        " key 7 15110A001726\n"
        "radius server RAD-PRIMARY\n"
        " address ipv4 10.10.0.31\n"
        " key SecretRadiusKey\n"
        "tacacs-server host 10.10.0.32 key LegacyKey\n"
        "!\nend\n"
    )
    aaa = await get_aaa_config(_Conn(config))
    assert aaa.aaa_new_model is True
    assert aaa.tacacs_servers == (
        {"name": "TAC-PRIMARY", "address": "10.10.0.30", "key_configured": True},
        {"name": None, "address": "10.10.0.32", "key_configured": True},
    )
    assert aaa.radius_servers == (
        {"name": "RAD-PRIMARY", "address": "10.10.0.31", "key_configured": True},
    )
    # Key material must never appear anywhere in the normalized result.
    assert "15110A001726" not in repr(aaa)
    assert "SecretRadiusKey" not in repr(aaa)
    assert "LegacyKey" not in repr(aaa)


@pytest.mark.asyncio
async def test_span_parser():
    output = (
        "Session 1\n"
        "---------\n"
        "Type                   : Local Session\n"
        "Source Ports           :\n"
        "    Both               : Gi1/0/1,Gi1/0/2\n"
        "Destination Ports      : Gi1/0/10\n"
        "    Encapsulation      : Native\n"
        "\n"
        "Session 2\n"
        "---------\n"
        "Type                   : Local Session\n"
        "Source Ports           :\n"
        "    RX                 : Gi1/0/5\n"
        "Destination Ports      : Gi1/0/11\n"
    )
    sessions = await get_span_sessions(_Conn(output))
    assert len(sessions) == 2
    assert sessions[0].session_id == 1
    assert sessions[0].source_interfaces == ("Gi1/0/1", "Gi1/0/2")
    assert sessions[0].destination_interface == "Gi1/0/10"
    assert sessions[1].source_interfaces == ("Gi1/0/5",)


@pytest.mark.asyncio
async def test_dot1x_parser_tabular():
    output = (
        "Interface    MAC Address    Method   Domain   Status          Session\n"
        "Gi1/0/15     84b8.02aa.bb15 dot1x    DATA     Authz Success   3D0A0001\n"
        "Gi1/0/23     84b8.02aa.bb23 mab      DATA     Authz Failed    3D0B0002\n"
    )
    sessions = await get_dot1x_sessions(_Conn(output))
    assert len(sessions) == 2
    assert sessions[0].interface == "Gi1/0/15"
    assert sessions[0].method == "dot1x"
    assert sessions[0].status == "Authz Success"
    assert sessions[1].method == "mab"


@pytest.mark.asyncio
async def test_transceiver_parser_skips_headers():
    output = (
        "                                         Transmit   Receive\n"
        "                                         Power      Power\n"
        "Port      Temp(C)   Voltage   Current   (dBm)      (dBm)\n"
        "------    -------   --------  -------   --------   --------\n"
        "Te1/1/1   36.4      3.29      6.1       -2.1       -3.0\n"
        "Te1/1/2   37.1      3.30      6.2       -1.9       -2.8\n"
    )
    transceivers = await get_transceivers(_Conn(output))
    assert len(transceivers) == 2
    assert transceivers[0].interface == "Te1/1/1"
    assert transceivers[0].temperature_c == 36.4
    assert transceivers[0].rx_power_dbm == -3.0


@pytest.mark.asyncio
async def test_transceiver_parser_empty_when_monitoring_disabled():
    output = "Transceiver monitoring is disabled for all interfaces.\n"
    assert await get_transceivers(_Conn(output)) == []


@pytest.mark.asyncio
async def test_port_security_summary_table_parser():
    """Real IOS-XE 'show port-security' emits a summary table."""
    from app.devices.cisco_ios.services import get_port_security

    output = (
        "Secure Port  MaxSecureAddr  CurrentAddr  SecurityViolation  Security Action\n"
        "                (Count)       (Count)          (Count)\n"
        "---------------------------------------------------------------------------\n"
        "    Gi1/0/1              2            0                  0           Report\n"
        "   Gi1/0/10              2            1                  3         Shutdown\n"
    )
    entries = await get_port_security(_Conn(output))
    assert len(entries) == 2
    assert entries[0].interface == "Gi1/0/1"
    assert entries[0].maximum == 2
    assert entries[0].violation_mode == "Report"
    assert entries[1].current_count == 1
    assert entries[1].violation_count == 3


@pytest.mark.asyncio
async def test_port_security_interface_verbose_parser():
    from app.devices.cisco_ios.services import get_port_security_interface

    output = (
        "Port Security              : Enabled\n"
        "Port Status                : Secure-down\n"
        "Violation Mode             : Report\n"
        "Maximum MAC Addresses      : 2\n"
        "Total MAC Addresses        : 0\n"
        "Last Source Address:Vlan   : 0000.0000.0000:0\n"
        "Security Violation Count   : 0\n"
    )
    entry = await get_port_security_interface(_Conn(output), "Gi1/0/5")
    assert entry is not None
    assert entry.port_status == "Secure-down"
    assert entry.violation_mode == "Report"
    assert entry.maximum == 2

    disabled = await get_port_security_interface(
        _Conn("Port Security              : Disabled\n"), "Gi1/0/5"
    )
    assert disabled is None


async def _device(client, hostname: str, ip: str, **over) -> str:
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"W4 {uuid.uuid4().hex[:8]}", "secret": {"username": "u", "password": "p"}},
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
async def test_wave4_reads(client):
    device_id = await _device(
        client, f"SW-W4-{uuid.uuid4().hex[:4]}", f"10.93.{next(_ips)}.1"
    )
    for capability, key in [
        ("security.get_aaa", "aaa"),
        ("span.list", "sessions"),
        ("dot1x.list", "sessions"),
        ("interface.get_transceiver", "transceivers"),
    ]:
        data = await _run_read(client, device_id, capability)
        assert key in data, f"{capability} missing {key}"


@pytest.mark.asyncio
async def test_aaa_read_keys_masked(client):
    device_id = await _device(
        client, f"SW-W4-{uuid.uuid4().hex[:4]}", f"10.93.{next(_ips)}.2"
    )
    data = await _run_read(client, device_id, "security.get_aaa")
    assert "key" not in repr(data).lower().replace("key_configured", "")
    assert data["aaa"]["tacacs_servers"][0]["key_configured"] is True


@pytest.mark.asyncio
async def test_port_security_set_full_path(client):
    device_id = await _device(
        client, f"SW-W4-{uuid.uuid4().hex[:4]}", f"10.93.{next(_ips)}.3"
    )
    final, plan = await _run_write(
        client,
        device_id,
        "port_security.set",
        {"interface": "Gi1/0/15", "enabled": True, "maximum": 2, "violation": "restrict"},
    )
    item = plan["items"][0] if plan.get("items") else {}
    assert final["status"] == "SUCCESS", f"item={item.get('status')} {item.get('reason')}"
    assert plan["items"][0]["status"] == "VERIFIED"


@pytest.mark.asyncio
async def test_set_speed_duplex_full_path(client):
    device_id = await _device(
        client, f"SW-W4-{uuid.uuid4().hex[:4]}", f"10.93.{next(_ips)}.4"
    )
    final, plan = await _run_write(
        client,
        device_id,
        "interface.set_speed_duplex",
        {"interface": "Gi1/0/15", "speed": "100", "duplex": "full"},
    )
    item = plan["items"][0] if plan.get("items") else {}
    assert final["status"] == "SUCCESS", f"item={item.get('status')} {item.get('reason')}"
    assert plan["items"][0]["status"] == "VERIFIED"


@pytest.mark.asyncio
async def test_clear_counters_full_path(client):
    device_id = await _device(
        client, f"SW-W4-{uuid.uuid4().hex[:4]}", f"10.93.{next(_ips)}.5"
    )
    final, plan = await _run_write(
        client, device_id, "interface.clear_counters", {"interface": "Gi1/0/15"}
    )
    item = plan["items"][0] if plan.get("items") else {}
    assert final["status"] == "SUCCESS", f"item={item.get('status')} {item.get('reason')}"
    assert plan["items"][0]["status"] == "VERIFIED"


@pytest.mark.asyncio
async def test_span_add_then_remove_full_path(client):
    device_id = await _device(
        client, f"SW-W4-{uuid.uuid4().hex[:4]}", f"10.93.{next(_ips)}.6"
    )
    final, plan = await _run_write(
        client,
        device_id,
        "span.add",
        {
            "session": 5,
            "source_interfaces": ["Gi1/0/15"],
            "destination_interface": "Gi1/0/10",
        },
    )
    item = plan["items"][0] if plan.get("items") else {}
    assert final["status"] == "SUCCESS", f"add item={item.get('status')} {item.get('reason')}"
    assert plan["items"][0]["status"] == "VERIFIED"

    final, plan = await _run_write(client, device_id, "span.remove", {"session": 5})
    item = plan["items"][0] if plan.get("items") else {}
    assert final["status"] == "SUCCESS", f"remove item={item.get('status')} {item.get('reason')}"
    assert plan["items"][0]["status"] == "VERIFIED"


@pytest.mark.asyncio
async def test_span_remove_blocked_on_protected(client):
    device_id = await _device(
        client,
        f"SW-W4-{uuid.uuid4().hex[:4]}",
        f"10.93.{next(_ips)}.7",
        protected=True,
        protected_reason="core",
    )
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "CHANGE",
                "targets": {"device_ids": [device_id]},
                "actions": [{"capability": "span.remove", "parameters": {"session": 3}}],
            },
        )
    ).json()
    planned = await _wait_task(client, task["id"], {"AWAITING_APPROVAL", "FAILED"})
    assert planned["status"] == "AWAITING_APPROVAL"
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert plan["items"][0]["status"] == "BLOCKED"
