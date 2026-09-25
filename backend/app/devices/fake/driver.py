"""Fake driver for development and tests. Never talks to a network.

Enabled per-device by setting platform to 'fake'. Lets the full stack run
end-to-end without lab hardware (TESTING.md §29). Serves a deterministic
48-port switch interface table so list/filter/get behavior is testable.
"""
from __future__ import annotations

from typing import Any

from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import DeviceFacts, HostKeyInfo, InterfaceState
from app.devices.base.names import expand_interface_name, interfaces_equal


def _build_interfaces() -> list[InterfaceState]:
    interfaces: list[InterfaceState] = []
    for i in range(1, 49):
        short = f"Gi1/0/{i}"
        down = i in {15, 23, 31} or i == 3
        admin_down = i == 3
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


class FakeDriver:
    platform = "fake"

    SUPPORTED = {
        "device.get_facts",
        "device.get_config",
        "interface.list",
        "interface.get",
        "config.backup",
        "cli.show",
        "interface.shutdown",
        "interface.no_shutdown",
        "interface.set_description",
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

    async def get_users(self):
        from app.devices.cisco_ios.users import LocalUser

        return [
            LocalUser(username="netcomply", privilege=15, secret_type="9"),  # noqa: S106 - algorithm label, not a secret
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
