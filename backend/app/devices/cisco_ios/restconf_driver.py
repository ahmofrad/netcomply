"""Cisco IOS-XE over RESTCONF (HTTPS 443, YANG-modeled JSON) — v0.3.

Same normalized models as the SSH and NETCONF drivers; only the transport and
wire format differ (JSON instead of XML). Parsing is pure functions over
decoded JSON so fixtures test it without a device.

Reads: device.get_facts, interface.list/get. Writes: interface.shutdown,
interface.set_description, interface.set_vlan (PATCH on the /native root —
per-item keypaths are not served on 17.15). interface.no_shutdown is NOT
implementable here: 17.15 rejects every leaf-delete shape for interface
lists (null PATCH, leaf DELETE, yang-patch all 404/400 on the lab) — use SSH
or NETCONF to bring a port up.

Validated against a C9200L on IOS-XE 17.15.3 (restconf + ip http secure-server
on 443). Device onboarding needs `restconf` + `ip http secure-server` and 443
reachable.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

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

_NATIVE_PREFIX = "Cisco-IOS-XE-native"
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


def parse_restconf_facts(payload: dict[str, Any]) -> DeviceFacts:
    hostname = payload.get(f"{_NATIVE_PREFIX}:hostname") or payload.get("hostname") or ""
    version = payload.get(f"{_NATIVE_PREFIX}:version") or payload.get("version")
    if not hostname:
        raise ParsingFailedError("Could not parse hostname from RESTCONF facts reply.")
    return DeviceFacts(
        hostname=str(hostname),
        vendor="cisco",
        platform="iosxe",
        os_version=str(version) if version else None,
    )


def parse_restconf_interfaces(
    state_payload: dict[str, Any], config_payload: dict[str, Any]
) -> list[InterfaceState]:
    state_rows = (
        state_payload.get("ietf-interfaces:interfaces-state", {}).get("interface", []) or []
    )
    config_by_name = _config_map(config_payload)
    out: list[InterfaceState] = []
    for row in state_rows:
        name = row.get("name", "")
        if not name:
            continue
        config = config_by_name.get(name, {})
        speed = str(row.get("speed") or "")
        out.append(
            InterfaceState(
                name=name,
                short_name=_short(name),
                description=config.get("description") or None,
                admin_status="up" if row.get("admin-status") == "up" else "down",
                oper_status="up" if row.get("oper-status") == "up" else "down",
                mode=config.get("mode"),
                access_vlan=config.get("access_vlan"),
                native_vlan=config.get("native_vlan"),
                speed_mbps=int(speed) // 1_000_000 if speed.isdigit() else None,
                duplex=None,  # not carried by ietf-interfaces state
                is_port_channel_member=bool(config.get("port_channel")),
                port_channel=config.get("port_channel"),
            )
        )
    return out


def _short(full: str) -> str:
    from app.devices.base.names import shorten_interface_name

    return shorten_interface_name(full)


def _config_map(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Per-interface config keyed by FULL name ('GigabitEthernet1/0/3')."""
    out: dict[str, dict[str, Any]] = {}
    interface = payload.get(f"{_NATIVE_PREFIX}:interface", {}) or {}
    for type_tag, rows in interface.items():
        if not isinstance(rows, list):
            continue
        for row in rows:
            leaf = row.get("name")
            if leaf is None:
                continue
            entry: dict[str, Any] = {}
            description = row.get("description")
            if description:
                entry["description"] = description
            if "shutdown" in row:
                entry["shutdown"] = True
            channel_group = row.get("channel-group")
            if isinstance(channel_group, dict) and channel_group.get("name"):
                entry["port_channel"] = f"Port-channel{channel_group['name']}"
            _parse_switchport_config(row.get("switchport-config"), entry)
            if "switchport" in row and "switchport-config" not in row:
                _parse_switchport_config({"switchport": row["switchport"]}, entry)
            out[f"{type_tag}{leaf}"] = entry
    return out


def _parse_switchport_config(sp_cfg: Any, entry: dict[str, Any]) -> None:
    if not isinstance(sp_cfg, dict):
        return
    sp = sp_cfg.get("switchport")
    if not isinstance(sp, dict):
        return
    mode = sp.get("Cisco-IOS-XE-switch:mode")
    if isinstance(mode, dict):
        if "access" in mode:
            entry["mode"] = "access"
        elif "trunk" in mode:
            entry["mode"] = "trunk"
    access = sp.get("Cisco-IOS-XE-switch:access")
    if isinstance(access, dict):
        vlan = access.get("vlan")
        if isinstance(vlan, dict) and vlan.get("vlan") is not None:
            entry["access_vlan"] = int(vlan["vlan"])
    trunk = sp.get("Cisco-IOS-XE-switch:trunk")
    if isinstance(trunk, dict):
        native = trunk.get("native")
        if isinstance(native, dict) and native.get("vlan") is not None:
            entry["native_vlan"] = int(native["vlan"])


class RestconfIOSXEDriver:
    platform = "iosxe"

    SUPPORTED = {
        "device.get_facts",
        "interface.list",
        "interface.get",
        "interface.shutdown",
        "interface.set_description",
        "interface.set_vlan",
    }

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._client: httpx.AsyncClient | None = None
        self._transport = transport
        self._target: ConnectionTarget | None = None

    def supported_capabilities(self) -> set[str]:
        return set(self.SUPPORTED)

    async def open(self, target: ConnectionTarget, secret: Any) -> None:
        self._target = target
        self._client = httpx.AsyncClient(
            base_url=f"https://{target.host}:{target.port}",
            # Self-signed certs are the IOS-XE norm; the TLS peer cert is still
            # fingerprinted and pinned through get_host_key (app-level TOFU).
            verify=False,  # noqa: S501  # nosec B501
            auth=(secret.username, secret.password),
            headers={"Accept": "application/yang-data+json"},
            timeout=30.0,
            transport=self._transport,
        )
        try:
            await self._get("/restconf/data/Cisco-IOS-XE-native:native/hostname")
        except NetcomplyError:
            await self.close()
            raise

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def get_host_key(self) -> HostKeyInfo | None:
        """TLS peer-cert fingerprint via the existing TOFU policy (same shape
        as the FortiOS driver)."""
        import base64
        import hashlib
        import ssl

        if self._target is None:
            return None
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        try:
            _reader, writer = await asyncio.open_connection(
                self._target.host, self._target.port, ssl=ctx
            )
            cert = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
            writer.close()
            await writer.wait_closed()
        except Exception:
            return None
        if cert is None:
            return None
        return HostKeyInfo(
            key_type="tls-x509",
            fingerprint="SHA256:" + base64.b64encode(hashlib.sha256(cert).digest()).decode(),
        )

    async def _get(self, path: str) -> Any:
        assert self._client is not None
        try:
            response = await self._client.get(path)
        except httpx.ConnectError as exc:
            raise DeviceUnreachableError("The device is unreachable.") from exc
        except httpx.TimeoutException as exc:
            raise CommandTimeoutError("The device did not respond in time.") from exc
        if response.status_code == 401:
            raise AuthenticationFailedError("Authentication failed for the selected device.")
        if response.status_code >= 400:
            raise NetcomplyError(
                f"RESTCONF request failed (HTTP {response.status_code}).",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )
        try:
            return response.json()
        except ValueError as exc:
            raise ParsingFailedError("RESTCONF returned a non-JSON response.") from exc

    async def get_facts(self) -> DeviceFacts:
        hostname = await self._get("/restconf/data/Cisco-IOS-XE-native:native/hostname")
        version = await self._get("/restconf/data/Cisco-IOS-XE-native:native/version")
        merged = dict(hostname)
        merged.update(version)
        return parse_restconf_facts(merged)

    async def list_interfaces(self, filters: dict[str, Any] | None = None) -> list[InterfaceState]:
        state = await self._get("/restconf/data/ietf-interfaces:interfaces-state")
        config = await self._get("/restconf/data/Cisco-IOS-XE-native:native/interface")
        interfaces = parse_restconf_interfaces(state, config)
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
    # PATCH on the /native root with the interface wrapped in the full path
    # (per-item keypaths are not served on 17.15 — verified on the lab).

    async def shutdown_interface(self, name: str) -> None:
        await self._patch_interface(name, {"shutdown": [None]})

    async def set_interface_description(self, name: str, description: str) -> None:
        await self._patch_interface(name, {"description": description})

    async def set_interface_vlan(self, name: str, vlan_id: int) -> None:
        await self._patch_interface(
            name,
            {"switchport": {"Cisco-IOS-XE-switch:access": {"vlan": {"vlan": vlan_id}}}},
        )

    async def _patch_interface(self, name: str, fields: dict[str, Any]) -> None:
        assert self._client is not None
        from app.devices.base.names import expand_interface_name

        full = expand_interface_name(name)
        type_tag = next((t for t in _IFACE_TYPE_TAGS if full.startswith(t)), None)
        if type_tag is None:
            raise NetcomplyError(
                f"Unsupported interface name for RESTCONF write: {name}.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=422,
            )
        leaf = full[len(type_tag) :]
        body = {f"{_NATIVE_PREFIX}:native": {"interface": {type_tag: [{"name": leaf, **fields}]}}}
        try:
            response = await self._client.patch(
                f"/restconf/data/{_NATIVE_PREFIX}:native",
                json=body,
                headers={"Content-Type": "application/yang-data+json"},
            )
        except httpx.ConnectError as exc:
            raise DeviceUnreachableError("The device is unreachable.") from exc
        except httpx.TimeoutException as exc:
            raise CommandTimeoutError("The device did not respond in time.") from exc
        if response.status_code == 401:
            raise AuthenticationFailedError("Authentication failed for the selected device.")
        if response.status_code >= 400:
            raise NetcomplyError(
                f"RESTCONF write rejected (HTTP {response.status_code}).",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )
