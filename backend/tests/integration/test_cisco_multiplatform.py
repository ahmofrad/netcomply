"""Integration tests for Cisco router, NX-OS, ASA onboarding, cli.show policy, and MCP templates."""

# ruff: noqa: S106 - test fixture credentials only

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass

import pytest


@dataclass
class _Resp:
    result: str
    failed: bool = False


class _MockCliConn:
    def __init__(self, responses: dict[str, str]) -> None:
        self.responses = responses

    async def send_command(self, cmd: str) -> _Resp:
        return _Resp(result=self.responses.get(cmd, "ok"))

    async def send_configs(self, cmds: list[str], **_kwargs) -> _Resp:
        return _Resp(result="ok")


@pytest.mark.integration
@pytest.mark.asyncio
async def test_cisco_router_nxos_asa_and_mcp_templates_end_to_end(client, monkeypatch):
    # 1. Admin can list curated multi-vendor ("etc.") Outbound MCP templates
    tpl_resp = await client.get("/api/v1/mcp-servers/templates")
    assert tpl_resp.status_code == 200, tpl_resp.text
    ids = {t["id"] for t in tpl_resp.json()["items"]}
    assert {"netbox", "librenms", "zabbix", "nornir-ansible"} <= ids

    # 2. Onboard Cisco IOS-XE router, Nexus NX-OS switch, and ASA firewall
    cred = (
        await client.post(
            "/api/v1/credential-profiles",
            json={
                "name": f"cisco-ssh-{uuid.uuid4().hex[:6]}",
                "secret": {"username": "netops", "password": "pw", "enable_secret": None},
            },
        )
    ).json()["id"]

    for payload in (
        {
            "hostname": "RTR-EDGE-01",
            "management_ip": "10.220.1.1",
            "vendor": "cisco",
            "platform": "iosxe",
            "device_type": "router",
            "role": "edge",
            "transport": {"type": "ssh", "port": 22},
            "credential_profile_id": cred,
        },
        {
            "hostname": "NX-CORE-01",
            "management_ip": "10.220.1.2",
            "vendor": "cisco",
            "platform": "nxos",
            "device_type": "switch",
            "role": "core",
            "transport": {"type": "ssh", "port": 22},
            "credential_profile_id": cred,
        },
        {
            "hostname": "ASA-EDGE-01",
            "management_ip": "10.220.1.3",
            "vendor": "cisco",
            "platform": "asa",
            "device_type": "firewall",
            "role": "firewall",
            "transport": {"type": "ssh", "port": 22},
            "credential_profile_id": cred,
        },
    ):
        resp = await client.post("/api/v1/devices", json=payload)
        assert resp.status_code == 201, resp.text
        assert resp.json()["device_type"] == payload["device_type"]
        assert resp.json()["platform"] == payload["platform"]

    nx_id = (await client.get("/api/v1/devices", params={"search": "NX-CORE-01"})).json()["items"][
        0
    ]["id"]
    asa_id = (await client.get("/api/v1/devices", params={"search": "ASA-EDGE-01"})).json()[
        "items"
    ][0]["id"]

    from app.devices import registry as dev_registry
    from app.devices.cisco_asa.driver import CiscoASADriver
    from app.devices.cisco_nxos.driver import CiscoNXOSDriver

    orig_create = dev_registry.create

    def fake_create(device):
        if device.platform == "nxos":
            return CiscoNXOSDriver(
                conn=_MockCliConn(
                    {"show vpc brief": "vPC domain id : 10\nPeer status : peer adjacency formed ok"}
                )
            )
        if device.platform == "asa":
            return CiscoASADriver(
                conn=_MockCliConn(
                    {
                        "show failover": (
                            "Failover On\n"
                            "        This host: Primary - Active\n"
                            "        Other host: Secondary - Standby Ready"
                        )
                    }
                )
            )
        return orig_create(device)

    monkeypatch.setattr(dev_registry, "create", fake_create)

    # 3. Execute platform-aware cli.show ("show vpc brief") on NX-OS and ha.status on ASA
    nx_task = await client.post(
        "/api/v1/tasks",
        json={
            "type": "OBSERVE",
            "targets": {"device_ids": [nx_id]},
            "actions": [{"capability": "cli.show", "parameters": {"command": "show vpc brief"}}],
        },
    )
    assert nx_task.status_code == 201, nx_task.text
    ntid = nx_task.json()["id"]
    for _ in range(50):
        t = (await client.get(f"/api/v1/tasks/{ntid}")).json()
        if t["status"] in ("SUCCESS", "PARTIAL", "FAILED"):
            break
        await asyncio.sleep(0.1)
    assert t["status"] == "SUCCESS", t
    nres = (await client.get(f"/api/v1/tasks/{ntid}/results")).json()
    assert "vPC domain id : 10" in nres["items"][0]["data"]["output"]

    asa_task = await client.post(
        "/api/v1/tasks",
        json={
            "type": "OBSERVE",
            "targets": {"device_ids": [asa_id]},
            "actions": [{"capability": "ha.status", "parameters": {}}],
        },
    )
    assert asa_task.status_code == 201, asa_task.text
    atid = asa_task.json()["id"]
    for _ in range(50):
        t = (await client.get(f"/api/v1/tasks/{atid}")).json()
        if t["status"] in ("SUCCESS", "PARTIAL", "FAILED"):
            break
        await asyncio.sleep(0.1)
    assert t["status"] == "SUCCESS", t
    ares = (await client.get(f"/api/v1/tasks/{atid}/results")).json()
    assert ares["items"][0]["data"]["ha_status"]["sync_status"] == "in-sync"

    # Disable synthetic non-fake devices so subsequent inventory sweeps don't probe test IPs.
    for host in ("RTR-EDGE-01", "NX-CORE-01", "ASA-EDGE-01"):
        for d in (await client.get("/api/v1/devices", params={"search": host})).json()["items"]:
            await client.post(f"/api/v1/devices/{d['id']}/disable")
