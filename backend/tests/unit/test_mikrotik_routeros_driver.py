"""MikroTik RouterOS SSH CLI driver tests (fixture connection, no live router).

Covers RouterOS v6 and v7 ``print as-value`` output shapes, fixed read
commands, interface write command formatting, safety flags, and error mapping.
"""

# ruff: noqa: S104, S106, S107 - fixture credentials/bind addresses only

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.core.errors import (
    AuthenticationFailedError,
    CommandTimeoutError,
    DeviceUnreachableError,
    ErrorCode,
    NetcomplyError,
    ParsingFailedError,
)
from app.devices.base.driver import ConnectionTarget
from app.devices.mikrotik_routeros.driver import (
    MikroTikRouterOSDriver,
    _parse_speed_mbps,
    _parse_uptime_seconds,
    _quote,
    parse_as_value,
)

V7_INTERFACES = "\n".join(
    [
        'name=ether1 type=ether actual-mtu=1500 l2mtu=1598 mac-address=AA:BB:CC:DD:EE:01 '
        'running=true disabled=false comment="WAN management"',
        'name=ether2 type=ether actual-mtu=1500 l2mtu=1598 mac-address=AA:BB:CC:DD:EE:02 '
        "running=true disabled=false",
        'name=ether3 type=ether actual-mtu=1500 l2mtu=1598 mac-address=AA:BB:CC:DD:EE:03 '
        'running=true disabled=false comment="Server port"',
        'name=ether4 type=ether actual-mtu=1500 l2mtu=1598 mac-address=AA:BB:CC:DD:EE:04 '
        "running=false disabled=true comment=spare",
    ]
)

V7_ADDRESSES = "\n".join(
    [
        "address=10.0.0.1/24 network=10.0.0.0 interface=ether1 actual-interface=ether1 "
        "dynamic=false disabled=false invalid=false",
        "address=10.0.0.2/24 network=10.0.0.0 interface=ether2 actual-interface=ether2 "
        "dynamic=false disabled=false invalid=false",
    ]
)

V7_ROUTES = "\n".join(
    [
        "dst-address=0.0.0.0/0 gateway=10.0.0.254 immediate-gw=10.0.0.254%ether2 "
        "distance=1 static=true active=true comment=default",
        "dst-address=10.0.0.0/24 gateway=ether2 immediate-gw=10.0.0.0%ether2 "
        "distance=0 connected=true active=true",
    ]
)

V7_RESOURCE = (
    "uptime=1w2d03:04:05 version=7.16.1 (stable) free-memory=1000 total-memory=4000 "
    "cpu-load=7 cpu=ARM64 cpu-count=4 cpu-frequency=1400 free-hdd-space=500 "
    "total-hdd-space=2000 architecture-name=arm64 board-name=CCR1016-12G platform=MikroTik"
)

V7_ROUTERBOARD = (
    "routerboard=true model=CCR1016-12G serial-number=9C1A0B2C3D4E "
    "firmware-type=ar9344 current-firmware=7.16.1 upgrade-firmware=7.16.1"
)

V6_INTERFACES = "\n".join(
    [
        'name=ether1 type=ether actual-mtu=1500 l2mtu=1598 mac-address=AA:BB:CC:DD:EE:11 '
        'running=true disabled=false comment="Uplink to core"',
        "name=ether2 type=ether actual-mtu=1500 l2mtu=1598 mac-address=AA:BB:CC:DD:EE:12 "
        "running=true disabled=false",
    ]
)

V6_ADDRESSES = "\n".join(
    [
        "address=10.0.0.1/24 network=10.0.0.0 interface=ether1 actual-interface=ether1 "
        "dynamic=false disabled=false",
        "address=10.0.0.2/30 network=10.0.0.0 interface=ether2 actual-interface=ether2 "
        "dynamic=false disabled=false",
    ]
)

V6_ROUTES = (
    "dst-address=0.0.0.0/0 gateway=10.0.0.2 distance=1 static=true active=true "
    "comment=default"
)

V6_RESOURCE = (
    "uptime=2d1h3m4s version=6.49.10 free-memory=800 total-memory=2048 cpu-load=3 "
    "free-hdd-space=200 total-hdd-space=1024 architecture-name=mipsbe board-name=CCR1016-12G"
)


class FakeRouterOS:
    def __init__(self, *, v6: bool = False) -> None:
        self.v6 = v6
        self.commands: list[str] = []
        self.fail_commands: dict[str, str] = {}
        self.raise_commands: dict[str, Exception] = {}
        self.health_text = (
            "name=temperature value=42 type=C\nname=voltage value=24.1 type=V\n"
            "name=fan1-speed value=5200 type=RPM"
        )
        self.routerboard_fails = False
        self.stats_primary_fails = False
        self.interfaces_text = V6_INTERFACES if v6 else V7_INTERFACES
        self.address_text = V6_ADDRESSES if v6 else V7_ADDRESSES
        self.route_text = V6_ROUTES if v6 else V7_ROUTES
        self.bridge_port_text = ""
        self.bridge_vlan_text = ""
        self.vlan_text = ""
        self.bonding_text = ""
        self.routing_rule_text = ""
        self.ipv6_address_text = ""
        self.ipv6_route_text = ""
        self.ipv6_neighbor_text = ""
        self.filter_text = ""
        self.nat_text = ""
        self.lease_text = ""
        self.bridge_host_text = ""
        self.ipsec_text = ""
        self.service_text = ""
        self.export_text = "# jan/01/2026 00:00:00 by RouterOS 7.16.1\n/interface ethernet\n"
        self.closed = False
        self.host_key: Any = None

    def _result(self, command: str) -> str:
        if command == "/interface print as-value":
            return self.interfaces_text
        if command == "/ip address print as-value":
            return self.address_text
        if command == "/ipv6 address print as-value":
            return self.ipv6_address_text
        if command == "/ip route print as-value":
            return self.route_text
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
            if "ether3" in command:
                return "status=link-ok auto-negotiation=true speed=100Mbps full-duplex=true"
            return "status=link-ok auto-negotiation=true speed=1Gbps full-duplex=true"
        if command == "/system identity print":
            return "name: CCR-LAB-01"
        if command == "/system resource print as-value":
            return V6_RESOURCE if self.v6 else V7_RESOURCE
        if command == "/system routerboard print as-value":
            if self.routerboard_fails:
                raise NetcomplyError("rejected", code=ErrorCode.COMMAND_REJECTED)
            return V7_ROUTERBOARD
        if command == "/system health print as-value":
            return self.health_text
        if command == "/ip arp print as-value":
            return (
                "address=10.0.0.5 mac-address=AA:BB:CC:00:00:05 interface=ether2 "
                "dynamic=true complete=true\n"
                "address=10.0.0.6 mac-address=AA:BB:CC:00:00:06 interface=ether1 "
                "dynamic=false complete=true"
            )
        if command == "/ip neighbor print as-value":
            return (
                "interface=ether2 address=10.0.0.7 mac-address=AA:BB:CC:00:00:07 "
                "identity=CORE-01 platform=MikroTik version=7.16.1 lldp=true\n"
                "interface=ether1 address=10.0.0.8 identity=PEER-01 cdp=true"
            )
        if command == "/ipv6 neighbor print as-value":
            return self.ipv6_neighbor_text
        if command == "/interface print stats as-value":
            if self.stats_primary_fails:
                raise NetcomplyError("rejected", code=ErrorCode.COMMAND_REJECTED)
            return (
                "name=ether1 rx-byte=1000 tx-byte=2000 rx-error=2 tx-error=1 "
                "rx-fcs-error=0\n"
                "name=ether3 rx-byte=100 tx-byte=200 rx-error=0 tx-error=0 rx-fcs-error=3"
            )
        if command == "/interface ethernet print stats as-value":
            return (
                "name=ether1 rx-byte=1000 tx-byte=2000 rx-error=2 tx-error=1 "
                "rx-fcs-error=0\n"
                "name=ether3 rx-byte=100 tx-byte=200 rx-error=0 tx-error=0 rx-fcs-error=3"
            )
        if command == "/export":
            return self.export_text
        if command == "/interface print":
            return self.interfaces_text
        if command == "/system resource print":
            return V6_RESOURCE if self.v6 else V7_RESOURCE
        if command.startswith("/interface set "):
            return ""
        return ""

    async def send_command(self, command: str) -> SimpleNamespace:
        self.commands.append(command)
        if command in self.raise_commands:
            raise self.raise_commands[command]
        if command in self.fail_commands:
            return SimpleNamespace(
                failed=True, result=self.fail_commands[command], channel_input=command
            )
        try:
            result = self._result(command)
        except NetcomplyError as exc:
            if exc.code != ErrorCode.COMMAND_REJECTED:
                raise
            return SimpleNamespace(failed=True, result=exc.message, channel_input=command)
        return SimpleNamespace(failed=False, result=result, channel_input=command)

    async def close(self) -> None:
        self.closed = True


def _target(host: str = "10.0.0.1", hostname: str = "CCR-LAB-01") -> ConnectionTarget:
    return ConnectionTarget(
        host=host, port=22, platform="routeros", device_id="rtr-1", hostname=hostname
    )


def _secret(username: str = "netcomply", password: str = "secret") -> SimpleNamespace:
    return SimpleNamespace(username=username, password=password, enable_secret=None)


def _driver(
    fake: FakeRouterOS | None = None, *, v6: bool = False
) -> tuple[MikroTikRouterOSDriver, FakeRouterOS]:
    conn = fake or FakeRouterOS(v6=v6)
    return MikroTikRouterOSDriver(conn=conn), conn


def test_routeros_capabilities_are_scoped_to_the_plan():
    from app.capabilities import registry as capabilities

    driver = MikroTikRouterOSDriver()
    assert driver.supported_capabilities() == {
        "device.get_facts",
        "device.get_config",
        "config.backup",
        "config.drift",
        "cli.show",
        "interface.list",
        "interface.get",
        "interface.errors",
        "system.get_resources",
        "system.get_environment",
        "system.get_services",
        "routing.get_routes",
        "arp.list",
        "neighbor.list",
        "ip.address.list",
        "firewall.filter.list",
        "firewall.nat.list",
        "bridge.host.list",
        "dhcp.get_bindings",
        "vpn.ipsec.list",
        "interface.shutdown",
        "interface.no_shutdown",
        "interface.set_description",
    }
    for name in driver.supported_capabilities():
        capability = capabilities.get(name)
        assert "routeros" in capability.supported_platforms, name
        if name.startswith("interface.") and name.split(".")[1] in {
            "shutdown",
            "no_shutdown",
            "set_description",
        }:
            assert capability.access == "write"
            assert capability.operation_type == "change"
            assert capability.approval_required is True
        else:
            assert capability.access == "read"
            assert capability.operation_type == "observe"
            assert capability.approval_required is False
    assert "routeros" in capabilities.get("cli.show").supported_platforms
    for name in ("cli.diagnostic", "config.diff", "config.save", "device.reload"):
        assert "routeros" not in capabilities.get(name).supported_platforms
    for forbidden in (
        "create_vlan",
        "delete_vlan",
        "save_config",
        "reload_device",
        "run_diagnostic",
    ):
        assert not hasattr(driver, forbidden)


def test_routeros_registry_selects_ssh_driver():
    from app.devices import registry

    device = SimpleNamespace(
        vendor="mikrotik", platform="routeros", transport_type="ssh"
    )
    assert isinstance(registry.create(device), MikroTikRouterOSDriver)


def test_as_value_parser_handles_quotes_escapes_and_spaces():
    rows = parse_as_value(
        'name=ether1 comment="WAN \\"primary\\" link" disabled=false '
        "version=7.16.1 (stable)"
    )
    assert rows == [
        {
            "name": "ether1",
            "comment": 'WAN "primary" link',
            "disabled": "false",
            "version": "7.16.1 (stable)",
        }
    ]
    assert _parse_uptime_seconds("1w2d3h4m5s") == 604800 * 1 + 86400 * 2 + 3600 * 3 + 240 + 5
    assert _parse_uptime_seconds("2d03:04:05") == 86400 * 2 + 3600 * 3 + 240 + 5
    assert _parse_speed_mbps("1Gbps") == 1000
    assert _parse_speed_mbps("100Mbps") == 100
    assert _quote('a"b\\c') == '"a\\"b\\\\c"'
    with pytest.raises(NetcomplyError):
        _quote("bad\nvalue")


async def test_routeros_v7_reads_facts_interfaces_resources_routes_arp_neighbors_errors():
    driver, conn = _driver()
    await driver.open(_target(), _secret())
    try:
        facts = await driver.get_facts()
        assert facts.hostname == "CCR-LAB-01"
        assert facts.vendor == "mikrotik"
        assert facts.platform == "routeros"
        assert facts.model == "CCR1016-12G"
        assert facts.serial_number == "9C1A0B2C3D4E"
        assert facts.os_version == "7.16.1 (stable)"
        assert facts.architecture == "arm64"
        assert facts.uptime_seconds == 604800 + 86400 * 2 + 3600 * 3 + 240 + 5

        interfaces = await driver.list_interfaces()
        by_name = {iface.name: iface for iface in interfaces}
        assert list(by_name) == ["ether1", "ether2", "ether3", "ether4"]
        assert by_name["ether1"].is_uplink is True  # holds the management IP
        assert by_name["ether2"].is_uplink is True  # active default-route interface
        assert by_name["ether3"].is_uplink is False
        assert by_name["ether1"].description == "WAN management"
        assert by_name["ether1"].admin_status == "up"
        assert by_name["ether1"].oper_status == "up"
        assert by_name["ether1"].mac_address == "AA:BB:CC:DD:EE:01"
        assert by_name["ether1"].mtu == 1500
        assert by_name["ether1"].l2_mtu == 1598
        assert by_name["ether3"].speed_mbps == 100
        assert by_name["ether3"].duplex == "full"
        assert by_name["ether4"].admin_status == "down"
        assert by_name["ether4"].oper_status == "down"
        assert await driver.get_interface("ether3") is not None
        assert await driver.get_interface("missing") is None
        assert [i.name for i in await driver.list_interfaces({"admin_status": "down"})] == [
            "ether4"
        ]

        resources = await driver.get_resources()
        assert resources.cpu_5_sec_pct == 7
        assert resources.memory_total_bytes == 4000
        assert resources.memory_free_bytes == 1000
        assert resources.memory_used_bytes == 3000
        assert resources.disk_total_bytes == 2000
        assert resources.disk_free_bytes == 500
        assert resources.uptime_seconds == 604800 + 172800 + 10800 + 240 + 5
        assert resources.os_version == "7.16.1 (stable)"

        environment = await driver.get_environment()
        assert [sensor["name"] for sensor in environment.sensors] == [
            "temperature",
            "voltage",
            "fan1-speed",
        ]
        assert environment.sensors[0]["value"] == "42"
        assert environment.sensors[0]["type"] == "C"

        routes = await driver.get_routes()
        assert len(routes) == 2
        assert routes[0].network == "0.0.0.0"
        assert routes[0].prefix_length == 0
        assert routes[0].nexthop_ip == "10.0.0.254"
        assert routes[0].nexthop_if == "ether2"
        assert routes[0].protocol == "static"
        assert routes[0].distance == 1
        assert routes[0].comment == "default"
        assert routes[1].protocol == "connected"

        arp = await driver.list_arp()
        assert [entry.ip_address for entry in arp] == ["10.0.0.5", "10.0.0.6"]
        assert arp[0].interface == "ether2"
        filtered = await driver.list_arp("10.0.0.6")
        assert [entry.ip_address for entry in filtered] == ["10.0.0.6"]

        neighbors = await driver.get_neighbors()
        assert [(n.local_interface, n.neighbor_hostname) for n in neighbors] == [
            ("ether2", "CORE-01"),
            ("ether1", "PEER-01"),
        ]
        assert neighbors[0].protocol == "lldp"
        assert neighbors[1].protocol == "cdp"

        errors = await driver.get_interface_errors()
        by_error_name = {row.name: row for row in errors}
        assert by_error_name["ether1"].input_errors == 2
        assert by_error_name["ether1"].output_errors == 1
        assert by_error_name["ether1"].admin_status == "up"
        assert by_error_name["ether3"].crc_errors == 3
        assert by_error_name["ether3"].total_errors == 3

        config = await driver.get_config("running")
        assert config.startswith("# jan/01/2026")
    finally:
        await driver.close()
    assert conn.closed is True
    assert "/export" in conn.commands
    assert not any("show-sensitive" in command for command in conn.commands)
    assert not any("monitor" in command and " once " not in command for command in conn.commands)


async def test_routeros_v6_facts_health_fallback_and_default_route_interface():
    fake = FakeRouterOS(v6=True)
    fake.routerboard_fails = True
    fake.stats_primary_fails = True
    fake.health_text = ""
    driver, conn = _driver(fake)
    await driver.open(_target(host="10.0.0.1"), _secret())
    try:
        facts = await driver.get_facts()
        assert facts.os_version == "6.49.10"
        assert facts.model == "CCR1016-12G"
        assert facts.serial_number is None
        assert facts.architecture == "mipsbe"
        assert facts.uptime_seconds == 2 * 86400 + 3600 + 180 + 4

        interfaces = await driver.list_interfaces()
        by_name = {iface.name: iface for iface in interfaces}
        assert by_name["ether1"].is_uplink is True
        assert by_name["ether2"].is_uplink is True
        assert by_name["ether1"].description == "Uplink to core"

        environment = await driver.get_environment()
        assert environment.sensors == []

        errors = await driver.get_interface_errors()
        assert [row.name for row in errors] == ["ether1", "ether3"]
    finally:
        await driver.close()
    assert "/interface ethernet print stats as-value" in conn.commands


async def test_routeros_write_commands_are_exact_and_quoted():
    driver, conn = _driver()
    await driver.open(_target(), _secret())
    try:
        await driver.shutdown_interface("ether3")
        await driver.no_shutdown_interface("ether3")
        await driver.set_interface_description("ether3", "WAN backup")
    finally:
        await driver.close()
    assert conn.commands[-3:] == [
        '/interface set "ether3" disabled=yes',
        '/interface set "ether3" disabled=no',
        '/interface set "ether3" comment="WAN backup"',
    ]


async def test_routeros_optional_monitor_failure_does_not_break_interface_reads():
    fake = FakeRouterOS()
    fake.fail_commands['/interface ethernet monitor "ether1" once as-value'] = (
        "failure: no such item"
    )
    driver, _ = _driver(fake)
    await driver.open(_target(), _secret())
    try:
        interfaces = await driver.list_interfaces()
        assert len(interfaces) == 4
        assert interfaces[0].speed_mbps is None
    finally:
        await driver.close()


@pytest.mark.parametrize(
    "command,expected",
    [
        ("/system resource print as-value", ParsingFailedError),
        ("/interface print as-value", ParsingFailedError),
    ],
)
async def test_routeros_unexpected_or_missing_output_is_parsing_failed(command, expected):
    # Replace normal output with a non-as-value line.
    class BadRouterOS(FakeRouterOS):
        def _result(self, requested: str) -> str:
            if requested == command:
                return "this is not key value output"
            return super()._result(requested)

    driver, _ = _driver(BadRouterOS())
    await driver.open(_target(), _secret())
    try:
        with pytest.raises(expected):
            if command.startswith("/system resource"):
                await driver.get_resources()
            else:
                await driver.list_interfaces()
    finally:
        await driver.close()


async def test_routeros_rejected_command_error_mapping_and_redaction():
    fake = FakeRouterOS()
    fake.fail_commands["/interface print as-value"] = (
        'failure: password="supersecret" bad command'
    )
    driver, _ = _driver(fake)
    await driver.open(_target(), _secret())
    try:
        with pytest.raises(NetcomplyError) as exc:
            await driver.list_interfaces()
        assert exc.value.code == ErrorCode.COMMAND_REJECTED
        assert "supersecret" not in exc.value.message
    finally:
        await driver.close()


async def test_routeros_transport_failures_map_to_stable_error_codes():
    fake = FakeRouterOS()
    fake.raise_commands["/system identity print"] = TimeoutError("timed out")
    driver, _ = _driver(fake)
    await driver.open(_target(), _secret())
    try:
        with pytest.raises(CommandTimeoutError):
            await driver.get_facts()
    finally:
        await driver.close()

    fake = FakeRouterOS()
    fake.raise_commands["/system identity print"] = RuntimeError("authentication failed")
    driver, _ = _driver(fake)
    await driver.open(_target(), _secret())
    try:
        with pytest.raises(AuthenticationFailedError):
            await driver.get_facts()
    finally:
        await driver.close()

    fake = FakeRouterOS()
    fake.raise_commands["/system identity print"] = RuntimeError("connection reset")
    driver, _ = _driver(fake)
    await driver.open(_target(), _secret())
    try:
        with pytest.raises(DeviceUnreachableError):
            await driver.get_facts()
    finally:
        await driver.close()


async def test_routeros_missing_username_fails_before_connecting():
    driver = MikroTikRouterOSDriver()
    with pytest.raises(AuthenticationFailedError):
        await driver.open(_target(), _secret(username=""))


async def test_routeros_config_type_and_host_key():
    driver, conn = _driver()
    await driver.open(_target(), _secret())
    try:
        with pytest.raises(NetcomplyError) as exc:
            await driver.get_config("startup")
        assert exc.value.code == ErrorCode.UNSUPPORTED_CAPABILITY
        assert await driver.get_host_key() is None
        with pytest.raises(NetcomplyError) as show_exc:
            await driver.run_show("show version")
        assert show_exc.value.code == ErrorCode.COMMAND_REJECTED
        assert (await driver.run_show("/system resource print")).startswith("uptime=")

        class _Key:
            def get_algorithm(self) -> str:
                return "ssh-ed25519"

            def get_fingerprint(self, hash_name: str = "sha256") -> str:
                return "SHA256:testfingerprint"

        conn.transport = SimpleNamespace(
            session=SimpleNamespace(get_server_host_key=lambda: _Key())
        )
        host_key = await driver.get_host_key()
        assert host_key is not None
        assert host_key.key_type == "ssh-ed25519"
        assert host_key.fingerprint == "SHA256:testfingerprint"
    finally:
        await driver.close()


def _iface_lines(names: list[str]) -> str:
    lines = []
    for name in names:
        prefix = name.rstrip("0123456789")
        iface_type = {"vlan": "vlan", "bridge": "bridge", "bond": "bonding"}.get(
            prefix, "ether"
        )
        lines.append(
            f"name={name} type={iface_type} actual-mtu=1500 l2mtu=1598 "
            "running=true disabled=false"
        )
    return "\n".join(lines)


async def test_routeros_bridge_vlan_and_bond_members_are_blocked_for_shutdown():
    from app.models.inventory import Device
    from app.safety.interface_safety import evaluate_interface_shutdown

    fake = FakeRouterOS()
    fake.interfaces_text = _iface_lines(
        [
            "ether1",
            "ether2",
            "ether3",
            "ether4",
            "ether5",
            "ether6",
            "bridge1",
            "bond1",
            "vlan10",
        ]
    )
    fake.address_text = (
        "address=10.0.0.1/24 network=10.0.0.0 interface=ether1 "
        "actual-interface=ether1 dynamic=false disabled=false"
    )
    fake.route_text = ""
    fake.bridge_port_text = "interface=ether3 bridge=bridge1 dynamic=false disabled=false"
    fake.bridge_vlan_text = (
        "vlan-ids=20 bridge=bridge1 tagged=ether2 current-tagged=ether2 "
        "untagged=ether5 current-untagged=ether5"
    )
    fake.vlan_text = (
        "name=vlan10 interface=ether5 vlan-id=10 dynamic=false disabled=false"
    )
    fake.bonding_text = "name=bond1 slaves=ether4,ether6 mode=802.3ad"
    driver, _ = _driver(fake)
    await driver.open(_target(), _secret())
    try:
        by_name = {iface.name: iface for iface in await driver.list_interfaces()}
    finally:
        await driver.close()

    assert by_name["ether1"].is_uplink is True
    assert by_name["ether3"].shutdown_block_reason == (
        "Interface is a member of bridge bridge1."
    )
    assert by_name["ether2"].shutdown_block_reason == (
        "Interface is a VLAN member of bridge bridge1."
    )
    assert by_name["ether5"].shutdown_block_reason == (
        "Interface is a VLAN member of bridge bridge1."
    )
    assert by_name["ether4"].shutdown_block_reason == (
        "Interface is a member of bond bond1."
    )
    assert by_name["ether6"].shutdown_block_reason == (
        "Interface is a member of bond bond1."
    )
    assert by_name["bridge1"].shutdown_block_reason == (
        "Interface is a bridge interface (bridge1)."
    )
    assert by_name["bond1"].shutdown_block_reason == (
        "Interface is a bond interface (bond1)."
    )
    assert by_name["vlan10"].shutdown_block_reason == (
        "Interface is a VLAN interface (vlan10)."
    )

    device = Device(
        hostname="CCR-LAB-01",
        management_ip="10.0.0.1",
        vendor="mikrotik",
        platform="routeros",
        device_type="router",
        role="edge",
    )
    for name in (
        "ether1",
        "ether2",
        "ether3",
        "ether4",
        "ether5",
        "ether6",
        "bridge1",
        "bond1",
        "vlan10",
    ):
        evaluation = evaluate_interface_shutdown(device, by_name[name])
        assert evaluation.blocked is True, name
        if name != "ether1":
            assert any(
                p["name"] == "not_topology_member" and p["status"] == "FAIL"
                for p in evaluation.prechecks
            ), name


async def test_routeros_recursive_vrf_policy_and_rule_default_routes_protect_interfaces():
    fake = FakeRouterOS()
    fake.interfaces_text = _iface_lines(["ether1", "ether2", "ether3", "ether4", "ether5"])
    fake.address_text = "\n".join(
        f"address=10.{index}.0.1/24 network=10.{index}.0.0 interface=ether{index + 1} "
        f"actual-interface=ether{index + 1} dynamic=false disabled=false"
        for index in range(5)
    )
    fake.route_text = "\n".join(
        [
            # Recursive main-table default route: gateway resolves via ether2.
            "dst-address=0.0.0.0/0 gateway=192.0.2.1 distance=1 static=true active=true",
            "dst-address=192.0.2.0/24 gateway=ether2 distance=0 connected=true active=true",
            # VRF default route.
            "dst-address=0.0.0.0/0 gateway=10.3.0.254 immediate-gw=10.3.0.254%ether4 "
            "distance=1 static=true active=true vrf-interface=vrf-blue",
            # Policy routing-table default route.
            "dst-address=0.0.0.0/0 gateway=10.2.0.254 immediate-gw=10.2.0.254%ether3 "
            "distance=1 static=true active=true routing-table=policy-wan",
            # Blackhole defaults do not protect an interface.
            "dst-address=0.0.0.0/0 gateway=blackhole blackhole=true distance=2",
        ]
    )
    fake.routing_rule_text = (
        "dst-address=0.0.0.0/0 action=lookup table=policy-wan interface=ether5 "
        "disabled=false"
    )
    driver, _ = _driver(fake)
    await driver.open(_target(host="10.0.0.1"), _secret())
    try:
        by_name = {iface.name: iface for iface in await driver.list_interfaces()}
    finally:
        await driver.close()

    assert by_name["ether1"].is_uplink is True  # management IP
    assert by_name["ether2"].is_uplink is True  # recursive gateway
    assert by_name["ether3"].is_uplink is True  # policy routing table
    assert by_name["ether4"].is_uplink is True  # VRF
    assert by_name["ether5"].is_uplink is True  # routing rule interface
    assert all(iface.shutdown_block_reason is None for iface in by_name.values())


async def test_routeros_unresolved_default_route_protects_every_interface():
    fake = FakeRouterOS()
    fake.route_text = (
        "dst-address=0.0.0.0/0 gateway=203.0.113.9 distance=1 static=true active=true"
    )
    driver, _ = _driver(fake)
    await driver.open(_target(host="10.0.0.1"), _secret())
    try:
        interfaces = await driver.list_interfaces()
    finally:
        await driver.close()
    assert interfaces
    assert all(iface.is_uplink is True for iface in interfaces)


async def test_routeros_routing_rule_command_failure_is_optional():
    fake = FakeRouterOS()
    fake.fail_commands["/routing rule print as-value"] = "bad command"
    driver, _ = _driver(fake)
    await driver.open(_target(), _secret())
    try:
        interfaces = await driver.list_interfaces()
    finally:
        await driver.close()
    assert len(interfaces) == 4


async def test_routeros_ipv6_management_and_default_route_are_protected():
    fake = FakeRouterOS()
    fake.interfaces_text = _iface_lines(["ether1", "ether2", "ether3", "ether4"])
    fake.address_text = (
        "address=10.0.0.1/24 network=10.0.0.0 interface=ether1 "
        "actual-interface=ether1 dynamic=false disabled=false"
    )
    fake.ipv6_address_text = (
        "address=2001:db8::1/64 network=2001:db8::/64 interface=ether2 "
        "actual-interface=ether2 dynamic=false disabled=false\n"
        "address=2001:db8:3::2/64 network=2001:db8:3::/64 interface=ether4 "
        "actual-interface=ether4 dynamic=false disabled=false"
    )
    fake.route_text = ""
    # Recursive IPv6 default route resolved through the connected route on ether4.
    fake.ipv6_route_text = (
        "dst-address=::/0 gateway=2001:db8:3::1 distance=1 static=true active=true\n"
        "dst-address=2001:db8:3::/64 gateway=ether4 connected=true active=true"
    )
    fake.ipv6_neighbor_text = (
        "interface=ether2 address=2001:db8::5 mac-address=AA:BB:CC:00:00:15 "
        "identity=IPV6-PEER platform=MikroTik lldp=true"
    )
    driver, _ = _driver(fake)
    await driver.open(_target(host="2001:db8::1"), _secret())
    try:
        by_name = {iface.name: iface for iface in await driver.list_interfaces()}
        routes = await driver.get_routes()
        neighbors = await driver.get_neighbors()
    finally:
        await driver.close()

    assert by_name["ether2"].is_uplink is True  # IPv6 management address
    assert by_name["ether4"].is_uplink is True  # recursive IPv6 default route
    assert by_name["ether1"].is_uplink is False
    assert by_name["ether3"].is_uplink is False
    assert any(route.network == "::" and route.prefix_length == 0 for route in routes)
    assert any(route.network == "2001:db8:3::" for route in routes)
    assert any(neighbor.neighbor_hostname == "IPV6-PEER" for neighbor in neighbors)


async def test_routeros_tunnel_and_wan_logical_interfaces_are_blocked():
    from app.models.inventory import Device
    from app.safety.interface_safety import evaluate_interface_shutdown

    fake = FakeRouterOS()
    types = {
        "wg1": "wg",
        "pppoe1": "pppoe-out",
        "lte1": "lte",
        "gre1": "gre-tunnel",
        "eoip1": "eoip",
        "vx1": "vxlan",
        "vrrp1": "vrrp",
    }
    fake.interfaces_text = "\n".join(
        f"name={name} type={iface_type} running=true disabled=false"
        for name, iface_type in types.items()
    )
    fake.address_text = ""
    fake.route_text = ""
    driver, _ = _driver(fake)
    await driver.open(_target(host="2001:db8::1"), _secret())
    try:
        by_name = {iface.name: iface for iface in await driver.list_interfaces()}
    finally:
        await driver.close()

    expected = {
        "wg1": "WireGuard",
        "pppoe1": "PPPoE client",
        "lte1": "LTE",
        "gre1": "GRE tunnel",
        "eoip1": "EoIP tunnel",
        "vx1": "VXLAN",
        "vrrp1": "VRRP",
    }
    device = Device(
        hostname="CCR-LAB-01",
        management_ip="10.0.0.1",
        vendor="mikrotik",
        platform="routeros",
        device_type="router",
        role="edge",
    )
    for name, words in expected.items():
        reason = by_name[name].shutdown_block_reason
        assert reason is not None and words in reason, (name, reason)
        assert evaluate_interface_shutdown(device, by_name[name]).blocked is True


async def test_routeros_inspection_reads_and_dhcp_ipsec_services():
    fake = FakeRouterOS()
    fake.ipv6_address_text = (
        "address=2001:db8::1/64 interface=ether1 dynamic=false disabled=false"
    )
    fake.filter_text = (
        "chain=input action=accept protocol=tcp dst-port=22 comment=\"ssh\" "
        "disabled=false dynamic=false"
    )
    fake.nat_text = (
        "chain=srcnat action=masquerade out-interface=ether1 disabled=false"
    )
    fake.lease_text = (
        "address=10.0.0.50 mac-address=AA:BB:CC:00:00:50 host-name=laptop "
        "server=dhcp1 status=bound expires-after=1d client-id=1:aa dynamic=true"
    )
    fake.bridge_host_text = (
        "mac-address=AA:BB:CC:00:00:51 bridge=bridge1 port=ether3 vlan-id=10 "
        "local=false dynamic=true"
    )
    fake.ipsec_text = (
        "state=established remote-address=198.51.100.2 local-address=10.0.0.1 "
        "side=responder rx-byte=100 tx-byte=200 uptime=1h"
    )
    fake.service_text = (
        "name=ssh port=22 address=10.0.0.0/24 disabled=false invalid=false\n"
        "name=www port=80 address= disabled=true invalid=false"
    )
    driver, _ = _driver(fake)
    await driver.open(_target(), _secret())
    try:
        addresses = await driver.list_ip_addresses()
        filters = await driver.list_firewall_filter()
        nats = await driver.list_firewall_nat()
        leases = await driver.get_dhcp_bindings()
        hosts = await driver.list_bridge_hosts()
        tunnels = await driver.get_ipsec_tunnels()
        services = await driver.list_services()
    finally:
        await driver.close()

    assert {row["family"] for row in addresses} == {"ipv4", "ipv6"}
    assert addresses[-1]["address"] == "2001:db8::1/64"
    assert filters[0]["chain"] == "input"
    assert filters[0]["dst_port"] == "22"
    assert nats[0]["action"] == "masquerade"
    assert leases[0]["ip_address"] == "10.0.0.50"
    assert leases[0]["binding_type"] == "dynamic"
    assert hosts[0]["vlan_id"] == 10
    assert tunnels[0]["remote_gateway"] == "198.51.100.2"
    assert tunnels[0]["status"] == "established"
    assert services[0]["name"] == "ssh"
    assert services[1]["disabled"] is True


async def test_routeros_interface_errors_skip_topology_and_monitor_reads():
    driver, conn = _driver()
    await driver.open(_target(), _secret())
    try:
        errors = await driver.get_interface_errors()
    finally:
        await driver.close()
    assert errors
    assert conn.commands == [
        "/interface print stats as-value",
        "/interface print as-value",
    ]


async def test_routeros_cli_show_uses_fixed_read_only_allow_list():
    driver, conn = _driver()
    await driver.open(_target(), _secret())
    try:
        assert "version=7.16.1" in await driver.run_show("/system resource print")
        for command in (
            '/interface set "ether1" disabled=yes',
            "/system reboot",
            "/export show-sensitive",
            "/interface print; /system reboot",
            "/interface print | tee flash:out.txt",
        ):
            with pytest.raises(NetcomplyError) as exc:
                await driver.run_show(command)
            assert exc.value.code == ErrorCode.COMMAND_REJECTED, command
    finally:
        await driver.close()
    assert conn.commands == ["/system resource print"]
