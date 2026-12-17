"""Unit tests for Cisco NX-OS & ASA drivers and platform-aware cli.show policy."""

# ruff: noqa: E501 - sample CLI device fixture lines preserve vendor output width

from __future__ import annotations

from dataclasses import dataclass

import pytest

from app.capabilities.cli_policy import validate_diagnostic_command, validate_show_command
from app.core.errors import NetcomplyError
from app.devices import registry
from app.devices.cisco_asa.driver import CiscoASADriver
from app.devices.cisco_nxos.driver import CiscoNXOSDriver
from app.models.inventory import Device


@dataclass
class _FakeResp:
    result: str
    failed: bool = False


class _FakeConn:
    def __init__(self, responses: dict[str, str]) -> None:
        self.responses = responses
        self.sent: list[str] = []
        self.configs: list[list[str]] = []

    async def send_command(self, cmd: str) -> _FakeResp:
        self.sent.append(cmd)
        if cmd in self.responses:
            return _FakeResp(result=self.responses[cmd])
        return _FakeResp(result="", failed=True)

    async def send_configs(self, cmds: list[str], **_kwargs) -> _FakeResp:
        self.configs.append(cmds)
        return _FakeResp(result="ok")


_NXOS_VERSION = """Cisco Nexus Operating System (NX-OS) Software
Software
  BIOS: version 05.45
  NXOS: version 10.2(3)
Hardware
  cisco Nexus9000 C93180YC-FX Chassis
  Processor Board ID FDO24110XYZ
  Device name: N9K-CORE-01
Kernel uptime is 14 day(s), 3 hour(s), 22 minute(s), 10 second(s)
"""

_NXOS_IF_STATUS = """--------------------------------------------------------------------------------
Port          Name               Status    Vlan      Duplex  Speed   Type
--------------------------------------------------------------------------------
Eth1/1        Uplink-Core        connected trunk     full    10G     SFP-H10GB-CU3M
Eth1/2        App-Server         disabled  120       auto    auto    1000base-T
"""

_NXOS_IF_DETAIL = """Ethernet1/1 is up
admin state is up, Dedicated Interface
  Hardware: 100/1000/10000 Ethernet, address: 0011.2233.4455 (bia 0011.2233.4455)
  Description: Uplink-Core
  MTU 1500 bytes, BW 10000000 Kbit, DLY 10 usec
  full-duplex, 10 Gb/s
    0 runts  0 giants  0 CRC/FCS  0 no buffer
    0 input error  0 short frame  0 overrun   0 underrun  0 ignored
    0 output error  0 collision  0 deferred  0 late collision
Ethernet1/2 is down (Administratively down)
admin state is down, Dedicated Interface
  Description: App-Server
    0 runts  0 giants  3 CRC/FCS  0 no buffer
    5 input error  0 short frame  0 overrun   0 underrun  0 ignored
    2 output error  0 collision  0 deferred  0 late collision
"""

_NXOS_ARP = """Address          Age       MAC Address     Interface
10.10.20.5       00:02:11  aabb.ccdd.ee01  Vlan20
"""

_NXOS_VLAN = """VLAN Name                             Status    Ports
---- -------------------------------- --------- -------------------------------
120  SERVERS                          active    Eth1/1, Eth1/2
"""


@pytest.mark.asyncio
async def test_nxos_driver_reads_writes_and_registry():
    conn = _FakeConn(
        {
            "show version": _NXOS_VERSION,
            "show interface status": _NXOS_IF_STATUS,
            "show interface": _NXOS_IF_DETAIL,
            "show ip arp": _NXOS_ARP,
            "show vlan": _NXOS_VLAN,
            "copy running-config startup-config": "[########################################] 100%",
        }
    )
    driver = CiscoNXOSDriver(conn=conn)
    facts = await driver.get_facts()
    assert facts.hostname == "N9K-CORE-01"
    assert facts.platform == "nxos"
    assert facts.os_version == "10.2(3)"
    assert facts.serial_number == "FDO24110XYZ"

    ifaces = await driver.list_interfaces()
    assert [i.short_name for i in ifaces] == ["Et1/1", "Et1/2"]
    assert ifaces[0].mode == "trunk"
    assert ifaces[1].admin_status == "down"

    arp = await driver.list_arp("10.10.20.5")
    assert len(arp) == 1
    assert arp[0].mac_address == "aabb.ccdd.ee01"

    vlans = await driver.list_vlans()
    assert vlans[0].vlan_id == 120

    await driver.set_interface_vlan("Et1/2", 120)
    await driver.save_config()
    assert any("switchport access vlan 120" in " ".join(c) for c in conn.configs)

    created = registry.create(
        Device(hostname="n9k", management_ip="192.0.2.60", vendor="cisco", platform="nxos")
    )
    assert isinstance(created, CiscoNXOSDriver)


_ASA_VERSION = """Cisco Adaptive Security Appliance Software Version 9.16(4)
Device Manager Version 7.16(1)

Compiled on Wed 18-Jan-23 12:00 PST by builders
System image file is "disk0:/asa916-4-smp-k8.bin"

ASA-FW-01 up 12 days 4 hours

Hardware:   ASA5525, 8192 MB RAM, CPU Lynnfield 2400 MHz, 1 CPU (4 cores)
Serial Number: FCH19127XYZ
"""

_ASA_IF_BRIEF = """Interface                  IP-Address      OK? Method Status                Protocol
GigabitEthernet0/0         203.0.113.10    YES manual up                    up
GigabitEthernet0/1         10.10.0.1       YES manual administratively down down
"""

_ASA_IF_DETAIL = """Interface GigabitEthernet0/0 "outside", is up, line protocol is up
  Hardware is i82599_SFP, BW 1000 Mbps, DLY 10 usec
  Description: ISP-Primary
Interface GigabitEthernet0/1 "inside", is administratively down, line protocol is down
  Description: Reserved
"""

_ASA_ARP = """        outside 203.0.113.1 0011.2233.4401 12
        inside 10.10.0.25 0011.2233.4402 45
"""

_ASA_FAILOVER = """Failover On
Failover unit Primary
Failover LAN Interface: failover_link GigabitEthernet0/7 (up)
Last Failover at: 01:12:00 UTC Nov 12 2026
        This host: Primary - Active
        Other host: Secondary - Standby Ready
"""


@pytest.mark.asyncio
async def test_asa_driver_reads_and_registry():
    conn = _FakeConn(
        {
            "show version": _ASA_VERSION,
            "show interface ip brief": _ASA_IF_BRIEF,
            "show interface": _ASA_IF_DETAIL,
            "show arp": _ASA_ARP,
            "show failover": _ASA_FAILOVER,
            "show cpu usage": "CPU utilization for 5 seconds = 12%; 1 minute: 15%; 5 minutes: 14%",
            "show memory": "Used memory: 1000000 bytes (12%)\nFree memory: 7000000 bytes (88%)\nTotal memory: 8000000 bytes",
            "write memory": "[OK]",
        }
    )
    driver = CiscoASADriver(conn=conn)
    facts = await driver.get_facts()
    assert facts.hostname == "ASA-FW-01"
    assert facts.platform == "asa"
    assert facts.serial_number == "FCH19127XYZ"

    ifaces = await driver.list_interfaces()
    assert len(ifaces) == 2
    assert ifaces[0].oper_status == "up"
    assert ifaces[1].admin_status == "down"

    arp = await driver.list_arp("203.0.113.1")
    assert len(arp) == 1
    assert arp[0].interface == "outside"

    ha = await driver.get_ha_status()
    assert ha["mode"] == "failover"
    assert ha["sync_status"] == "in-sync"

    res = await driver.get_resources()
    assert res.cpu_5_sec_pct == 12
    assert res.memory_used_bytes == 1000000

    await driver.shutdown_interface("Gi0/0")
    await driver.save_config()

    created = registry.create(
        Device(hostname="asa", management_ip="192.0.2.61", vendor="cisco", platform="asa")
    )
    assert isinstance(created, CiscoASADriver)


def test_platform_aware_cli_policy():
    # NX-OS commands allowed on nxos, denied on iosxe/asa
    assert validate_show_command("show vpc brief", platform="nxos") == "show vpc brief"
    with pytest.raises(NetcomplyError):
        validate_show_command("show vpc brief", platform="iosxe")

    # ASA commands allowed on asa, denied on iosxe
    assert validate_show_command("show failover", platform="asa") == "show failover"
    with pytest.raises(NetcomplyError):
        validate_show_command("show failover", platform="iosxe")

    # Chaining / config mode still rejected on every platform
    with pytest.raises(NetcomplyError):
        validate_diagnostic_command("configure terminal", platform="nxos")
