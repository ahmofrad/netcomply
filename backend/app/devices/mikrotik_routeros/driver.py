"""MikroTik RouterOS driver over SSH CLI (DEVICE_DRIVERS.md §25k).

Uses the RouterOS SSH CLI on port 22 (Scrapli asyncssh transport) and only
deterministic ``print as-value`` / fixed read commands. Writes are limited to
interface shutdown, no-shutdown, and description (comment) changes. The
RouterOS SSH user needs read policy for reads and write+test policy for writes.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any

from app.capabilities.cli_policy import validate_show_command
from app.core.errors import (
    AuthenticationFailedError,
    CommandTimeoutError,
    DeviceUnreachableError,
    ErrorCode,
    NetcomplyError,
    ParsingFailedError,
)
from app.core.security import redact_text
from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import (
    ArpEntry,
    DeviceFacts,
    EnvironmentStatus,
    HostKeyInfo,
    InterfaceErrors,
    InterfaceState,
    Neighbor,
    Route,
    SystemResources,
)
from app.devices.base.ssh import (
    build_scrapli_kwargs,
    close_scrapli_conn,
    get_scrapli_host_key,
    open_scrapli_conn,
)

_PROMPT_PATTERN = r"^\[[^\]\r\n]{1,128}\]\s*>\s*$"
_FAILED_WHEN_CONTAINS = [
    "failure:",
    "bad command",
    "syntax error",
    "no such item",
    "input does not match",
    "expected end of command",
    "not enough parameters",
]
_MAX_OUTPUT_CHARS = 1_000_000
_MAX_INTERFACES = 512
_MAX_ROWS = 4096
_MAX_SENSORS = 128
_MAX_MONITOR_INTERFACES = 64
_UPTIME_UNITS = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1}
_MAX_RECURSION_DEPTH = 8
_DEFAULT_DESTINATIONS = frozenset({"0.0.0.0/0", "::/0"})
_BLACKHOLE_GATEWAYS = frozenset({"blackhole", "unreachable", "prohibit"})
_BLOCKED_LOGICAL_TYPES = {
    "wg": "a WireGuard interface",
    "wireguard": "a WireGuard interface",
    "pppoe-out": "a PPPoE client interface",
    "lte": "an LTE interface",
    "gre": "a GRE tunnel interface",
    "gre-tunnel": "a GRE tunnel interface",
    "eoip": "an EoIP tunnel interface",
    "eoip-tunnel": "an EoIP tunnel interface",
    "vxlan": "a VXLAN interface",
    "vrrp": "a VRRP interface",
    "ipip": "an IPIP tunnel interface",
    "l2tp-out": "an L2TP client interface",
    "sstp-out": "an SSTP client interface",
    "ovpn-out": "an OpenVPN client interface",
    "pptp-out": "a PPTP client interface",
}

_Networks = dict[str, list[ipaddress.IPv4Network | ipaddress.IPv6Network]]


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"true", "yes", "1"}


def _get(row: dict[str, str], *keys: str) -> str | None:
    for key in keys:
        value = row.get(key)
        if value is not None and str(value).strip() != "":
            return str(value).strip()
    return None


def _int_or_none(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(round(float(str(value).replace(",", "").strip())))
    except (TypeError, ValueError):
        return None


def _parse_uptime_seconds(value: str | None) -> int | None:
    if not value:
        return None
    text = value.strip().lower()
    match = re.search(r"(?:(\d+)w)?(?:(\d+)d)?(\d+):(\d+):(\d+)", text)
    if match:
        weeks, days, hours, minutes, seconds = (int(g or 0) for g in match.groups())
        return (
            weeks * _UPTIME_UNITS["w"]
            + days * _UPTIME_UNITS["d"]
            + hours * _UPTIME_UNITS["h"]
            + minutes * _UPTIME_UNITS["m"]
            + seconds
        )
    total = 0
    found = False
    for amount, unit in re.findall(r"(\d+)\s*([wdhms])", text):
        total += int(amount) * _UPTIME_UNITS[unit]
        found = True
    return total if found else None


def _parse_speed_mbps(value: str | None) -> int | None:
    if not value:
        return None
    text = value.strip().lower().replace(" ", "")
    if text.isdigit():
        return int(text)
    match = re.match(r"^([\d.]+)([kmg]?)bps$", text)
    if not match:
        return None
    number = float(match.group(1))
    multiplier = {"": 1.0, "k": 0.001, "m": 1.0, "g": 1000.0}[match.group(2)]
    return int(round(number * multiplier))


def _tokenize(line: str) -> list[str]:
    """Split a RouterOS as-value line into tokens, honoring quoted values."""
    tokens: list[str] = []
    buf: list[str] = []
    in_quotes = False
    escaped = False
    for char in line:
        if escaped:
            buf.append(char)
            escaped = False
        elif in_quotes:
            if char == "\\":
                escaped = True
            elif char == '"':
                in_quotes = False
            else:
                buf.append(char)
        elif char == '"':
            in_quotes = True
        elif char.isspace():
            if buf:
                tokens.append("".join(buf))
                buf = []
        else:
            buf.append(char)
    if buf:
        tokens.append("".join(buf))
    return tokens


def parse_as_value(text: str) -> list[dict[str, str]]:
    """Parse RouterOS ``print as-value`` output into key/value records."""
    records: list[dict[str, str]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(";;;"):
            continue
        record: dict[str, str] = {}
        last_key: str | None = None
        for token in _tokenize(line):
            if "=" in token:
                key, value = token.split("=", 1)
                key = key.strip().lower()
                if not key:
                    continue
                record[key] = value
                last_key = key
            elif last_key is not None:
                record[last_key] = f"{record[last_key]} {token}".strip()
        if record:
            records.append(record)
    return records


def _quote(value: str) -> str:
    """Quote one RouterOS CLI string argument and reject control characters."""
    if any(char in value for char in ("\n", "\r", "\x00")):
        raise NetcomplyError(
            "A RouterOS value contains a control character.",
            code=ErrorCode.VALIDATION_FAILED,
            http_status=400,
        )
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _parse_identity(text: str) -> str | None:
    for row in parse_as_value(text):
        name = _get(row, "name")
        if name:
            return name
    match = re.search(r"^\s*name\s*:\s*(.+?)\s*$", text, re.IGNORECASE | re.MULTILINE)
    if match:
        return match.group(1).strip()
    return None


def _parse_gateway_token(token: str) -> tuple[str | None, str | None]:
    """Split one RouterOS gateway token into (interface name, IP address)."""
    part = token.strip()
    if not part:
        return None, None
    interface: str | None = None
    address_text = part
    if "%" in part:
        address_text, interface = part.split("%", 1)
        interface = interface.strip() or None
        address_text = address_text.strip()
    if not address_text:
        return interface, None
    try:
        address = str(ipaddress.ip_address(address_text))
    except ValueError:
        if interface is not None:
            return interface, None
        return part, None
    return interface, address


def _route_table_key(row: dict[str, str]) -> str:
    return (
        _get(row, "vrf-interface", "routing-table", "routing-mark") or "main"
    ).casefold()


def _is_blackhole_route(row: dict[str, str]) -> bool:
    if _truthy(_get(row, "blackhole", "unreachable", "prohibit")):
        return True
    if (_get(row, "type") or "").lower() in _BLACKHOLE_GATEWAYS:
        return True
    gateways = _get(row, "immediate-gw", "gateway") or ""
    tokens = [token.strip().casefold() for token in gateways.split(",") if token.strip()]
    return bool(tokens) and all(token in _BLACKHOLE_GATEWAYS for token in tokens)


def _resolve_route(
    row: dict[str, str],
    index: int,
    routes: list[dict[str, str]],
    known: set[str],
    networks: _Networks,
    depth: int,
    visited: frozenset[int],
) -> set[str]:
    """Return the interface names that carry a route for a gateway."""
    if depth >= _MAX_RECURSION_DEPTH or index in visited:
        return set()
    visited = visited | {index}
    for key in ("immediate-gw", "gateway"):
        value = _get(row, key)
        if not value:
            continue
        resolved = _resolve_gateway_value(
            value, row, routes, known, networks, depth, visited
        )
        if resolved:
            return resolved
    fallback = _get(row, "interface")
    if fallback and fallback.casefold() in known:
        return {fallback.casefold()}
    return set()


def _resolve_gateway_value(
    value: str,
    route: dict[str, str],
    routes: list[dict[str, str]],
    known: set[str],
    networks: _Networks,
    depth: int,
    visited: frozenset[int],
) -> set[str]:
    out: set[str] = set()
    for token in value.split(","):
        token = token.strip()
        if not token or token.casefold() in _BLACKHOLE_GATEWAYS:
            continue
        interface, address = _parse_gateway_token(token)
        if interface is not None:
            folded = interface.casefold()
            if folded in known:
                out.add(folded)
            continue
        if address is None:
            continue
        gateway_ip = ipaddress.ip_address(address)
        direct = {
            name
            for name, iface_networks in networks.items()
            for network in iface_networks
            if gateway_ip.version == network.version and gateway_ip in network
        }
        if direct:
            out.update(direct)
            continue
        out.update(
            _resolve_address_via_routes(
                gateway_ip, route, routes, known, networks, depth, visited
            )
        )
    return out


def _resolve_address_via_routes(
    gateway_ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    route: dict[str, str],
    routes: list[dict[str, str]],
    known: set[str],
    networks: _Networks,
    depth: int,
    visited: frozenset[int],
) -> set[str]:
    """Resolve a recursive gateway through the best covering route."""
    table = _route_table_key(route)
    candidates: list[tuple[tuple, int, dict[str, str]]] = []
    for index, candidate in enumerate(routes):
        if index in visited or _truthy(_get(candidate, "disabled")):
            continue
        destination = _get(candidate, "dst-address")
        if not destination or destination in _DEFAULT_DESTINATIONS:
            continue
        try:
            network = ipaddress.ip_network(destination, strict=False)
        except ValueError:
            continue
        if network.version != gateway_ip.version or gateway_ip not in network:
            continue
        distance = _int_or_none(_get(candidate, "distance"))
        rank = (
            _route_table_key(candidate) != table,
            not _truthy(_get(candidate, "active")),
            -network.prefixlen,
            distance if distance is not None else 10**6,
            index,
        )
        candidates.append((rank, index, candidate))
    candidates.sort(key=lambda item: item[0])
    for _, index, candidate in candidates:
        if _is_blackhole_route(candidate):
            continue
        resolved = _resolve_route(
            candidate, index, routes, known, networks, depth + 1, visited
        )
        if resolved:
            return resolved
    return set()


def _resolve_default_route_interfaces(
    routes: list[dict[str, str]],
    interface_names: set[str],
    networks: _Networks,
) -> tuple[set[str], bool]:
    """Return (protected interfaces, unresolved default route flag).

    Every non-disabled default route counts, including backup routes, routes in
    a VRF, routes in a policy routing table, and routes marked for policy
    routing. If any gateway cannot be resolved to an interface, the caller
    treats every interface as protected (fail closed).
    """
    known = {name.casefold() for name in interface_names}
    protected: set[str] = set()
    unresolved = False
    for index, row in enumerate(routes):
        if (_get(row, "dst-address") or "") not in _DEFAULT_DESTINATIONS:
            continue
        if _truthy(_get(row, "disabled")) or _is_blackhole_route(row):
            continue
        resolved = _resolve_route(row, index, routes, known, networks, 0, frozenset())
        if not resolved:
            unresolved = True
            continue
        protected.update(resolved)
    if unresolved:
        protected.update(known)
    return protected, unresolved


class MikroTikRouterOSDriver:
    platform = "routeros"

    SUPPORTED = {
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

    def __init__(self, conn: Any | None = None) -> None:
        self._conn = conn
        self._target: ConnectionTarget | None = None

    def supported_capabilities(self) -> set[str]:
        return set(self.SUPPORTED)

    # ------------------------------------------------------------- lifecycle

    async def open(self, target: ConnectionTarget, secret: Any) -> None:
        self._target = target
        if self._conn is not None:
            return
        username = getattr(secret, "username", "") or ""
        if not username.strip():
            raise AuthenticationFailedError(
                "A RouterOS user name is required in the credential profile."
            )
        from scrapli.driver import AsyncNetworkDriver
        from scrapli.driver.network.base_driver import PrivilegeLevel

        privs = {
            "exec": PrivilegeLevel(
                pattern=_PROMPT_PATTERN,
                name="exec",
                previous_priv="",
                deescalate="",
                escalate="",
                escalate_auth=False,
                escalate_prompt="",
            ),
        }
        kwargs = build_scrapli_kwargs(target, secret, privilege_levels=privs)
        kwargs.pop("auth_secondary", None)
        kwargs.update(
            {
                "default_desired_privilege_level": "exec",
                "comms_prompt_pattern": _PROMPT_PATTERN,
                "failed_when_contains": list(_FAILED_WHEN_CONTAINS),
            }
        )
        conn = AsyncNetworkDriver(**kwargs)
        self._conn = await open_scrapli_conn(
            conn, target, secret, allow_escalation=False
        )

    async def close(self) -> None:
        await close_scrapli_conn(self._conn)
        self._conn = None

    async def get_host_key(self) -> HostKeyInfo | None:
        return get_scrapli_host_key(self._conn)

    # ------------------------------------------------------------- transport

    async def _send(self, command: str) -> str:
        if self._conn is None:
            raise DeviceUnreachableError("The RouterOS device connection is not open.")
        try:
            response = await self._conn.send_command(command)
        except NetcomplyError:
            raise
        except Exception as exc:  # scrapli/asyncssh raises broad types
            message = str(exc).lower()
            if "timed out" in message or "timeout" in message:
                raise CommandTimeoutError("The RouterOS command timed out.") from exc
            if "authentication" in message or ("auth" in message and "failed" in message):
                raise AuthenticationFailedError(
                    "Authentication failed for the RouterOS device."
                ) from exc
            raise DeviceUnreachableError(
                "The RouterOS device connection was lost."
            ) from exc
        result = str(getattr(response, "result", "") or "")
        if getattr(response, "failed", False):
            detail = redact_text(result)[:300].strip()
            raise NetcomplyError(
                "The RouterOS device rejected the command"
                + (f": {detail}" if detail else "."),
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )
        if len(result) > _MAX_OUTPUT_CHARS:
            raise ParsingFailedError("RouterOS output exceeded the size limit.")
        return result

    @staticmethod
    def _allow_optional_failure(exc: NetcomplyError) -> None:
        if exc.code not in {ErrorCode.COMMAND_REJECTED, ErrorCode.PARSING_FAILED}:
            raise exc

    async def _send_optional(self, command: str) -> str:
        try:
            return await self._send(command)
        except NetcomplyError as exc:
            self._allow_optional_failure(exc)
            return ""

    @staticmethod
    def _table_rows(text: str, label: str) -> list[dict[str, str]]:
        rows = parse_as_value(text)
        if text.strip() and not rows:
            raise ParsingFailedError(f"RouterOS {label} output has an unexpected shape.")
        return rows

    # --------------------------------------------------------------- parsing

    async def _resource(self) -> dict[str, str]:
        text = await self._send("/system resource print as-value")
        rows = parse_as_value(text)
        if not rows:
            raise ParsingFailedError("RouterOS resource output has no fields.")
        return rows[0]

    def _protected_interface_names(
        self,
        addresses: list[dict[str, str]],
        routes: list[dict[str, str]],
        routing_rules: list[dict[str, str]],
        interface_names: set[str],
    ) -> set[str]:
        """Interfaces holding the management IP or a default route.

        These mark ``is_uplink`` so the existing shutdown safety matrix blocks
        them without any override path. Default routes include recursive
        gateways, VRF or routing-table defaults, and policy-routed defaults.
        """
        protected: set[str] = set()
        known = {name.casefold() for name in interface_names}
        mgmt_ip: str | None = None
        if self._target is not None and self._target.host:
            try:
                mgmt_ip = str(ipaddress.ip_address(self._target.host.strip()))
            except ValueError:
                mgmt_ip = None
        networks: _Networks = {}
        for row in addresses:
            iface = _get(row, "interface", "actual-interface")
            if not iface:
                continue
            address = _get(row, "address")
            if address:
                try:
                    interface = ipaddress.ip_interface(address)
                    if mgmt_ip is not None and str(interface.ip) == mgmt_ip:
                        protected.add(iface.casefold())
                    networks.setdefault(iface.casefold(), []).append(interface.network)
                except ValueError:
                    pass
        default_protected, _ = _resolve_default_route_interfaces(
            routes, interface_names, networks
        )
        protected.update(default_protected)
        # Policy defaults live in routing rules. The default routes of every
        # table are already protected above; also protect an explicit rule
        # interface that carries any-destination or default traffic.
        for row in routing_rules:
            if _truthy(_get(row, "disabled")):
                continue
            rule_interface = _get(row, "interface")
            if not rule_interface or rule_interface.casefold() not in known:
                continue
            if (_get(row, "dst-address") or "") in {"", "0.0.0.0/0", "::/0"}:
                protected.add(rule_interface.casefold())
        return protected

    @staticmethod
    def _topology_block_reasons(
        interfaces: list[dict[str, str]],
        bridge_ports: list[dict[str, str]],
        bridge_vlans: list[dict[str, str]],
        vlans: list[dict[str, str]],
        bonds: list[dict[str, str]],
    ) -> dict[str, str]:
        """Reasons that block shutdown on bridge, VLAN, bond, and tunnel topology.

        Shutting down a member, a logical parent, or a WAN/overlay interface
        can cut many services at once, so all of these stay blocked with no
        override.
        """
        reasons: dict[str, str] = {}

        def add(name: str | None, reason: str) -> None:
            if not name:
                return
            reasons.setdefault(name.strip().casefold(), reason)

        for row in interfaces:
            name = _get(row, "name")
            if not name:
                continue
            iface_type = (_get(row, "type") or "").lower()
            if iface_type == "bridge":
                add(name, f"Interface is a bridge interface ({name}).")
            elif iface_type in {"bonding", "bond"}:
                add(name, f"Interface is a bond interface ({name}).")
            elif iface_type == "vlan":
                add(name, f"Interface is a VLAN interface ({name}).")
            elif iface_type in _BLOCKED_LOGICAL_TYPES:
                add(
                    name,
                    f"Interface is {_BLOCKED_LOGICAL_TYPES[iface_type]} ({name}).",
                )
        for row in bridge_ports:
            port = _get(row, "interface")
            bridge = _get(row, "bridge") or "a bridge"
            add(port, f"Interface is a member of bridge {bridge}.")
        for row in bridge_vlans:
            bridge = _get(row, "bridge") or "a bridge"
            for key in ("tagged", "untagged", "current-tagged", "current-untagged"):
                members = _get(row, key)
                if not members:
                    continue
                for member in members.split(","):
                    add(
                        member,
                        f"Interface is a VLAN member of bridge {bridge}.",
                    )
        for row in vlans:
            name = _get(row, "name")
            parent = _get(row, "interface")
            add(name, f"Interface is a VLAN interface ({name}).")
            if name and parent:
                add(parent, f"Interface carries VLAN interface {name}.")
        for row in bonds:
            bond = _get(row, "name") or "a bond"
            slaves = _get(row, "slaves") or ""
            for slave in slaves.split(","):
                add(slave, f"Interface is a member of bond {bond}.")
        return reasons

    async def _interfaces(self, *, include_monitor: bool = True) -> list[InterfaceState]:
        text = await self._send("/interface print as-value")
        rows = parse_as_value(text)
        if text.strip() and not rows:
            raise ParsingFailedError("RouterOS interface output has an unexpected shape.")
        if not rows:
            return []
        address_text = await self._send("/ip address print as-value")
        ipv6_address_text = await self._send_optional("/ipv6 address print as-value")
        route_text = await self._send("/ip route print as-value")
        ipv6_route_text = await self._send_optional("/ipv6 route print as-value")
        routing_rules = parse_as_value(
            await self._send_optional("/routing rule print as-value")
        )
        bridge_ports = self._table_rows(
            await self._send("/interface bridge port print as-value"), "bridge port"
        )
        bridge_vlans = self._table_rows(
            await self._send("/interface bridge vlan print as-value"), "bridge VLAN"
        )
        vlans = self._table_rows(
            await self._send("/interface vlan print as-value"), "VLAN"
        )
        bonds = self._table_rows(
            await self._send("/interface bonding print as-value"), "bonding"
        )
        interface_names = {name for row in rows if (name := _get(row, "name"))}
        addresses = parse_as_value(address_text) + parse_as_value(ipv6_address_text)
        routes = parse_as_value(route_text) + parse_as_value(ipv6_route_text)
        protected = self._protected_interface_names(
            addresses,
            routes,
            routing_rules,
            interface_names,
        )
        topology_reasons = self._topology_block_reasons(
            rows, bridge_ports, bridge_vlans, vlans, bonds
        )
        out: list[InterfaceState] = []
        monitored = 0
        for row in rows[:_MAX_INTERFACES]:
            name = _get(row, "name")
            if not name:
                continue
            disabled = _truthy(_get(row, "disabled"))
            running = _truthy(_get(row, "running"))
            admin = "down" if disabled else "up"
            oper = "up" if running and admin == "up" else "down"
            speed: int | None = None
            duplex: str | None = None
            if (
                include_monitor
                and (_get(row, "type") or "").lower() == "ether"
                and monitored < _MAX_MONITOR_INTERFACES
            ):
                monitored += 1
                try:
                    monitor_text = await self._send(
                        f"/interface ethernet monitor {_quote(name)} once as-value"
                    )
                    monitor_rows = parse_as_value(monitor_text)
                    if monitor_rows:
                        monitor = monitor_rows[0]
                        speed = _parse_speed_mbps(_get(monitor, "speed", "rate"))
                        full = _get(monitor, "full-duplex")
                        if full is not None:
                            duplex = "full" if _truthy(full) else "half"
                        else:
                            raw_duplex = _get(monitor, "duplex")
                            duplex = raw_duplex.lower() if raw_duplex else None
                except NetcomplyError as exc:
                    try:
                        self._allow_optional_failure(exc)
                    except NetcomplyError:
                        raise
            out.append(
                InterfaceState(
                    name=name,
                    short_name=name,
                    description=_get(row, "comment"),
                    admin_status=admin,
                    oper_status=oper,
                    mode=None,
                    speed_mbps=speed,
                    duplex=duplex,
                    is_uplink=name.casefold() in protected,
                    shutdown_block_reason=topology_reasons.get(name.casefold()),
                    mac_address=_get(row, "mac-address"),
                    mtu=_int_or_none(_get(row, "actual-mtu", "mtu")),
                    l2_mtu=_int_or_none(_get(row, "l2mtu", "l2-mtu")),
                )
            )
        return out

    # ---------------------------------------------------------------- reads

    async def get_facts(self) -> DeviceFacts:
        assert self._target is not None
        identity_text = await self._send("/system identity print")
        resource = await self._resource()
        name = _parse_identity(identity_text) or self._target.hostname
        model = _get(resource, "board-name", "platform")
        serial: str | None = None
        try:
            rb_text = await self._send("/system routerboard print as-value")
            rb_rows = parse_as_value(rb_text)
            if rb_rows:
                board = rb_rows[0]
                model = _get(board, "model") or model
                serial = _get(board, "serial-number")
        except NetcomplyError as exc:
            self._allow_optional_failure(exc)
        version = _get(resource, "version")
        if not name and not model and not version:
            raise ParsingFailedError("RouterOS facts output has no identifying fields.")
        return DeviceFacts(
            hostname=name,
            vendor="mikrotik",
            platform="routeros",
            model=model,
            serial_number=serial,
            os_version=version,
            architecture=_get(resource, "architecture-name"),
            uptime_seconds=_parse_uptime_seconds(_get(resource, "uptime")),
        )

    async def list_interfaces(
        self, filters: dict[str, Any] | None = None
    ) -> list[InterfaceState]:
        rows = await self._interfaces()
        active = filters or {}
        out = rows
        if active.get("admin_status"):
            out = [i for i in out if i.admin_status == active["admin_status"]]
        if active.get("oper_status"):
            out = [i for i in out if i.oper_status == active["oper_status"]]
        if active.get("mode"):
            out = [i for i in out if i.mode == active["mode"]]
        if active.get("name_pattern"):
            pattern = str(active["name_pattern"]).lower()
            out = [i for i in out if pattern in i.name.lower()]
        return out

    async def get_interface(self, name: str) -> InterfaceState | None:
        wanted = name.strip().casefold()
        for iface in await self._interfaces():
            if iface.name.casefold() == wanted:
                return iface
        return None

    async def get_resources(self) -> SystemResources:
        resource = await self._resource()
        total = _int_or_none(_get(resource, "total-memory"))
        free = _int_or_none(_get(resource, "free-memory"))
        disk_total = _int_or_none(_get(resource, "total-hdd-space"))
        disk_free = _int_or_none(_get(resource, "free-hdd-space"))
        used = total - free if total is not None and free is not None else None
        return SystemResources(
            cpu_5_sec_pct=_int_or_none(_get(resource, "cpu-load")),
            memory_total_bytes=total,
            memory_used_bytes=used,
            memory_free_bytes=free,
            disk_total_bytes=disk_total,
            disk_free_bytes=disk_free,
            uptime_seconds=_parse_uptime_seconds(_get(resource, "uptime")),
            os_version=_get(resource, "version"),
        )

    async def get_environment(self) -> EnvironmentStatus:
        try:
            text = await self._send("/system health print as-value")
        except NetcomplyError as exc:
            if exc.code in {ErrorCode.COMMAND_REJECTED, ErrorCode.PARSING_FAILED}:
                return EnvironmentStatus(sensors=[])
            raise
        sensors: list[dict] = []
        for row in parse_as_value(text)[:_MAX_SENSORS]:
            name = _get(row, "name")
            if not name:
                continue
            sensors.append(
                {
                    "name": name,
                    "value": _get(row, "value") or "",
                    "type": _get(row, "type") or "",
                }
            )
        return EnvironmentStatus(sensors=sensors)

    async def get_routes(self) -> list[Route]:
        text = await self._send("/ip route print as-value")
        rows = parse_as_value(text)
        if text.strip() and not rows:
            raise ParsingFailedError("RouterOS route output has an unexpected shape.")
        rows += self._table_rows(
            await self._send_optional("/ipv6 route print as-value"), "IPv6 route"
        )
        out: list[Route] = []
        for row in rows[:_MAX_ROWS]:
            destination = _get(row, "dst-address")
            if not destination:
                continue
            network = destination
            prefix: int | None = None
            if "/" in destination:
                network, prefix_text = destination.split("/", 1)
                prefix = _int_or_none(prefix_text)
            nexthop_ip: str | None = None
            nexthop_if: str | None = None
            gateway = _get(row, "immediate-gw", "gateway")
            if gateway:
                if "%" in gateway:
                    gateway_ip, gateway_if = gateway.split("%", 1)
                    nexthop_ip = gateway_ip.strip() or None
                    nexthop_if = gateway_if.strip() or None
                else:
                    try:
                        ipaddress.ip_address(gateway)
                        nexthop_ip = gateway
                    except ValueError:
                        nexthop_if = gateway
            if nexthop_if is None:
                nexthop_if = _get(row, "interface")
            protocol: str | None = None
            if _truthy(_get(row, "connected")):
                protocol = "connected"
            elif _truthy(_get(row, "dynamic")):
                protocol = "dynamic"
            elif _truthy(_get(row, "static")):
                protocol = "static"
            elif _truthy(_get(row, "bgp")):
                protocol = "bgp"
            elif _truthy(_get(row, "ospf")):
                protocol = "ospf"
            else:
                protocol = _get(row, "flags")
            out.append(
                Route(
                    network=network,
                    prefix_length=prefix,
                    protocol=protocol,
                    distance=_int_or_none(_get(row, "distance")),
                    metric=_int_or_none(_get(row, "metric")),
                    nexthop_ip=nexthop_ip,
                    nexthop_if=nexthop_if,
                    uptime=None,
                    comment=_get(row, "comment"),
                )
            )
        return out

    async def list_arp(self, ip_address: str | None = None) -> list[ArpEntry]:
        text = await self._send("/ip arp print as-value")
        rows = parse_as_value(text)
        if text.strip() and not rows:
            raise ParsingFailedError("RouterOS ARP output has an unexpected shape.")
        wanted = ip_address.strip() if ip_address else None
        out: list[ArpEntry] = []
        for row in rows[:_MAX_ROWS]:
            address = _get(row, "address")
            if not address:
                continue
            if wanted is not None and address != wanted:
                continue
            out.append(
                ArpEntry(
                    ip_address=address,
                    mac_address=_get(row, "mac-address") or "",
                    age_minutes=None,
                    interface=_get(row, "interface"),
                )
            )
        return out

    async def get_neighbors(self) -> list[Neighbor]:
        text = await self._send("/ip neighbor print as-value")
        rows = parse_as_value(text)
        if text.strip() and not rows:
            raise ParsingFailedError("RouterOS neighbor output has an unexpected shape.")
        rows += self._table_rows(
            await self._send_optional("/ipv6 neighbor print as-value"), "IPv6 neighbor"
        )
        out: list[Neighbor] = []
        for row in rows[:_MAX_ROWS]:
            local_interface = _get(row, "interface")
            if not local_interface:
                continue
            hostname = (
                _get(row, "identity")
                or _get(row, "address")
                or _get(row, "mac-address")
                or "unknown"
            )
            protocol = _get(row, "protocol", "discovered-by")
            if protocol:
                protocol_value = protocol.lower()
            elif _truthy(_get(row, "cdp")):
                protocol_value = "cdp"
            elif _truthy(_get(row, "lldp")):
                protocol_value = "lldp"
            else:
                protocol_value = "mndp"
            out.append(
                Neighbor(
                    local_interface=local_interface,
                    neighbor_hostname=hostname,
                    neighbor_interface=None,
                    neighbor_ip=_get(row, "address"),
                    platform=_get(row, "platform"),
                    capabilities=None,
                    protocol=protocol_value,
                )
            )
        return out

    async def get_interface_errors(self) -> list[InterfaceErrors]:
        try:
            text = await self._send("/interface print stats as-value")
        except NetcomplyError as exc:
            if exc.code != ErrorCode.COMMAND_REJECTED:
                raise
            text = await self._send("/interface ethernet print stats as-value")
        rows = parse_as_value(text)
        if text.strip() and not rows:
            raise ParsingFailedError("RouterOS interface stats output is unexpected.")
        # Only read the plain interface table here. Topology reads and
        # per-port monitor calls are not needed for error counters.
        interface_rows = self._table_rows(
            await self._send("/interface print as-value"), "interface"
        )
        basic: dict[str, tuple[str | None, str, str]] = {}
        for iface_row in interface_rows:
            iface_name = _get(iface_row, "name")
            if not iface_name:
                continue
            disabled = _truthy(_get(iface_row, "disabled"))
            running = _truthy(_get(iface_row, "running"))
            admin = "down" if disabled else "up"
            oper = "up" if running and admin == "up" else "down"
            basic[iface_name.casefold()] = (_get(iface_row, "comment"), admin, oper)
        out: list[InterfaceErrors] = []
        for row in rows[:_MAX_ROWS]:
            name = _get(row, "name", "interface")
            if not name:
                continue
            iface = basic.get(name.casefold())
            out.append(
                InterfaceErrors(
                    name=name,
                    short_name=name,
                    description=iface[0] if iface else None,
                    admin_status=iface[1] if iface else "up",
                    oper_status=iface[2] if iface else "down",
                    input_errors=_int_or_none(_get(row, "rx-error", "rx-errors")) or 0,
                    output_errors=_int_or_none(_get(row, "tx-error", "tx-errors")) or 0,
                    crc_errors=_int_or_none(
                        _get(row, "rx-fcs-error", "rx-crc-error", "fcs-error")
                    )
                    or 0,
                )
            )
        return out

    async def list_ip_addresses(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        sources = (
            ("ipv4", "/ip address print as-value", False),
            ("ipv6", "/ipv6 address print as-value", True),
        )
        for family, command, optional in sources:
            text = (
                await self._send_optional(command)
                if optional
                else await self._send(command)
            )
            for row in self._table_rows(text, f"{family} address"):
                address = _get(row, "address")
                iface = _get(row, "interface", "actual-interface")
                if not address and not iface:
                    continue
                network = _get(row, "network")
                if network is None and address:
                    try:
                        network = str(ipaddress.ip_interface(address).network)
                    except ValueError:
                        network = None
                out.append(
                    {
                        "address": address,
                        "network": network,
                        "interface": iface,
                        "family": family,
                        "dynamic": _truthy(_get(row, "dynamic")),
                        "disabled": _truthy(_get(row, "disabled")),
                        "invalid": _truthy(_get(row, "invalid")),
                        "comment": _get(row, "comment"),
                    }
                )
                if len(out) >= _MAX_ROWS:
                    return out
        return out

    async def list_firewall_filter(self) -> list[dict[str, Any]]:
        rows = self._table_rows(
            await self._send("/ip firewall filter print as-value"), "firewall filter"
        )
        return [
            {
                "chain": _get(row, "chain"),
                "action": _get(row, "action"),
                "protocol": _get(row, "protocol"),
                "src_address": _get(row, "src-address"),
                "dst_address": _get(row, "dst-address"),
                "src_port": _get(row, "src-port"),
                "dst_port": _get(row, "dst-port"),
                "in_interface": _get(row, "in-interface"),
                "out_interface": _get(row, "out-interface"),
                "connection_state": _get(row, "connection-state"),
                "packets": _int_or_none(_get(row, "packets")),
                "bytes": _int_or_none(_get(row, "bytes")),
                "comment": _get(row, "comment"),
                "disabled": _truthy(_get(row, "disabled")),
                "dynamic": _truthy(_get(row, "dynamic")),
                "invalid": _truthy(_get(row, "invalid")),
            }
            for row in rows[:_MAX_ROWS]
        ]

    async def list_firewall_nat(self) -> list[dict[str, Any]]:
        rows = self._table_rows(
            await self._send("/ip firewall nat print as-value"), "firewall NAT"
        )
        return [
            {
                "chain": _get(row, "chain"),
                "action": _get(row, "action"),
                "protocol": _get(row, "protocol"),
                "src_address": _get(row, "src-address"),
                "dst_address": _get(row, "dst-address"),
                "src_port": _get(row, "src-port"),
                "dst_port": _get(row, "dst-port"),
                "to_addresses": _get(row, "to-addresses"),
                "to_ports": _get(row, "to-ports"),
                "in_interface": _get(row, "in-interface"),
                "out_interface": _get(row, "out-interface"),
                "packets": _int_or_none(_get(row, "packets")),
                "bytes": _int_or_none(_get(row, "bytes")),
                "comment": _get(row, "comment"),
                "disabled": _truthy(_get(row, "disabled")),
                "dynamic": _truthy(_get(row, "dynamic")),
                "invalid": _truthy(_get(row, "invalid")),
            }
            for row in rows[:_MAX_ROWS]
        ]

    async def get_dhcp_bindings(self) -> list[dict[str, Any]]:
        rows = self._table_rows(
            await self._send("/ip dhcp-server lease print as-value"), "DHCP lease"
        )
        out: list[dict[str, Any]] = []
        for row in rows[:_MAX_ROWS]:
            address = _get(row, "address")
            if not address:
                continue
            dynamic = _truthy(_get(row, "dynamic"))
            mac = _get(row, "mac-address")
            out.append(
                {
                    "ip_address": address,
                    "mac_address": mac,
                    "client_id": _get(row, "client-id") or mac,
                    "hostname": _get(row, "host-name", "hostname"),
                    "server": _get(row, "server"),
                    "lease_expiration": _get(row, "expires-after"),
                    "binding_type": "dynamic" if dynamic else "static",
                    "state": _get(row, "status"),
                    "comment": _get(row, "comment"),
                    "disabled": _truthy(_get(row, "disabled")),
                }
            )
        return out

    async def list_bridge_hosts(self) -> list[dict[str, Any]]:
        rows = self._table_rows(
            await self._send("/interface bridge host print as-value"), "bridge host"
        )
        return [
            {
                "mac_address": _get(row, "mac-address"),
                "bridge": _get(row, "bridge"),
                "port": _get(row, "port"),
                "vlan_id": _int_or_none(_get(row, "vlan-id")),
                "local": _truthy(_get(row, "local")),
                "dynamic": _truthy(_get(row, "dynamic")),
            }
            for row in rows[:_MAX_ROWS]
            if _get(row, "mac-address")
        ]

    async def get_ipsec_tunnels(
        self, *, vdom: str | None = None
    ) -> list[dict[str, Any]]:
        rows = self._table_rows(
            await self._send("/ip ipsec active-peers print as-value"),
            "IPsec active peers",
        )
        out: list[dict[str, Any]] = []
        for row in rows[:_MAX_ROWS]:
            remote = _get(row, "remote-address", "remote-addr")
            out.append(
                {
                    "name": _get(row, "name") or remote or "ipsec-peer",
                    "phase1_name": _get(row, "identity", "side"),
                    "remote_gateway": remote,
                    "local_gateway": _get(row, "local-address"),
                    "status": _get(row, "state"),
                    "incoming_bytes": _int_or_none(
                        _get(row, "rx-byte", "rx-bytes", "rx")
                    ),
                    "outgoing_bytes": _int_or_none(
                        _get(row, "tx-byte", "tx-bytes", "tx")
                    ),
                    "uptime": _get(row, "uptime"),
                }
            )
        return out

    async def list_services(self) -> list[dict[str, Any]]:
        rows = self._table_rows(
            await self._send("/ip service print as-value"), "IP service"
        )
        out: list[dict[str, Any]] = []
        for row in rows[:_MAX_ROWS]:
            name = _get(row, "name")
            if not name:
                continue
            out.append(
                {
                    "name": name,
                    "port": _int_or_none(_get(row, "port")),
                    "address": _get(row, "address") or "",
                    "disabled": _truthy(_get(row, "disabled")),
                    "invalid": _truthy(_get(row, "invalid")),
                    "certificate": _get(row, "certificate"),
                }
            )
        return out

    async def get_config(self, config_type: str = "running") -> str:
        if config_type != "running":
            raise NetcomplyError(
                "RouterOS has one configuration; only the running export is available.",
                code=ErrorCode.UNSUPPORTED_CAPABILITY,
                http_status=422,
            )
        # Never send /export show-sensitive; secrets are not requested.
        return await self._send("/export")

    # --------------------------------------------------------------- writes

    async def shutdown_interface(self, name: str) -> None:
        await self._send(f"/interface set {_quote(name)} disabled=yes")

    async def no_shutdown_interface(self, name: str) -> None:
        await self._send(f"/interface set {_quote(name)} disabled=no")

    async def set_interface_description(self, name: str, description: str) -> None:
        await self._send(f"/interface set {_quote(name)} comment={_quote(description)}")

    async def run_show(self, command: str) -> str:
        # Validate again at the driver boundary even though the executor also
        # checks the fixed RouterOS read-only allow-list.
        allowed = validate_show_command(command, platform="routeros")
        return await self._send(allowed)
