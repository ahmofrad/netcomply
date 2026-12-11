"""Fake driver for development and tests. Never talks to a network.

Enabled per-device by setting platform to 'fake'. Lets the full stack run
end-to-end without lab hardware (TESTING.md §29). Serves a deterministic
48-port switch interface table so list/filter/get behavior is testable.
"""

from __future__ import annotations

from typing import Any

from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import DeviceFacts, HostKeyInfo, InterfaceState
from app.devices.base.names import expand_interface_name, interfaces_equal, shorten_interface_name


def _build_interfaces() -> list[InterfaceState]:
    interfaces: list[InterfaceState] = []
    for i in range(1, 49):
        short = f"Gi1/0/{i}"
        down = i in {15, 23, 31} or i == 3
        admin_down = i in {3, 22}  # Gi1/0/22 starts err-disabled (admin down)
        interfaces.append(
            InterfaceState(
                name=expand_interface_name(short),
                short_name=short,
                description={15: "User desk", 31: "Printer", 3: "Legacy port"}.get(i),
                admin_status="down" if admin_down else "up",
                oper_status="down" if down else "up",
                mode="trunk" if i == 48 else "access",
                access_vlan=None if i == 48 else 100,
                native_vlan=1 if i == 48 else None,
                speed_mbps=1000,
                duplex="full",
                is_uplink=i == 48,
            )
        )
    return interfaces


# Process-wide device state, keyed by hostname. Lets writes persist across
# connections so planning/pre-check/verify see realistic state transitions.
_STATE_STORE: dict[str, dict[str, InterfaceState]] = {}
_VLANS: dict[str, dict[int, str]] = {}
_RELOADS: dict[str, int] = {}
_SERVICES: dict[str, dict[str, object]] = {}
_PORTSEC: dict[str, dict[str, object]] = {}
_SPAN: dict[str, dict[int, dict[str, object]]] = {}
# Extra per-interface config lines not carried by InterfaceState (voice vlan,
# portfast, storm control) — mirrors get_interface_config on the real driver.
_IFACE_CONFIG: dict[str, dict[str, list[str]]] = {}
_BANNER: dict[str, str] = {}


def _vlans_for(hostname: str) -> dict[int, str]:
    if hostname not in _VLANS:
        _VLANS[hostname] = {1: "default", 100: "DATA", 120: "VOICE"}
    return _VLANS[hostname]


class FakeDriver:
    platform = "fake"

    SUPPORTED = {
        "device.get_facts",
        "device.get_config",
        "device.get_users",
        "interface.list",
        "interface.get",
        "interface.errors",
        "interface.err_disabled",
        "interface.get_power",
        "config.backup",
        "config.diff",
        "cli.show",
        "cli.diagnostic",
        "interface.summary",
        "system.get_clock",
        "interface.shutdown",
        "interface.no_shutdown",
        "interface.set_description",
        "neighbor.list",
        "vlan.list",
        "mac.list",
        "arp.list",
        "spanningtree.list",
        "system.get_resources",
        "system.get_environment",
        "system.get_logs",
        "system.get_inventory",
        "stack.list",
        "routing.get_routes",
        "routing.get_neighbors",
        "dhcp.get_bindings",
        "redundancy.list",
        "ntp.get",
        "dns.get",
        "syslog.get_servers",
        "snmp.get_community",
        "port_security.list",
        "qos.list",
        "ntp.set_servers",
        "dns.set_servers",
        "syslog.set_servers",
        "snmp.set_community",
        "interface.errdisable_recovery",
        "port_security.set_max",
        "security.get_aaa",
        "span.list",
        "dot1x.list",
        "interface.get_transceiver",
        "port_security.set",
        "interface.set_speed_duplex",
        "interface.clear_counters",
        "span.add",
        "span.remove",
        "vtp.get",
        "etherchannel.list",
        "interface.set_voice_vlan",
        "interface.set_mode",
        "spanningtree.portfast",
        "storm_control.set",
        "banner.set",
        "acl.list",
        "vrf.list",
        "license.get",
        "interface.set_trunk_vlans",
        "cdp.set",
        "lldp.set",
    }

    def __init__(self) -> None:
        self._target: ConnectionTarget | None = None
        self._interfaces: dict[str, InterfaceState] | None = None  # view of the store

    def supported_capabilities(self) -> set[str]:
        return set(self.SUPPORTED)

    async def open(self, target: ConnectionTarget, secret: Any) -> None:
        from app.core.errors import AuthenticationFailedError

        # Test hook: hostnames ending in -FAIL simulate an unreachable device.
        if target.hostname.upper().endswith("-FAIL"):
            raise AuthenticationFailedError(
                "Authentication failed for the selected device.",
                details={"device_id": target.device_id},
            )
        self._target = target
        if target.hostname not in _STATE_STORE:
            _STATE_STORE[target.hostname] = {i.name: i for i in _build_interfaces()}
        self._interfaces = _STATE_STORE[target.hostname]

    async def close(self) -> None:
        self._target = None
        self._interfaces = None

    async def get_facts(self) -> DeviceFacts:
        assert self._target is not None
        return DeviceFacts(
            hostname=self._target.hostname,
            vendor="fake",
            platform="fake",
            model="FAKE-9000",
            serial_number="FAKE123456",
            os_version="0.1",
            uptime_seconds=86400,
        )

    async def get_host_key(self) -> HostKeyInfo | None:
        return HostKeyInfo(key_type="ssh-ed25519", fingerprint="SHA256:fakefingerprint0001")

    def _state(self) -> list[InterfaceState]:
        if self._interfaces is not None:
            return list(self._interfaces.values())
        return _build_interfaces()

    def _state_map(self) -> dict[str, InterfaceState]:
        if self._interfaces is not None:
            return dict(self._interfaces)
        return {i.name: i for i in _build_interfaces()}

    async def list_interfaces(self, filters: dict[str, Any] | None = None) -> list[InterfaceState]:
        interfaces = self._state()
        if not filters:
            return interfaces
        out = interfaces
        if filters.get("oper_status"):
            out = [i for i in out if i.oper_status == filters["oper_status"]]
        if filters.get("admin_status"):
            out = [i for i in out if i.admin_status == filters["admin_status"]]
        if filters.get("mode"):
            out = [i for i in out if i.mode == filters["mode"]]
        if filters.get("vlan"):
            out = [i for i in out if i.access_vlan == filters["vlan"]]
        if filters.get("name_pattern"):
            pattern = filters["name_pattern"].lower()
            out = [i for i in out if pattern in i.name.lower()]
        return out

    async def get_interface(self, name: str) -> InterfaceState | None:
        for iface in self._state():
            if interfaces_equal(iface.name, name):
                return iface
        return None

    async def shutdown_interface(self, name: str) -> None:
        iface = await self.get_interface(name)
        if iface is not None and self._interfaces is not None:
            self._interfaces[iface.name] = iface.model_copy(
                update={"admin_status": "down", "oper_status": "down"}
            )

    async def no_shutdown_interface(self, name: str) -> None:
        iface = await self.get_interface(name)
        if iface is not None and self._interfaces is not None:
            self._interfaces[iface.name] = iface.model_copy(update={"admin_status": "up"})

    async def set_interface_description(self, name: str, description: str) -> None:
        iface = await self.get_interface(name)
        if iface is not None and self._interfaces is not None:
            self._interfaces[iface.name] = iface.model_copy(update={"description": description})

    async def set_interface_vlan(self, name: str, vlan_id: int) -> None:
        iface = await self.get_interface(name)
        if iface is not None and self._interfaces is not None:
            self._interfaces[iface.name] = iface.model_copy(update={"access_vlan": vlan_id})
            if self._target is not None:
                vlans = _vlans_for(self._target.hostname)
                if vlan_id not in vlans:
                    vlans[vlan_id] = f"VLAN{vlan_id}"

    async def create_vlan(self, vlan_id: int, name: str) -> None:
        if self._target is not None:
            _vlans_for(self._target.hostname)[vlan_id] = name

    async def delete_vlan(self, vlan_id: int) -> None:
        if self._target is not None:
            _vlans_for(self._target.hostname).pop(vlan_id, None)

    async def save_config(self) -> None:
        return None

    async def reload_device(self, in_minutes: int) -> None:
        if self._target is not None:
            _RELOADS[self._target.hostname] = in_minutes

    async def get_users(self):
        from app.devices.cisco_ios.users import LocalUser

        return [
            LocalUser(username="netcomply", privilege=15, secret_type="9"),  # noqa: S106 (algorithm label)  # nosec B106
            LocalUser(username="readonly", privilege=1, secret_type=None),
        ]

    async def get_interface_errors(self):
        from app.devices.base.models import InterfaceErrors

        base = {
            "admin_status": "up",
            "oper_status": "up",
        }
        return [
            InterfaceErrors(
                name="GigabitEthernet1/0/15",
                short_name="Gi1/0/15",
                description="User desk",
                input_errors=1204,
                crc_errors=1180,
                output_errors=12,
                **base,
            ),
            InterfaceErrors(
                name="GigabitEthernet1/0/23",
                short_name="Gi1/0/23",
                description=None,
                input_errors=40,
                crc_errors=2,
                output_errors=0,
                **base,
            ),
            InterfaceErrors(
                name="GigabitEthernet1/0/1",
                short_name="Gi1/0/1",
                description="AP-FLOOR2-01",
                input_errors=0,
                crc_errors=0,
                output_errors=0,
                **base,
            ),
        ]

    # Wave 1 reads — deterministic canned data for development/tests.

    async def get_neighbors(self):
        from app.devices.base.models import Neighbor

        hostname = self._target.hostname if self._target else "SW-FAKE"
        # Deterministic peer map so tests can form real links: every fake
        # switch sees SW-CORE-01; SW-CORE-01 sees SW-ACCESS-01.
        if hostname.upper() == "SW-CORE-01":
            peer, peer_ip = "SW-ACCESS-01", "10.10.1.11"
        else:
            peer, peer_ip = "SW-CORE-01", "10.10.0.2"
        return [
            Neighbor(
                local_interface="Te1/1/1",
                neighbor_hostname=peer,
                neighbor_interface="TenGigabitEthernet1/0/1",
                neighbor_ip=peer_ip,
                platform="cisco FAKE-9000",
                capabilities="Switch",
                protocol="cdp",
            ),
            Neighbor(
                local_interface="Gi1/0/47",
                neighbor_hostname="AP-FLOOR2-01",
                neighbor_interface="GigabitEthernet0",
                neighbor_ip="10.10.5.11",
                platform="cisco AIR-AP3802I",
                capabilities="Trans-Bridge",
                protocol="lldp",
            ),
        ]

    async def list_vlans(self):
        from app.devices.base.models import Vlan

        hostname = self._target.hostname if self._target else "SW-FAKE"
        vlans = _vlans_for(hostname)
        return [
            Vlan(vlan_id=v, name=vlans[v], status="active", interfaces=[]) for v in sorted(vlans)
        ]

    async def list_mac_table(self, mac_address=None, vlan=None, interface=None):
        from app.devices.base.models import MacEntry

        rows = [
            MacEntry(
                mac_address="84b8.02aa.bb01", vlan_id=100, entry_type="dynamic", port="Gi1/0/1"
            ),
            MacEntry(
                mac_address="84b8.02aa.bb15", vlan_id=100, entry_type="dynamic", port="Gi1/0/15"
            ),
        ]
        if mac_address:
            rows = [r for r in rows if mac_address.lower() in r.mac_address.lower()]
        if vlan is not None:
            rows = [r for r in rows if r.vlan_id == vlan]
        if interface:
            rows = [r for r in rows if r.port == interface]
        return rows

    async def list_arp(self, ip_address=None):
        from app.devices.base.models import ArpEntry

        rows = [
            ArpEntry(
                ip_address="10.10.1.21",
                mac_address="84b8.02aa.bb01",
                age_minutes=12,
                interface="Vlan100",
            ),
        ]
        if ip_address:
            rows = [r for r in rows if r.ip_address == ip_address]
        return rows

    async def list_spanning_tree(self):
        from app.devices.base.models import SpanningTreePort

        return [
            SpanningTreePort(vlan_id=100, interface="Gi1/0/47", role="Desg", status="FWD", cost=4),
            SpanningTreePort(vlan_id=100, interface="Gi1/0/48", role="Back", status="BLK", cost=4),
        ]

    async def get_resources(self):
        from app.devices.base.models import SystemResources

        return SystemResources(
            cpu_5_sec_pct=24,
            cpu_1_min_pct=27,
            cpu_5_min_pct=21,
            memory_total_bytes=1836576768,
            memory_used_bytes=412345678,
            memory_free_bytes=1424231090,
        )

    async def get_environment(self):
        from app.devices.base.models import EnvironmentStatus

        return EnvironmentStatus(
            power_supplies=[
                {"module": "1A", "pid": "PWR-C6-600WAC", "status": "OK", "watts": "600"}
            ],
            inlet_temperature_c=32,
            inlet_state="GREEN",
            hotspot_temperature_c=41,
            hotspot_state="GREEN",
        )

    async def get_logs(self, count=50, severity=None):
        from app.devices.base.models import LogEntry

        entries = [
            LogEntry(
                timestamp="Sep 24 06:12:41.123",
                facility="LINK",
                severity="3",
                mnemonic="UPDOWN",
                message="Interface GigabitEthernet1/0/15, changed state to down",
            )
        ]
        return entries[-count:]

    async def get_inventory(self):
        from app.devices.base.models import InventoryItem

        return [
            InventoryItem(
                name="cisco FAKE-9000",
                description="Fake switch",
                pid="FAKE-9000",
                vid="V01",
                serial_number="FAKE123456",
            )
        ]

    async def list_stack(self):
        from app.devices.base.models import StackMember

        return [
            StackMember(
                switch_number=1,
                role="Active",
                mac_address="84b8.02aa.bb00",
                priority=15,
                state="Ready",
            )
        ]

    async def get_err_disabled(self):
        from app.devices.base.models import ErrDisabledInterface

        return [
            ErrDisabledInterface(interface="Gi1/0/22", name=None, reason="link-flap"),
        ]

    async def get_power_inline(self):
        from app.devices.base.models import PowerInterface

        return [
            PowerInterface(
                interface="Gi1/0/1",
                admin_status="auto",
                operational_status="on",
                power_watts=15.4,
                device="AIR-AP3802I-A-K9",
                max_watts=30.0,
            ),
        ]

    async def get_interface_health(self):
        from app.devices.base.models import InterfaceErrors, InterfaceHealthRow

        # Join interface state with the canned error counters from
        # get_interface_errors so the summary view mirrors the real driver's
        # status+errors merge.
        errors_by_name: dict[str, InterfaceErrors] = {}
        for err in await self.get_interface_errors():
            errors_by_name[err.name] = err

        rows: list[InterfaceHealthRow] = []
        for name, iface in sorted(self._state_map().items()):
            err = errors_by_name.get(name)
            rows.append(
                InterfaceHealthRow(
                    name=name,
                    short_name=iface.short_name,
                    description=iface.description,
                    admin_status=iface.admin_status,
                    oper_status=iface.oper_status,
                    mode=iface.mode,
                    access_vlan=iface.access_vlan,
                    input_errors=err.input_errors if err else (iface.input_errors or 0),
                    output_errors=err.output_errors if err else (iface.output_errors or 0),
                    crc_errors=err.crc_errors if err else (iface.crc_errors or 0),
                    is_uplink=iface.is_uplink,
                )
            )
        rows.sort(key=lambda r: r.input_errors + r.output_errors + r.crc_errors, reverse=True)
        return rows

    async def get_clock_status(self):
        from app.devices.base.models import ClockStatus

        return ClockStatus(
            time="14:05:11.123 UTC Mon Nov 24 2026",
            timezone="UTC",
            utc_offset="+00:00",
            time_source="NTP",
            ntp_synced=True,
            summer_time=None,
        )

    async def get_routes(self):
        from app.devices.base.models import Route

        return [
            Route(
                network="0.0.0.0",  # noqa: S104 (route prefix, not a bind)  # nosec B104
                prefix_length=0,
                protocol="static",
                distance=1,
                metric=0,
                nexthop_ip="10.10.0.1",
                nexthop_if=None,
                uptime=None,
            ),
            Route(
                network="10.10.1.0",
                prefix_length=24,
                protocol="connected",
                distance=0,
                metric=0,
                nexthop_ip=None,
                nexthop_if="Vlan101",
                uptime=None,
            ),
        ]

    async def get_routing_neighbors(self, protocol="ospf"):
        from app.devices.base.models import RoutingNeighbor

        return [
            RoutingNeighbor(
                protocol=protocol, neighbor="10.10.0.2", state="FULL/DR", interface="Vlan100"
            ),
        ]

    async def get_dhcp_bindings(self):
        from app.devices.base.models import DhcpBinding

        return [
            DhcpBinding(
                ip_address="10.10.1.50",
                client_id="0184.b802.aabb.01",
                lease_expiration="Sep 25 2026 06:30 AM",
                binding_type="Automatic",
                state="Active",
            ),
        ]

    async def get_redundancy(self):
        from app.devices.base.models import RedundancyGroup

        return [
            RedundancyGroup(
                interface="Vlan100",
                group="1",
                protocol="hsrp",
                state="Active",
                virtual_ip="10.10.1.1",
                active_router="local",
                standby_router="10.10.1.2",
            ),
        ]

    async def get_config_diff(self):
        return {"changed_lines": 0, "has_unsaved_changes": False, "sample": []}

    # Wave 3: services + port security.

    async def get_network_services(self):
        from app.devices.cisco_ios.services import NetworkServices

        return NetworkServices(
            ntp_servers=("10.10.0.5",),
            dns_servers=("10.10.0.10", "10.10.0.11"),
            syslog_servers=("10.10.0.20",),
            snmp_communities=({"community": "[REDACTED]", "access": "RO", "length": "8"},),
        )

    async def get_port_security(self):
        from app.devices.cisco_ios.services import PortSecurityEntry

        hostname = self._target.hostname if self._target else "SW-FAKE"
        override = _PORTSEC.get(hostname) or {}
        if override.get("enabled") is False:
            return []
        return [
            PortSecurityEntry(
                interface=str(override.get("interface", "Gi1/0/15")),
                port_status="Secure-up",
                violation_mode=str(override.get("violation", "Shutdown")),
                maximum=int(override.get("maximum", 1)),
                current_count=1,
                last_source="84b8.02aa.bb15:100",
                violation_count=0,
            )
        ]

    # Wave 4 reads.

    async def get_port_security_interface(self, name: str):

        entries = await self.get_port_security()
        short = shorten_interface_name(name).lower()
        return next((e for e in entries if e.interface.lower() == short), None)

    async def get_aaa_config(self):
        from app.devices.cisco_ios.services import AaaConfig

        return AaaConfig(
            aaa_new_model=True,
            tacacs_servers=(
                {"name": "tacacs-primary", "address": "10.10.0.30", "key_configured": True},
            ),
            radius_servers=(
                {"name": "radius-primary", "address": "10.10.0.31", "key_configured": True},
            ),
        )

    async def get_span_sessions(self):
        from app.devices.cisco_ios.services import SpanSession

        hostname = self._target.hostname if self._target else "SW-FAKE"
        sessions = _SPAN.get(hostname, {})
        return [
            SpanSession(
                session_id=session_id,
                session_type="Local Session",
                source_interfaces=tuple(data.get("sources", ())),
                destination_interface=data.get("destination"),
            )
            for session_id, data in sorted(sessions.items())
        ]

    async def get_dot1x_sessions(self):
        from app.devices.cisco_ios.services import Dot1xSession

        return [
            Dot1xSession(
                interface="Gi1/0/15",
                mac_address="84b8.02aa.bb15",
                method="dot1x",
                domain="DATA",
                status="Authz Success",
                session_id="3D0A0001",
            ),
        ]

    async def get_transceivers(self):
        from app.devices.cisco_ios.services import TransceiverInfo

        return [
            TransceiverInfo(
                interface="Te1/1/1",
                temperature_c=36.4,
                voltage_v=3.29,
                current_ma=6.1,
                tx_power_dbm=-2.1,
                rx_power_dbm=-3.0,
            ),
            TransceiverInfo(
                interface="Te1/1/2",
                temperature_c=37.1,
                voltage_v=3.30,
                current_ma=6.2,
                tx_power_dbm=-1.9,
                rx_power_dbm=-2.8,
            ),
        ]

    # Wave 4 writes.

    async def set_port_security(
        self,
        name: str,
        enabled: bool,
        maximum: int | None = None,
        violation: str | None = None,
    ) -> None:
        if self._target is not None:
            from app.devices.base.names import shorten_interface_name

            if not enabled:
                _PORTSEC[self._target.hostname] = {"enabled": False}
                return
            _PORTSEC[self._target.hostname] = {
                "enabled": True,
                "interface": shorten_interface_name(name),
                "maximum": maximum if maximum is not None else 1,
                "violation": (violation or "shutdown").capitalize(),
            }

    async def set_speed_duplex(
        self, name: str, speed: str | None = None, duplex: str | None = None
    ) -> None:
        iface = await self.get_interface(name)
        if iface is not None and self._interfaces is not None:
            update: dict[str, Any] = {}
            # 'auto' is not observable in normalized state; only concrete
            # values are reflected (matches verification semantics).
            if speed and speed != "auto":
                update["speed_mbps"] = int(speed)
            if duplex and duplex != "auto":
                update["duplex"] = duplex
            if update:
                self._interfaces[iface.name] = iface.model_copy(update=update)

    async def clear_interface_counters(self, name: str) -> None:
        return None  # counters are not modeled in fake state

    async def add_span_session(
        self, session: int, source_interfaces: list[str], destination_interface: str
    ) -> None:
        if self._target is not None:
            from app.devices.base.names import shorten_interface_name

            _SPAN.setdefault(self._target.hostname, {})[session] = {
                "sources": tuple(shorten_interface_name(s) for s in source_interfaces),
                "destination": shorten_interface_name(destination_interface),
            }

    async def remove_span_session(self, session: int) -> None:
        if self._target is not None:
            _SPAN.get(self._target.hostname, {}).pop(session, None)

    # Wave 5.

    async def get_vtp_status(self):
        return {
            "version": "1",
            "domain": "FAKE",
            "mode": "Transparent",
            "revision_number": "3",
            "existing_vlan_count": "3",
        }

    async def list_etherchannels(self):
        return [
            {
                "group": "1",
                "bundle": "Po1",
                "status": "SU",
                "protocol": "LACP",
                "members": [
                    {"interface": "Gi1/0/47", "status": "P"},
                    {"interface": "Gi1/0/48", "status": "P"},
                ],
            }
        ]

    def _iface_config_store(self) -> dict[str, list[str]]:
        assert self._target is not None
        return _IFACE_CONFIG.setdefault(self._target.hostname, {})

    async def get_interface_config(self, name: str) -> list[str]:
        if self._target is None:
            return []

        return list(self._iface_config_store().get(shorten_interface_name(name), []))

    def _set_iface_config_line(self, name: str, prefix: str, line: str | None) -> None:
        """Replace any line starting with prefix; line=None removes it."""

        store = self._iface_config_store()
        short = shorten_interface_name(name)
        lines = [existing for existing in store.get(short, []) if not existing.startswith(prefix)]
        if line is not None:
            lines.append(line)
        store[short] = lines

    async def set_voice_vlan(self, name: str, vlan_id: int | None) -> None:
        if self._target is not None:
            self._set_iface_config_line(
                name,
                "switchport voice vlan",
                f"switchport voice vlan {vlan_id}" if vlan_id is not None else None,
            )

    async def set_interface_mode(self, name: str, mode: str) -> None:
        iface = await self.get_interface(name)
        if iface is not None and self._interfaces is not None:
            self._interfaces[iface.name] = iface.model_copy(update={"mode": mode})

    async def set_portfast(self, name: str, enabled: bool) -> None:
        if self._target is not None:
            self._set_iface_config_line(
                name, "spanning-tree portfast", "spanning-tree portfast" if enabled else None
            )

    async def set_storm_control(self, name: str, broadcast: str | None) -> None:
        if self._target is not None:
            self._set_iface_config_line(
                name,
                "storm-control broadcast",
                f"storm-control broadcast level {broadcast}" if broadcast is not None else None,
            )

    async def set_banner_motd(self, text: str) -> None:
        if self._target is not None:
            _BANNER[self._target.hostname] = text

    async def get_banner_motd(self) -> str | None:
        if self._target is None:
            return None
        return _BANNER.get(self._target.hostname)

    # Wave 6.

    async def get_acls(self, name: str | None = None):
        from app.devices.cisco_ios.compliance import Acl, AclEntry

        acls = [
            Acl(
                name="BLOCK-GUEST",
                acl_type="Extended",
                entries=(
                    AclEntry(
                        line=10,
                        action="deny",
                        protocol="ip",
                        source="10.20.0.0 0.0.255.255",
                        destination="any",
                        log=False,
                        matches=42,
                    ),
                    AclEntry(
                        line=20,
                        action="permit",
                        protocol="ip",
                        source="any",
                        destination="any",
                        log=False,
                        matches=1234,
                    ),
                ),
            )
        ]
        return [a for a in acls if name is None or a.name == name]

    async def list_vrfs(self):
        from app.devices.cisco_ios.compliance import Vrf

        return [
            Vrf(
                name="Mgmt-vrf",
                default_rd="<not set>",
                protocols="ipv4,ipv6",
                interfaces=("Gi0/0",),
            )
        ]

    async def get_license_status(self):
        from app.devices.cisco_ios.compliance import LicenseStatus

        return LicenseStatus(
            smart_licensing_enabled=True,
            registration_status="REGISTERED",
            authorization_status="AUTHORIZED",
            smart_account="Example Corp",
            virtual_account="Network",
            transport_type="Smart",
        )

    async def get_trunk_allowed_vlans(self, name: str) -> set[int] | None:
        from app.devices.cisco_ios.compliance import expand_vlan_spec

        for line in await self.get_interface_config(name):
            if line.startswith("switchport trunk allowed vlan"):
                return expand_vlan_spec(line.removeprefix("switchport trunk allowed vlan").strip())
        return None

    async def set_trunk_allowed_vlans(self, name: str, vlans: list[int]) -> None:
        if self._target is not None:
            spec = ",".join(str(v) for v in sorted(set(vlans)))
            self._set_iface_config_line(
                name, "switchport trunk allowed vlan", f"switchport trunk allowed vlan {spec}"
            )

    async def set_cdp(self, name: str, enabled: bool) -> None:
        if self._target is not None:
            self._set_iface_config_line(name, "no cdp enable", None if enabled else "no cdp enable")

    async def set_lldp(self, name: str, enabled: bool) -> None:
        if self._target is not None:
            self._set_iface_config_line(
                name, "no lldp transmit", None if enabled else "no lldp transmit"
            )
            self._set_iface_config_line(
                name, "no lldp receive", None if enabled else "no lldp receive"
            )

    async def get_qos_policies(self):
        return [{"class_map": "class-default", "match": "any"}]

    async def set_ntp_servers(self, servers: list[str]) -> None:
        if self._target is not None:
            _SERVICES[self._target.hostname] = {
                **_SERVICES.get(self._target.hostname, {}),
                "ntp": servers,
            }

    async def set_dns_servers(self, servers: list[str]) -> None:
        if self._target is not None:
            _SERVICES[self._target.hostname] = {
                **_SERVICES.get(self._target.hostname, {}),
                "dns": servers,
            }

    async def set_syslog_servers(self, servers: list[str]) -> None:
        if self._target is not None:
            _SERVICES[self._target.hostname] = {
                **_SERVICES.get(self._target.hostname, {}),
                "syslog": servers,
            }

    async def set_snmp_community(self, community: str, access: str) -> None:
        if self._target is not None:
            _SERVICES[self._target.hostname] = {
                **_SERVICES.get(self._target.hostname, {}),
                "snmp": f"{community}:{access}",
            }

    async def errdisable_recovery(self, name: str) -> None:
        await self.shutdown_interface(name)
        await self.no_shutdown_interface(name)

    async def set_port_security_max(self, name: str, maximum: int) -> None:
        if self._target is not None:
            from app.devices.base.names import shorten_interface_name

            _PORTSEC[self._target.hostname] = {
                "interface": shorten_interface_name(name),
                "maximum": maximum,
            }

    async def get_config(self, config_type: str = "running") -> str:
        hostname = self._target.hostname if self._target else "SW-FAKE"
        return (
            f"hostname {hostname}\n"
            "!\n"
            "snmp-server community FAKEcommunity RO\n"
            "username netauto secret 9 $9$fakehashvalue\n"
            "!\n"
            "interface GigabitEthernet1/0/15\n"
            " description User desk\n"
            " switchport access vlan 100\n"
            "!\nend\n"
        )

    async def run_show(self, command: str) -> str:
        return (
            f"SW-FAKE# {command}\n"
            "Interface                  Status         VLAN   Duplex  Speed Type\n"
            "Gi1/0/15  User-Desk        notconnect     100    full   1000 10/100/1000BaseTX\n"
        )
