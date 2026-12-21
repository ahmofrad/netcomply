"""MikroTik RouterOS integration tests: device create, reads, write flow, safety.

Uses a fixture connection instead of a live router. No SSH connection is opened.
"""

# ruff: noqa: S104, S106 - test fixture credentials/bind addresses only

from __future__ import annotations

import asyncio
import uuid

import pytest

pytestmark = pytest.mark.integration


async def _wait(client, task_id: str, states: set[str], timeout_seconds: float = 20.0) -> dict:
    body: dict = {}
    for _ in range(int(timeout_seconds * 10)):
        body = (await client.get(f"/api/v1/tasks/{task_id}")).json()
        if body["status"] in states:
            return body
        await asyncio.sleep(0.1)
    raise AssertionError(f"Task {task_id} stuck at {body.get('status')}")


class _FakeRouterOSConnection:
    def __init__(self) -> None:
        self.commands: list[str] = []
        self.writes: list[str] = []
        self.closed = False
        self.management_ip = "10.80.0.1"
        self.disabled = {"ether4": True}
        self.comments = {"ether1": "WAN management", "ether3": "Server port"}
        self.extra_interfaces: list[str] = []
        self.route_text: str | None = None
        self.bridge_port_text = ""
        self.bridge_vlan_text = ""
        self.vlan_text = ""
        self.bonding_text = ""
        self.routing_rule_text = ""
        self.ipv6_address_text = ""
        self.ipv6_route_text = ""
        self.ipv6_neighbor_text = ""
        self.export_text = "# jan/01/2026 by RouterOS 7.16.1\n/interface ethernet\n"
        self.filter_text = (
            "chain=input action=accept protocol=tcp dst-port=22 disabled=false dynamic=false"
        )
        self.nat_text = (
            "chain=srcnat action=masquerade out-interface=ether1 disabled=false"
        )
        self.lease_text = (
            "address=10.80.0.50 mac-address=AA:BB:CC:00:00:50 host-name=laptop "
            "server=dhcp1 status=bound expires-after=1d client-id=1:aa dynamic=true"
        )
        self.bridge_host_text = (
            "mac-address=AA:BB:CC:00:00:51 bridge=bridge1 port=ether3 vlan-id=10 "
            "local=false dynamic=true"
        )
        self.ipsec_text = (
            "state=established remote-address=198.51.100.2 local-address=10.80.0.1 "
            "side=responder rx-byte=100 tx-byte=200 uptime=1h"
        )
        self.service_text = "name=ssh port=22 address= disabled=false invalid=false"

    def _interface_lines(self) -> str:
        lines = []
        for name, mac in (
            ("ether1", "AA:BB:CC:DD:EE:01"),
            ("ether2", "AA:BB:CC:DD:EE:02"),
            ("ether3", "AA:BB:CC:DD:EE:03"),
            ("ether4", "AA:BB:CC:DD:EE:04"),
        ):
            disabled = "true" if self.disabled.get(name) else "false"
            running = "false" if self.disabled.get(name) else "true"
            comment = self.comments.get(name)
            suffix = f' comment="{comment}"' if comment else ""
            lines.append(
                f'name={name} type=ether actual-mtu=1500 l2mtu=1598 mac-address={mac} '
                f"running={running} disabled={disabled}{suffix}"
            )
        lines.extend(self.extra_interfaces)
        return "\n".join(lines)

    def _result(self, command: str) -> str:
        if command == "/interface print as-value":
            return self._interface_lines()
        if command == "/ip address print as-value":
            network = self.management_ip.rsplit(".", 1)[0] + ".0"
            return (
                f"address={self.management_ip}/24 network={network} interface=ether1 "
                "actual-interface=ether1 dynamic=false disabled=false\n"
                "address=10.80.0.2/24 network=10.80.0.0 interface=ether2 "
                "actual-interface=ether2 dynamic=false disabled=false"
            )
        if command == "/ipv6 address print as-value":
            return self.ipv6_address_text
        if command == "/ip route print as-value":
            if self.route_text is not None:
                return self.route_text
            gateway = self.management_ip.rsplit(".", 1)[0] + ".254"
            return (
                f"dst-address=0.0.0.0/0 gateway={gateway} "
                f"immediate-gw={gateway}%ether2 distance=1 static=true active=true"
            )
        if command == "/ipv6 route print as-value":
            return self.ipv6_route_text
        if command == "/interface bridge port print as-value":
            return self.bridge_port_text
        if command == "/interface bridge vlan print as-value":
            return self.bridge_vlan_text
        if command == "/interface vlan print as-value":
            return self.vlan_text
        if command == "/interface bonding print as-value":
            return self.bonding_text
        if command == "/routing rule print as-value":
            return self.routing_rule_text
        if command == "/ip firewall filter print as-value":
            return self.filter_text
        if command == "/ip firewall nat print as-value":
            return self.nat_text
        if command == "/ip dhcp-server lease print as-value":
            return self.lease_text
        if command == "/interface bridge host print as-value":
            return self.bridge_host_text
        if command == "/ip ipsec active-peers print as-value":
            return self.ipsec_text
        if command == "/ip service print as-value":
            return self.service_text
        if command.startswith("/interface ethernet monitor "):
            return "status=link-ok auto-negotiation=true speed=1Gbps full-duplex=true"
        if command == "/system identity print":
            return "name: CCR-OPS-01"
        if command == "/system resource print as-value":
            return (
                "uptime=1d2h3m4s version=7.16.1 (stable) free-memory=1000 "
                "total-memory=4000 cpu-load=5 free-hdd-space=500 total-hdd-space=2000 "
                "architecture-name=arm64 board-name=CCR1016-12G"
            )
        if command == "/system routerboard print as-value":
            return (
                "model=CCR1016-12G serial-number=9C1A0B2C3D4E "
                "current-firmware=7.16.1 upgrade-firmware=7.16.1"
            )
        if command == "/system health print as-value":
            return "name=temperature value=40 type=C\nname=voltage value=24 type=V"
        if command == "/ip arp print as-value":
            return (
                "address=10.80.0.5 mac-address=AA:BB:CC:00:00:05 interface=ether2 "
                "dynamic=true complete=true"
            )
        if command == "/ip neighbor print as-value":
            return (
                "interface=ether2 address=10.80.0.5 identity=CORE-01 platform=MikroTik "
                "version=7.16.1 lldp=true"
            )
        if command == "/ipv6 neighbor print as-value":
            return self.ipv6_neighbor_text
        if command == "/interface print stats as-value":
            return (
                "name=ether1 rx-byte=1000 tx-byte=2000 rx-error=1 tx-error=0 "
                "rx-fcs-error=0\n"
                "name=ether3 rx-byte=100 tx-byte=200 rx-error=0 tx-error=0 rx-fcs-error=2"
            )
        if command == "/export":
            return self.export_text
        if command == "/interface print":
            return self._interface_lines()
        if command == "/system resource print":
            return (
                "uptime=1d2h3m4s version=7.16.1 (stable) free-memory=1000 "
                "total-memory=4000 cpu-load=5"
            )
        if command.startswith("/interface set "):
            self.writes.append(command)
            if 'disabled=yes' in command:
                self.disabled["ether3"] = True
            elif 'disabled=no' in command:
                self.disabled["ether3"] = False
            elif "comment=" in command:
                value = command.split("comment=", 1)[1].strip().strip('"')
                self.comments["ether3"] = value
            return ""
        return ""

    async def send_command(self, command: str):
        from types import SimpleNamespace

        self.commands.append(command)
        return SimpleNamespace(failed=False, result=self._result(command), channel_input=command)

    async def close(self) -> None:
        self.closed = True


def _patch_driver(monkeypatch, fake: _FakeRouterOSConnection) -> None:
    from app.devices import registry as dev_registry
    from app.devices.mikrotik_routeros.driver import MikroTikRouterOSDriver

    orig_create = dev_registry.create

    def fake_create(device):
        if device.platform == "routeros":
            return MikroTikRouterOSDriver(conn=fake)
        return orig_create(device)

    monkeypatch.setattr(dev_registry, "create", fake_create)


async def _create_router_device(
    client,
    *,
    role: str = "edge",
    protected: bool = False,
    fake: _FakeRouterOSConnection | None = None,
) -> str:
    cred = (
        await client.post(
            "/api/v1/credential-profiles",
            json={
                "name": f"routeros-{uuid.uuid4().hex[:6]}",
                "secret": {"username": "netcomply", "password": "secret"},
            },
        )
    ).json()["id"]
    management_ip = f"10.82.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}"
    created = await client.post(
        "/api/v1/devices",
        json={
            "hostname": f"CCR-OPS-{uuid.uuid4().hex[:6]}",
            "management_ip": management_ip,
            "vendor": "mikrotik",
            "platform": "routeros",
            "device_type": "router",
            "role": role,
            "transport": {"type": "ssh", "port": 22},
            "credential_profile_id": cred,
            "protected": protected,
            "protected_reason": "test protected router" if protected else None,
        },
    )
    assert created.status_code == 201, created.text
    if fake is not None:
        fake.management_ip = management_ip
    body = created.json()
    assert body["vendor"] == "mikrotik"
    assert body["platform"] == "routeros"
    assert body["device_type"] == "router"
    return body["id"]


async def test_create_router_device_accepts_routeros_ssh(client):
    device_id = await _create_router_device(client)
    fetched = (await client.get(f"/api/v1/devices/{device_id}")).json()
    assert fetched["platform"] == "routeros"
    assert fetched["device_type"] == "router"
    assert fetched["transport"] == {"type": "ssh", "port": 22}


async def test_routeros_reads_and_interface_write_flow(client, monkeypatch):
    fake = _FakeRouterOSConnection()
    _patch_driver(monkeypatch, fake)
    device_id = await _create_router_device(client, fake=fake)

    results: dict[str, dict] = {}
    for capability in (
        "device.get_facts",
        "interface.list",
        "interface.get",
        "system.get_resources",
        "system.get_environment",
        "routing.get_routes",
        "arp.list",
        "neighbor.list",
        "interface.errors",
        "device.get_config",
    ):
        parameters = {"interface": "ether3"} if capability == "interface.get" else {}
        task = (
            await client.post(
                "/api/v1/tasks",
                json={
                    "type": "OBSERVE",
                    "targets": {"device_ids": [device_id]},
                    "actions": [{"capability": capability, "parameters": parameters}],
                },
            )
        ).json()
        final = await _wait(client, task["id"], {"SUCCESS", "FAILED"})
        assert final["status"] == "SUCCESS", (capability, final.get("error_message"))
        result = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()["items"][0]
        results[capability] = result["data"]

    facts = results["device.get_facts"]["facts"]
    assert facts["vendor"] == "mikrotik"
    assert facts["platform"] == "routeros"
    assert facts["model"] == "CCR1016-12G"
    assert facts["serial_number"] == "9C1A0B2C3D4E"
    assert facts["os_version"] == "7.16.1 (stable)"
    assert facts["architecture"] == "arm64"

    interfaces = {item["name"]: item for item in results["interface.list"]["interfaces"]}
    assert interfaces["ether1"]["is_uplink"] is True
    assert interfaces["ether2"]["is_uplink"] is True
    assert interfaces["ether3"]["description"] == "Server port"
    assert interfaces["ether3"]["speed_mbps"] == 1000
    assert results["interface.get"]["interface"]["name"] == "ether3"

    resources = results["system.get_resources"]["resources"]
    assert resources["cpu_5_sec_pct"] == 5
    assert resources["os_version"] == "7.16.1 (stable)"
    environment = results["system.get_environment"]["environment"]
    assert [s["name"] for s in environment["sensors"]] == ["temperature", "voltage"]
    routes = results["routing.get_routes"]["routes"]
    assert routes[0]["network"] == "0.0.0.0"
    assert routes[0]["nexthop_if"] == "ether2"
    assert results["arp.list"]["arp_entries"][0]["ip_address"] == "10.80.0.5"
    assert results["neighbor.list"]["neighbors"][0]["neighbor_hostname"] == "CORE-01"
    errors = {i["name"]: i for i in results["interface.errors"]["interfaces"]}
    assert errors["ether3"]["crc_errors"] == 2
    assert "RouterOS" in results["device.get_config"]["config"]

    # Interface shutdown: plan -> approval -> execute -> verify.
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "CHANGE",
                "targets": {"device_ids": [device_id]},
                "actions": [
                    {"capability": "interface.shutdown", "parameters": {"interface": "ether3"}}
                ],
            },
        )
    ).json()
    planned = await _wait(client, task["id"], {"AWAITING_APPROVAL", "FAILED"})
    assert planned["status"] == "AWAITING_APPROVAL", planned
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    item = plan["items"][0]
    assert item["status"] == "PLANNED"
    assert item["rollback"] == {"capability": "interface.no_shutdown", "interface": "ether3"}
    assert any(p["name"] == "not_uplink" and p["status"] == "PASS" for p in item["prechecks"])

    approved = await client.post(
        f"/api/v1/tasks/{task['id']}/approve",
        json={"plan_version": plan["version"], "comment": "approved for test"},
    )
    assert approved.status_code == 200, approved.text
    executed = await client.post(f"/api/v1/tasks/{task['id']}/execute")
    assert executed.status_code == 202, executed.text
    final = await _wait(client, task["id"], {"SUCCESS", "PARTIAL", "FAILED"})
    assert final["status"] == "SUCCESS", final
    after = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert after["items"][0]["status"] == "VERIFIED"
    assert '/interface set "ether3" disabled=yes' in fake.writes
    assert fake.disabled["ether3"] is True

    audit = (await client.get(f"/api/v1/audit-events?task_id={task['id']}")).json()
    event_types = {row["event_type"] for row in audit["items"]}
    assert {"task.created", "task.approved", "change.executed", "change.verified"}.issubset(
        event_types
    )

    # Description write with an old comment gets a reliable inverse.
    desc_task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "CHANGE",
                "targets": {"device_ids": [device_id]},
                "actions": [
                    {
                        "capability": "interface.set_description",
                        "parameters": {"interface": "ether3", "description": "New label"},
                    }
                ],
            },
        )
    ).json()
    desc_planned = await _wait(client, desc_task["id"], {"AWAITING_APPROVAL", "FAILED"})
    assert desc_planned["status"] == "AWAITING_APPROVAL", desc_planned
    desc_plan = (await client.get(f"/api/v1/tasks/{desc_task['id']}/plan")).json()
    desc_item = desc_plan["items"][0]
    assert desc_item["status"] == "PLANNED"
    assert desc_item["rollback"] == {
        "capability": "interface.set_description",
        "interface": "ether3",
        "description": "Server port",
    }
    await client.post(
        f"/api/v1/tasks/{desc_task['id']}/approve",
        json={"plan_version": desc_plan["version"]},
    )
    await client.post(f"/api/v1/tasks/{desc_task['id']}/execute")
    desc_final = await _wait(client, desc_task["id"], {"SUCCESS", "PARTIAL", "FAILED"})
    assert desc_final["status"] == "SUCCESS", desc_final
    assert fake.comments["ether3"] == "New label"
    assert '/interface set "ether3" comment="New label"' in fake.writes


async def test_routeros_empty_comment_has_no_reliable_rollback_inverse(client, monkeypatch):
    fake = _FakeRouterOSConnection()
    _patch_driver(monkeypatch, fake)
    device_id = await _create_router_device(client, fake=fake)
    # ether2 has no comment in the fake. It is the default-route interface,
    # but set_description is allowed there; only shutdown blocks uplinks.
    desc_task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "CHANGE",
                "targets": {"device_ids": [device_id]},
                "actions": [
                    {
                        "capability": "interface.set_description",
                        "parameters": {"interface": "ether2", "description": "Label"},
                    }
                ],
            },
        )
    ).json()
    desc_final = await _wait(
        client, desc_task["id"], {"AWAITING_APPROVAL", "SUCCESS", "FAILED"}
    )
    assert desc_final["status"] == "AWAITING_APPROVAL", desc_final
    desc_plan = (await client.get(f"/api/v1/tasks/{desc_task['id']}/plan")).json()
    assert desc_plan["items"][0]["status"] == "PLANNED"
    assert desc_plan["items"][0]["rollback"] is None


async def test_routeros_blocks_management_default_route_and_protected_devices(
    client, monkeypatch
):
    fake = _FakeRouterOSConnection()
    _patch_driver(monkeypatch, fake)
    device_id = await _create_router_device(client, fake=fake)

    for interface in ("ether1", "ether2"):
        task = (
            await client.post(
                "/api/v1/tasks",
                json={
                    "type": "CHANGE",
                    "targets": {"device_ids": [device_id]},
                    "actions": [
                        {
                            "capability": "interface.shutdown",
                            "parameters": {"interface": interface},
                        }
                    ],
                },
            )
        ).json()
        final = await _wait(client, task["id"], {"AWAITING_APPROVAL", "SUCCESS", "FAILED"})
        assert final["status"] == "AWAITING_APPROVAL", final
        plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
        item = plan["items"][0]
        assert item["status"] == "BLOCKED", (interface, item)
        assert any(
            p["name"] == "not_uplink" and p["status"] == "FAIL" for p in item["prechecks"]
        )
        assert item["rollback"] is None
    assert fake.writes == []

    protected_id = await _create_router_device(client, protected=True, fake=fake)
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "CHANGE",
                "targets": {"device_ids": [protected_id]},
                "actions": [
                    {"capability": "interface.shutdown", "parameters": {"interface": "ether3"}}
                ],
            },
        )
    ).json()
    final = await _wait(client, task["id"], {"AWAITING_APPROVAL", "SUCCESS", "FAILED"})
    assert final["status"] == "AWAITING_APPROVAL", final
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert plan["items"][0]["status"] == "BLOCKED"
    assert "protected" in plan["items"][0]["reason"].lower()
    assert fake.writes == []


async def test_routeros_already_down_interface_is_no_change(client, monkeypatch):
    fake = _FakeRouterOSConnection()
    _patch_driver(monkeypatch, fake)
    device_id = await _create_router_device(client, fake=fake)
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "CHANGE",
                "targets": {"device_ids": [device_id]},
                "actions": [
                    {"capability": "interface.shutdown", "parameters": {"interface": "ether4"}}
                ],
            },
        )
    ).json()
    final = await _wait(client, task["id"], {"SUCCESS", "AWAITING_APPROVAL", "FAILED"})
    assert final["status"] == "SUCCESS"
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert plan["items"][0]["status"] == "NO_CHANGE"
    assert fake.writes == []


async def test_routeros_rejects_out_of_scope_writes_and_viewer_tasks(client, monkeypatch):
    fake = _FakeRouterOSConnection()
    _patch_driver(monkeypatch, fake)
    device_id = await _create_router_device(client, fake=fake)

    # Known capabilities outside the RouterOS scope plan are blocked in planning.
    for capability, parameters in (
        ("config.save", {}),
        ("vlan.create", {"vlan_id": 10, "name": "test"}),
        ("device.reload", {"in_minutes": 5}),
    ):
        response = await client.post(
            "/api/v1/tasks",
            json={
                "type": "CHANGE",
                "targets": {"device_ids": [device_id]},
                "actions": [{"capability": capability, "parameters": parameters}],
            },
        )
        assert response.status_code == 201, (capability, response.text)
        final = await _wait(
            client, response.json()["id"], {"AWAITING_APPROVAL", "SUCCESS", "FAILED"}
        )
        assert final["status"] == "AWAITING_APPROVAL", (capability, final)
        plan = (await client.get(f"/api/v1/tasks/{response.json()['id']}/plan")).json()
        item = plan["items"][0]
        assert item["status"] == "BLOCKED", (capability, item)
        assert any(
            p["name"] == "platform_supported" and p["status"] == "FAIL"
            for p in item["prechecks"]
        )

    # Raw CLI reads are rejected on RouterOS.
    cli_resp = await client.post(
        "/api/v1/tasks",
        json={
            "type": "OBSERVE",
            "targets": {"device_ids": [device_id]},
            "actions": [{"capability": "cli.show", "parameters": {"command": "show version"}}],
        },
    )
    assert cli_resp.status_code == 201, cli_resp.text
    cli_final = await _wait(
        client, cli_resp.json()["id"], {"SUCCESS", "FAILED", "UNSUPPORTED"}
    )
    assert cli_final["status"] != "SUCCESS", cli_final
    assert not any("show version" in command for command in fake.commands)

    # A capability that does not exist at all is rejected at task creation.
    unknown = await client.post(
        "/api/v1/tasks",
        json={
            "type": "CHANGE",
            "targets": {"device_ids": [device_id]},
            "actions": [{"capability": "router.firewall.set", "parameters": {}}],
        },
    )
    assert unknown.status_code in {400, 422}, unknown.text
    assert fake.writes == []

    suffix = uuid.uuid4().hex[:6]
    for username, role in (
        (f"ros-view-{suffix}", "viewer"),
        (f"ros-op-{suffix}", "operator"),
    ):
        created = await client.post(
            "/api/v1/users",
            json={"username": username, "password": "test-password-123", "roles": [role]},
        )
        assert created.status_code == 201, created.text

    viewer_login = (
        await client.post(
            "/api/v1/auth/login",
            json={"username": f"ros-view-{suffix}", "password": "test-password-123"},
        )
    ).json()["access_token"]
    viewer_headers = {"Authorization": f"Bearer {viewer_login}"}
    viewer_me = (await client.get("/api/v1/auth/me", headers=viewer_headers)).json()
    assert "device.read" in viewer_me["permissions"]
    assert "task.create" not in viewer_me["permissions"]
    viewer_task = await client.post(
        "/api/v1/tasks",
        headers=viewer_headers,
        json={
            "type": "OBSERVE",
            "targets": {"device_ids": [device_id]},
            "actions": [{"capability": "interface.list", "parameters": {}}],
        },
    )
    assert viewer_task.status_code == 403

    operator_login = (
        await client.post(
            "/api/v1/auth/login",
            json={"username": f"ros-op-{suffix}", "password": "test-password-123"},
        )
    ).json()["access_token"]
    operator_task = await client.post(
        "/api/v1/tasks",
        headers={"Authorization": f"Bearer {operator_login}"},
        json={
            "type": "OBSERVE",
            "targets": {"device_ids": [device_id]},
            "actions": [{"capability": "interface.list", "parameters": {}}],
        },
    )
    assert operator_task.status_code == 201, operator_task.text
    final = await _wait(client, operator_task.json()["id"], {"SUCCESS", "FAILED"})
    assert final["status"] == "SUCCESS", final.get("error_message")


async def test_routeros_blocks_bridge_vlan_and_bond_member_shutdown(client, monkeypatch):
    fake = _FakeRouterOSConnection()
    fake.disabled = {}
    fake.extra_interfaces = [
        "name=vlan10 type=vlan actual-mtu=1500 l2mtu=1598 running=true disabled=false",
        "name=bridge1 type=bridge actual-mtu=1500 l2mtu=1598 running=true disabled=false",
        "name=bond1 type=bonding actual-mtu=1500 l2mtu=1598 running=true disabled=false",
    ]
    fake.bridge_port_text = "interface=ether3 bridge=bridge1 dynamic=false disabled=false"
    fake.bonding_text = "name=bond1 slaves=ether4 mode=802.3ad"
    fake.vlan_text = "name=vlan10 interface=ether2 vlan-id=10 dynamic=false disabled=false"
    _patch_driver(monkeypatch, fake)
    device_id = await _create_router_device(client, fake=fake)

    for interface, reason in (
        ("ether3", "member of bridge bridge1"),
        ("ether4", "member of bond bond1"),
        ("vlan10", "VLAN interface"),
        ("bridge1", "bridge interface"),
        ("bond1", "bond interface"),
    ):
        task = (
            await client.post(
                "/api/v1/tasks",
                json={
                    "type": "CHANGE",
                    "targets": {"device_ids": [device_id]},
                    "actions": [
                        {
                            "capability": "interface.shutdown",
                            "parameters": {"interface": interface},
                        }
                    ],
                },
            )
        ).json()
        final = await _wait(client, task["id"], {"AWAITING_APPROVAL", "SUCCESS", "FAILED"})
        assert final["status"] == "AWAITING_APPROVAL", (interface, final)
        plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
        item = plan["items"][0]
        assert item["status"] == "BLOCKED", (interface, item)
        assert reason in item["reason"], (interface, item)
        assert item["risk"] == "HIGH", (interface, item)
        assert any(
            p["name"] == "not_topology_member" and p["status"] == "FAIL"
            for p in item["prechecks"]
        ), (interface, item)
        assert item["rollback"] is None
    assert fake.writes == []


async def test_routeros_blocks_recursive_vrf_and_policy_default_route_shutdown(
    client, monkeypatch
):
    fake = _FakeRouterOSConnection()
    fake.disabled = {}
    fake.route_text = "\n".join(
        [
            # Recursive default route: 192.0.2.1 resolves via the connected
            # 192.0.2.0/24 route on ether3.
            "dst-address=0.0.0.0/0 gateway=192.0.2.1 distance=1 static=true active=true",
            "dst-address=192.0.2.0/24 gateway=ether3 distance=0 connected=true active=true",
            # VRF default route on ether4.
            "dst-address=0.0.0.0/0 gateway=10.80.0.253 immediate-gw=10.80.0.253%ether4 "
            "distance=1 static=true active=true vrf-interface=vrf-blue",
        ]
    )
    fake.routing_rule_text = (
        "dst-address=0.0.0.0/0 action=lookup table=policy-wan interface=ether2 "
        "disabled=false"
    )
    _patch_driver(monkeypatch, fake)
    device_id = await _create_router_device(client, fake=fake)

    for interface in ("ether2", "ether3", "ether4"):
        task = (
            await client.post(
                "/api/v1/tasks",
                json={
                    "type": "CHANGE",
                    "targets": {"device_ids": [device_id]},
                    "actions": [
                        {
                            "capability": "interface.shutdown",
                            "parameters": {"interface": interface},
                        }
                    ],
                },
            )
        ).json()
        final = await _wait(client, task["id"], {"AWAITING_APPROVAL", "SUCCESS", "FAILED"})
        assert final["status"] == "AWAITING_APPROVAL", (interface, final)
        plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
        item = plan["items"][0]
        assert item["status"] == "BLOCKED", (interface, item)
        assert any(
            p["name"] == "not_uplink" and p["status"] == "FAIL" for p in item["prechecks"]
        ), (interface, item)
        assert item["rollback"] is None
    assert fake.writes == []


async def test_routeros_inspection_reads_and_cli_show(client, monkeypatch):
    fake = _FakeRouterOSConnection()
    _patch_driver(monkeypatch, fake)
    device_id = await _create_router_device(client, fake=fake)

    async def observe(capability: str, parameters: dict | None = None) -> dict:
        task = (
            await client.post(
                "/api/v1/tasks",
                json={
                    "type": "OBSERVE",
                    "targets": {"device_ids": [device_id]},
                    "actions": [
                        {"capability": capability, "parameters": parameters or {}}
                    ],
                },
            )
        ).json()
        final = await _wait(client, task["id"], {"SUCCESS", "FAILED", "UNSUPPORTED"})
        assert final["status"] == "SUCCESS", (capability, final)
        return (
            await client.get(f"/api/v1/tasks/{task['id']}/results")
        ).json()["items"][0]["data"]

    addresses = await observe("ip.address.list")
    assert addresses["ip_addresses"][0]["address"] == f"{fake.management_ip}/24"
    assert addresses["ip_addresses"][0]["interface"] == "ether1"
    filters = await observe("firewall.filter.list")
    assert filters["filter_rules"][0]["dst_port"] == "22"
    nats = await observe("firewall.nat.list")
    assert nats["nat_rules"][0]["action"] == "masquerade"
    leases = await observe("dhcp.get_bindings")
    assert leases["bindings"][0]["ip_address"] == "10.80.0.50"
    hosts = await observe("bridge.host.list")
    assert hosts["bridge_hosts"][0]["vlan_id"] == 10
    tunnels = await observe("vpn.ipsec.list")
    assert tunnels["vpn_tunnels"][0]["status"] == "established"
    services = await observe("system.get_services")
    assert services["services"][0]["name"] == "ssh"
    cli = await observe("cli.show", {"command": "/system identity print"})
    assert "CCR-OPS-01" in cli["output"]

    rejected = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "OBSERVE",
                "targets": {"device_ids": [device_id]},
                "actions": [
                    {
                        "capability": "cli.show",
                        "parameters": {"command": "/interface set ether1 disabled=yes"},
                    }
                ],
            },
        )
    ).json()
    rejected_final = await _wait(
        client, rejected["id"], {"SUCCESS", "FAILED", "UNSUPPORTED"}
    )
    assert rejected_final["status"] != "SUCCESS"
    assert fake.writes == []


async def test_routeros_config_backup_redacts_and_config_drift_detects_changes(
    client, monkeypatch
):
    from sqlalchemy import select

    from app.database.session import get_sessionmaker
    from app.models.execution import Snapshot

    fake = _FakeRouterOSConnection()
    fake.export_text = (
        "# RouterOS 7.16.1\n/interface ethernet\nset ether1 comment=old\n"
        '/user add name=admin password="top-secret"\n'
    )
    _patch_driver(monkeypatch, fake)
    device_id = await _create_router_device(client, fake=fake)

    async def observe(capability: str) -> dict:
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
        final = await _wait(client, task["id"], {"SUCCESS", "FAILED"})
        assert final["status"] == "SUCCESS", (capability, final)
        return (
            await client.get(f"/api/v1/tasks/{task['id']}/results")
        ).json()["items"][0]["data"]

    first_drift = await observe("config.drift")
    assert first_drift["available"] is False
    await observe("config.backup")
    baseline = await observe("config.drift")
    assert baseline["baseline"] is True
    assert baseline["changed"] is False

    fake.export_text = fake.export_text.replace("comment=old", "comment=new")
    await observe("config.backup")
    drift = await observe("config.drift")
    assert drift["changed"] is True
    assert drift["added_lines"] >= 1
    assert drift["removed_lines"] >= 1
    assert "top-secret" not in drift["diff"]
    assert "comment=new" in drift["diff"]

    async with get_sessionmaker()() as session:
        snapshots = list(
            (
                await session.execute(
                    select(Snapshot).where(
                        Snapshot.device_id == uuid.UUID(device_id),
                        Snapshot.snapshot_type == "CONFIG_BACKUP",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(snapshots) >= 2
    assert all("top-secret" not in str(row.data_json) for row in snapshots)
