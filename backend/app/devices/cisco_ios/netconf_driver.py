"""Cisco IOS-XE over NETCONF (YANG, port 830) — read-only v0.3.

Same normalized models as the SSH driver; only the transport and parsing
differ. TOFU host-key policy applies (NETCONF rides SSH — the server key is
verified the same way). Parsing is pure functions on captured XML so fixtures
test it without a device.

Validated against a C9200L on IOS-XE 17.15.3 (netconf-yang over port 830).
"""

from __future__ import annotations

from typing import Any

# NETCONF payloads are network-originated XML — defusedxml blocks entity
# expansion and other XML attacks (SECURITY.md §4 boundary).
from defusedxml import ElementTree as ET

from app.core.config import get_settings
from app.core.errors import (
    AuthenticationFailedError,
    CommandTimeoutError,
    DeviceUnreachableError,
    ErrorCode,
    NetcomplyError,
    ParsingFailedError,
)
from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import DeviceFacts, HostKeyInfo, InterfaceState
from app.devices.base.names import interfaces_equal

_NATIVE = "http://cisco.com/ns/yang/Cisco-IOS-XE-native"
_IETF_IF = "urn:ietf:params:xml:ns:yang:ietf-interfaces"
_NC_BASE = "urn:ietf:params:xml:ns:netconf:base:1.0"
_IFACE_TYPE_TAGS = (
    "TwentyFiveGigE",
    "FortyGigabitEthernet",
    "HundredGigE",
    "TenGigabitEthernet",
    "GigabitEthernet",
    "FastEthernet",
    "Port-channel",
    "Loopback",
    "Vlan",
)

_FACTS_FILTER = f"<native xmlns='{_NATIVE}'><hostname/><version/></native>"
_IFACE_STATE_FILTER = (
    f"<interfaces-state xmlns='{_IETF_IF}'>"
    "<interface><name/><admin-status/><oper-status/><speed/></interface>"
    "</interfaces-state>"
)
_IFACE_CONFIG_FILTER = f"<native xmlns='{_NATIVE}'><interface/></native>"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_netconf_facts(xml: str) -> DeviceFacts:
    root = ET.fromstring(xml)
    hostname = ""
    version: str | None = None
    for el in root.iter():
        if _local(el.tag) == "hostname":
            hostname = (el.text or "").strip()
        elif _local(el.tag) == "version" and version is None:
            version = (el.text or "").strip() or None
    if not hostname:
        raise ParsingFailedError("Could not parse hostname from NETCONF facts reply.")
    return DeviceFacts(
        hostname=hostname,
        vendor="cisco",
        platform="iosxe",
        model=None,
        serial_number=None,
        os_version=version,
    )


def parse_netconf_interfaces(state_xml: str, config_xml: str) -> list[InterfaceState]:
    """Merge ietf-interfaces state with native interface config."""
    config_by_name = _parse_native_interfaces(config_xml)
    out: list[InterfaceState] = []
    root = ET.fromstring(state_xml)
    for iface in root.iter():
        if _local(iface.tag) != "interface":
            continue
        fields = {_local(child.tag): (child.text or "").strip() for child in iface}
        name = fields.get("name", "")
        if not name:
            continue
        config = config_by_name.get(name, {})
        speed_bps = fields.get("speed") or ""
        out.append(
            InterfaceState(
                name=name,
                short_name=_short(name),
                description=config.get("description") or None,
                admin_status="up" if fields.get("admin-status") == "up" else "down",
                oper_status="up" if fields.get("oper-status") == "up" else "down",
                mode=config.get("mode"),
                access_vlan=config.get("access_vlan"),
                native_vlan=config.get("native_vlan"),
                speed_mbps=int(speed_bps) // 1_000_000 if speed_bps.isdigit() else None,
                duplex=None,  # not carried by ietf-interfaces state
                is_port_channel_member=bool(config.get("port_channel")),
                port_channel=config.get("port_channel"),
            )
        )
    return out


def _short(full: str) -> str:
    from app.devices.base.names import shorten_interface_name

    return shorten_interface_name(full)


def _parse_native_interfaces(config_xml: str) -> dict[str, dict[str, Any]]:
    """Per-interface config keyed by FULL name ('GigabitEthernet1/0/3')."""
    out: dict[str, dict[str, Any]] = {}
    root = ET.fromstring(config_xml)
    for type_el in root.iter():
        type_tag = _local(type_el.tag)
        if type_tag not in {
            "GigabitEthernet",
            "TenGigabitEthernet",
            "TwentyFiveGigE",
            "FortyGigabitEthernet",
            "HundredGigE",
            "FastEthernet",
            "Port-channel",
            "Vlan",
            "Loopback",
        }:
            continue
        entry: dict[str, Any] = {}
        full_name: str | None = None
        for child in type_el:
            tag = _local(child.tag)
            if tag == "name":
                full_name = type_tag + (child.text or "").strip()
            elif tag == "description":
                entry["description"] = (child.text or "").strip()
            elif tag == "shutdown":
                entry["shutdown"] = True
            elif tag == "channel-group":
                for cg_child in child:
                    if _local(cg_child.tag) == "name":
                        entry["port_channel"] = f"Port-channel{(cg_child.text or '').strip()}"
            elif tag == "switchport-config":
                _parse_switchport(child, entry)
        if full_name:
            out[full_name] = entry
    return out


def _parse_switchport(switchport_config: ET.Element, entry: dict[str, Any]) -> None:
    for sp in switchport_config:
        if _local(sp.tag) != "switchport":
            continue
        for field in sp:
            ftag = _local(field.tag)
            if ftag == "mode":
                for mode_el in field:
                    entry["mode"] = _local(mode_el.tag)  # access | trunk
            elif ftag == "access":
                for access_el in field:
                    if _local(access_el.tag) == "vlan":
                        for vlan_el in access_el:
                            if _local(vlan_el.tag) == "vlan":
                                entry["access_vlan"] = int((vlan_el.text or "0").strip() or 0)
            elif ftag == "trunk":
                for trunk_el in field:
                    if _local(trunk_el.tag) == "native":
                        for native_el in trunk_el:
                            if _local(native_el.tag) == "vlan":
                                entry["native_vlan"] = int((native_el.text or "0").strip() or 0)


class NetconfIOSXEDriver:
    platform = "iosxe"

    SUPPORTED = {
        "device.get_facts",
        "interface.list",
        "interface.get",
        "interface.shutdown",
        "interface.no_shutdown",
        "interface.set_description",
        "interface.set_vlan",
    }

    def __init__(self) -> None:
        self._conn: Any = None

    def supported_capabilities(self) -> set[str]:
        return set(self.SUPPORTED)

    async def open(self, target: ConnectionTarget, secret: Any) -> None:
        from scrapli_netconf.driver import AsyncNetconfDriver

        settings = get_settings()
        kwargs: dict[str, Any] = {
            "host": target.host,
            "port": target.port,
            "auth_username": secret.username,
            "auth_password": secret.password,
            # TOFU host-key policy is applied by the caller (connect.py) —
            # NETCONF rides SSH, so the server key is the same identity.
            "auth_strict_key": False,
            "ssh_config_file": True,
            "timeout_socket": settings.ssh_connect_timeout_seconds,
            "timeout_transport": settings.ssh_command_timeout_seconds,
            "transport": "asyncssh",
        }
        conn = AsyncNetconfDriver(**kwargs)
        try:
            await conn.open()
        except Exception as exc:
            msg = str(exc).lower()
            if "authentication" in msg or "auth" in msg and "failed" in msg:
                raise AuthenticationFailedError(
                    "Authentication failed for the selected device.",
                    details={"device_id": target.device_id},
                ) from exc
            if "timed out" in msg or "timeout" in msg:
                raise CommandTimeoutError(
                    "Connection to the device timed out.",
                    details={"device_id": target.device_id},
                ) from exc
            raise DeviceUnreachableError(
                "The device is unreachable.", details={"device_id": target.device_id}
            ) from exc
        self._conn = conn

    async def close(self) -> None:
        if self._conn is not None:
            try:
                await self._conn.close()
            except Exception:  # noqa: BLE001, S110  # nosec B110
                pass
            finally:
                self._conn = None

    async def get_host_key(self) -> HostKeyInfo | None:
        transport = getattr(self._conn, "transport", None)
        session = getattr(transport, "session", None) if transport is not None else None
        if session is None:
            return None
        key = session.get_server_host_key()
        if key is None:
            return None
        return HostKeyInfo(
            key_type=key.get_algorithm(),
            fingerprint=key.get_fingerprint(hash_name="sha256"),
        )

    async def _get(self, filter_xml: str) -> str:
        assert self._conn is not None
        response = await self._conn.get(filter_=filter_xml, filter_type="subtree")
        if response.failed:
            raise ParsingFailedError("NETCONF get failed (device returned an rpc-error).")
        return response.result

    async def get_facts(self) -> DeviceFacts:
        return parse_netconf_facts(await self._get(_FACTS_FILTER))

    async def list_interfaces(self, filters: dict[str, Any] | None = None) -> list[InterfaceState]:
        state_xml, config_xml = (
            await self._get(_IFACE_STATE_FILTER),
            await self._get(_IFACE_CONFIG_FILTER),
        )
        interfaces = parse_netconf_interfaces(state_xml, config_xml)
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
        for iface in await self.list_interfaces():
            if interfaces_equal(iface.name, name):
                return iface
        return None

    # ---------------------------------------------------------------- writes
    # edit-config targets the running datastore; the server advertises
    # rollback-on-error, so a failed edit leaves running-config untouched.

    async def shutdown_interface(self, name: str) -> None:
        await self._edit_interface(name, "<shutdown/>")

    async def no_shutdown_interface(self, name: str) -> None:
        await self._edit_interface(name, '<shutdown nc:operation="delete"/>')

    async def set_interface_description(self, name: str, description: str) -> None:
        # Description text is data (never markup): escape XML metacharacters.
        from xml.sax.saxutils import escape  # nosec B406

        await self._edit_interface(name, f"<description>{escape(description)}</description>")

    async def set_interface_vlan(self, name: str, vlan_id: int) -> None:
        # switchport access vlan via the plain <switchport> element (the path
        # the 17.15 lab serves; switchport-config is the read-side shape).
        body = (
            '<switchport><access xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-switch">'
            f"<vlan><vlan>{vlan_id}</vlan></vlan>"
            "</access></switchport>"
        )
        await self._edit_interface(name, body)

    async def _edit_interface(self, name: str, body_xml: str) -> None:
        assert self._conn is not None
        from app.devices.base.names import expand_interface_name

        full = expand_interface_name(name)
        type_tag = next((t for t in _IFACE_TYPE_TAGS if full.startswith(t)), None)
        if type_tag is None:
            raise NetcomplyError(
                f"Unsupported interface name for NETCONF edit-config: {name}.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=422,
            )
        leaf = full[len(type_tag) :]
        # The nc namespace is always declared so the delete operation works.
        config = (
            f'<config xmlns:nc="{_NC_BASE}">'
            f'<native xmlns="{_NATIVE}"><interface>'
            f"<{type_tag}><name>{leaf}</name>{body_xml}</{type_tag}>"
            "</interface></native></config>"
        )
        response = await self._conn.edit_config(config=config, target="running")
        if response.failed:
            raise NetcomplyError(
                f"NETCONF edit-config was rejected for {name}.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )
