"""Cisco NX-OS driver over async SSH / Scrapli + ntc-templates (DEVICE_DRIVERS.md §25f)."""

from __future__ import annotations

import difflib
import re
from typing import Any

from ntc_templates.parse import parse_output

from app.core.errors import ErrorCode, NetcomplyError, ParsingFailedError
from app.core.security import redact_text
from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import (
    ArpEntry,
    ClockStatus,
    DeviceFacts,
    EnvironmentStatus,
    HostKeyInfo,
    InterfaceErrors,
    InterfaceHealthRow,
    InterfaceState,
    InventoryItem,
    LogEntry,
    MacEntry,
    Neighbor,
    RedundancyGroup,
    Route,
    RoutingNeighbor,
    SystemResources,
    Vlan,
)
from app.devices.base.names import expand_interface_name, shorten_interface_name
from app.devices.base.ssh import (
    build_scrapli_kwargs,
    close_scrapli_conn,
    get_scrapli_host_key,
    open_scrapli_conn,
    send_command,
)


def _to_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    s = str(value).strip().rstrip("%")
    if not s:
        return None
    try:
        return int(round(float(s)))
    except ValueError:
        return None


def _parse_speed_mbps(raw: Any) -> int | None:
    s = str(raw or "").strip().lower()
    if not s:
        return None
    if m := re.search(r"(\d+)\s*g", s):
        return int(m.group(1)) * 1000
    if m := re.search(r"(\d+)", s):
        return int(m.group(1))
    return None


def _first_str(val: Any) -> str | None:
    if isinstance(val, (list, tuple)):
        for item in val:
            text = str(item or "").strip()
            if text:
                return text
        return None
    text = str(val or "").strip()
    return text or None


def _parse_nxos(command: str, output: str) -> list[dict[str, Any]]:
    rows = parse_output(platform="cisco_nxos", command=command, data=output)
    return rows or []


class CiscoNXOSDriver:
    platform = "nxos"

    SUPPORTED = {
        "device.get_facts",
        "device.get_config",
        "config.backup",
        "config.diff",
        "interface.list",
        "interface.get",
        "interface.errors",
        "interface.summary",
        "neighbor.list",
        "vlan.list",
        "mac.list",
        "arp.list",
        "routing.get_routes",
        "routing.get_neighbors",
        "redundancy.list",
        "etherchannel.list",
        "vrf.list",
        "acl.list",
        "system.get_resources",
        "system.get_environment",
        "system.get_inventory",
        "system.get_clock",
        "system.get_logs",
        "interface.get_transceiver",
        "cli.show",
        "cli.diagnostic",
        "interface.shutdown",
        "interface.no_shutdown",
        "interface.set_description",
        "interface.set_vlan",
        "vlan.create",
        "vlan.delete",
        "config.save",
    }

    def __init__(self, conn: Any | None = None) -> None:
        self._conn = conn
        self._target: ConnectionTarget | None = None

    def supported_capabilities(self) -> set[str]:
        return set(self.SUPPORTED)

    async def open(self, target: ConnectionTarget, secret: Any) -> None:
        self._target = target
        if self._conn is not None:
            return
        from scrapli.driver.core import AsyncNXOSDriver

        kwargs = build_scrapli_kwargs(target, secret)
        conn = AsyncNXOSDriver(**kwargs)
        self._conn = await open_scrapli_conn(conn, target, secret)

    async def close(self) -> None:
        await close_scrapli_conn(self._conn)
        self._conn = None

    async def get_host_key(self) -> HostKeyInfo | None:
        return get_scrapli_host_key(self._conn)

    # ---------------------------------------------------------------- reads

    async def get_facts(self) -> DeviceFacts:
        assert self._conn is not None
        raw = await send_command(self._conn, "show version")
        rows = _parse_nxos("show version", raw)
        first = rows[0] if rows else {}
        hostname = str(first.get("hostname") or "").strip()
        if not hostname:
            for line in raw.splitlines():
                if "Device name:" in line:
                    hostname = line.split(":", 1)[-1].strip()
                    break
        if not hostname and self._target:
            hostname = self._target.hostname
        if not hostname:
            raise ParsingFailedError("Could not determine NX-OS hostname from show version.")
        return DeviceFacts(
            hostname=hostname,
            vendor="cisco",
            platform="nxos",
            model=_first_str(first.get("platform")),
            serial_number=_first_str(first.get("serial")),
            os_version=_first_str(first.get("os")),
        )

    async def run_show(self, command: str) -> str:
        assert self._conn is not None
        return await send_command(self._conn, command)

    async def get_config(self, config_type: str = "running") -> str:
        assert self._conn is not None
        cmd = "show startup-config" if config_type == "startup" else "show running-config"
        return await send_command(self._conn, cmd)

    async def get_config_diff(self) -> dict[str, Any]:
        running = await self.get_config("running")
        startup = await self.get_config("startup")
        diff_lines = [
            redact_text(line)
            for line in difflib.unified_diff(
                startup.splitlines(),
                running.splitlines(),
                fromfile="startup-config",
                tofile="running-config",
                lineterm="",
            )
        ]
        changed = [
            line
            for line in diff_lines
            if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
        ]
        return {
            "has_unsaved_changes": len(changed) > 0,
            "changed_lines": len(changed),
            "sample": diff_lines[:60],
        }

    async def list_interfaces(self, filters: dict[str, Any] | None = None) -> list[InterfaceState]:
        assert self._conn is not None
        status_rows = _parse_nxos(
            "show interface status", await send_command(self._conn, "show interface status")
        )
        detail_rows = _parse_nxos(
            "show interface", await send_command(self._conn, "show interface")
        )
        details_by_short: dict[str, dict[str, Any]] = {}
        for d in detail_rows:
            iname = shorten_interface_name(str(d.get("interface") or ""))
            if iname:
                details_by_short[iname] = d

        out: list[InterfaceState] = []
        for row in status_rows:
            port = str(row.get("port") or "").strip()
            if not port:
                continue
            short = shorten_interface_name(port)
            full = expand_interface_name(port)
            det = details_by_short.get(short, {})
            raw_status = str(row.get("status") or "").lower()
            raw_admin = str(det.get("admin_state") or "").lower()
            admin = "down" if "disabled" in raw_status or raw_admin == "down" else "up"
            oper = "up" if raw_status in {"connected", "up"} else raw_status or "down"
            vlan_raw = str(row.get("vlan_id") or "").strip()
            mode = (
                "trunk"
                if vlan_raw.lower() == "trunk"
                else ("routed" if vlan_raw.lower() == "routed" else "access")
            )
            access_vlan = int(vlan_raw) if vlan_raw.isdigit() else None
            out.append(
                InterfaceState(
                    name=full,
                    short_name=short,
                    description=(str(row.get("name") or det.get("description") or "").strip())
                    or None,
                    admin_status=admin,
                    oper_status=oper,
                    mode=mode,
                    access_vlan=access_vlan,
                    speed_mbps=_parse_speed_mbps(row.get("speed") or det.get("speed")),
                    duplex=str(row.get("duplex") or det.get("duplex") or "").lower() or None,
                    is_uplink="trunk" in mode or "po" in short.lower(),
                    is_port_channel_member=bool(det.get("port_channel")),
                    input_errors=_to_int(det.get("input_errors")),
                    output_errors=_to_int(det.get("output_errors")),
                    crc_errors=_to_int(det.get("crc")),
                )
            )
        f = filters or {}
        if f.get("admin_status"):
            out = [i for i in out if i.admin_status == f["admin_status"]]
        if f.get("oper_status"):
            out = [i for i in out if i.oper_status == f["oper_status"]]
        if f.get("mode"):
            out = [i for i in out if i.mode == f["mode"]]
        if f.get("vlan") is not None:
            out = [i for i in out if i.access_vlan == f["vlan"]]
        if f.get("name_pattern"):
            pat = str(f["name_pattern"]).lower()
            out = [i for i in out if pat in i.name.lower() or pat in i.short_name.lower()]
        return out

    async def get_interface(self, name: str) -> InterfaceState | None:
        target = expand_interface_name(name).lower()
        for i in await self.list_interfaces():
            if (
                i.name.lower() == target
                or i.short_name.lower() == shorten_interface_name(name).lower()
            ):
                return i
        return None

    async def get_interface_errors(self) -> list[InterfaceErrors]:
        assert self._conn is not None
        detail_rows = _parse_nxos(
            "show interface", await send_command(self._conn, "show interface")
        )
        rows: list[InterfaceErrors] = []
        for d in detail_rows:
            raw_name = str(d.get("interface") or "").strip()
            if not raw_name:
                continue
            rows.append(
                InterfaceErrors(
                    name=expand_interface_name(raw_name),
                    short_name=shorten_interface_name(raw_name),
                    description=(str(d.get("description") or "").strip()) or None,
                    admin_status="down"
                    if str(d.get("admin_state") or "").lower() == "down"
                    else "up",
                    oper_status=str(d.get("link_status") or "down").lower(),
                    input_errors=_to_int(d.get("input_errors")) or 0,
                    output_errors=_to_int(d.get("output_errors")) or 0,
                    crc_errors=_to_int(d.get("crc")) or 0,
                )
            )
        return rows

    async def get_interface_health(self) -> list[InterfaceHealthRow]:
        ifaces = await self.list_interfaces()
        rows = [
            InterfaceHealthRow(
                name=i.name,
                short_name=i.short_name,
                description=i.description,
                admin_status=i.admin_status,
                oper_status=i.oper_status,
                mode=i.mode,
                access_vlan=i.access_vlan,
                input_errors=i.input_errors or 0,
                output_errors=i.output_errors or 0,
                crc_errors=i.crc_errors or 0,
                is_uplink=i.is_uplink,
            )
            for i in ifaces
        ]
        rows.sort(key=lambda r: r.total_errors, reverse=True)
        return rows

    async def get_neighbors(self) -> list[Neighbor]:
        assert self._conn is not None
        neighbors: list[Neighbor] = []
        for cmd, proto in (("show cdp neighbors", "cdp"), ("show lldp neighbors", "lldp")):
            try:
                rows = _parse_nxos(cmd, await send_command(self._conn, cmd))
            except NetcomplyError:
                continue
            for r in rows:
                neighbors.append(
                    Neighbor(
                        local_interface=shorten_interface_name(str(r.get("local_interface") or "")),
                        neighbor_hostname=str(r.get("neighbor_name") or ""),
                        neighbor_interface=str(r.get("neighbor_interface") or "") or None,
                        platform=str(r.get("platform") or "") or None,
                        capabilities=str(r.get("capabilities") or "") or None,
                        protocol=proto,
                    )
                )
        return neighbors

    async def list_vlans(self) -> list[Vlan]:
        assert self._conn is not None
        rows = _parse_nxos("show vlan", await send_command(self._conn, "show vlan"))
        out: list[Vlan] = []
        for r in rows:
            vid = _to_int(r.get("vlan_id"))
            if vid is None:
                continue
            ifaces = [shorten_interface_name(str(i)) for i in (r.get("interfaces") or []) if i]
            out.append(
                Vlan(
                    vlan_id=vid,
                    name=str(r.get("vlan_name") or f"VLAN{vid:04d}"),
                    status=str(r.get("status") or "active").lower(),
                    interfaces=ifaces,
                )
            )
        return out

    async def list_mac_table(
        self, mac_address: str | None = None, vlan: int | None = None, interface: str | None = None
    ) -> list[MacEntry]:
        assert self._conn is not None
        rows = _parse_nxos(
            "show mac address-table", await send_command(self._conn, "show mac address-table")
        )
        target_digits = (
            "".join(c for c in mac_address.lower() if c not in ".:-") if mac_address else None
        )
        target_iface = shorten_interface_name(interface) if interface else None
        entries: list[MacEntry] = []
        for r in rows:
            raw_mac = str(r.get("mac_address") or "")
            raw_port = str(r.get("ports") or "")
            port = shorten_interface_name(raw_port) if raw_port else None
            vid = _to_int(r.get("vlan_id"))
            if target_digits:
                digits = "".join(c for c in raw_mac.lower() if c not in ".:-")
                if target_digits not in digits:
                    continue
            if vlan is not None and vid != vlan:
                continue
            if target_iface and port != target_iface:
                continue
            entries.append(
                MacEntry(
                    mac_address=raw_mac,
                    vlan_id=vid,
                    entry_type=str(r.get("type") or "dynamic").lower(),
                    port=port,
                )
            )
        return entries

    async def list_arp(self, ip_address: str | None = None) -> list[ArpEntry]:
        assert self._conn is not None
        rows = _parse_nxos("show ip arp", await send_command(self._conn, "show ip arp"))
        entries: list[ArpEntry] = []
        for r in rows:
            ip = str(r.get("ip_address") or "").strip()
            if ip_address and ip != ip_address:
                continue
            entries.append(
                ArpEntry(
                    ip_address=ip,
                    mac_address=str(r.get("mac_address") or ""),
                    age_minutes=_to_int(r.get("age")),
                    interface=str(r.get("interface") or "") or None,
                )
            )
        return entries

    async def get_routes(self) -> list[Route]:
        assert self._conn is not None
        rows = _parse_nxos("show ip route", await send_command(self._conn, "show ip route"))
        return [
            Route(
                network=str(r.get("network") or ""),
                prefix_length=_to_int(r.get("prefix_length")),
                protocol=str(r.get("protocol") or "") or None,
                distance=_to_int(r.get("distance")),
                metric=_to_int(r.get("metric")),
                nexthop_ip=str(r.get("nexthop_ip") or "") or None,
                nexthop_if=str(r.get("nexthop_if") or "") or None,
                uptime=str(r.get("uptime") or "") or None,
            )
            for r in rows
            if r.get("network")
        ]

    async def get_routing_neighbors(self, protocol: str = "ospf") -> list[RoutingNeighbor]:
        assert self._conn is not None
        proto = protocol.lower()
        if proto == "bgp":
            rows = _parse_nxos(
                "show ip bgp summary", await send_command(self._conn, "show ip bgp summary")
            )
            return [
                RoutingNeighbor(
                    protocol="bgp",
                    neighbor=str(r.get("bgp_neigh") or ""),
                    state=str(r.get("state_pfxrcd") or "") or None,
                    up_down=str(r.get("up_down") or "") or None,
                    prefixes_received=_to_int(r.get("state_pfxrcd")),
                )
                for r in rows
                if r.get("bgp_neigh")
            ]
        cmd = "show ip eigrp neighbors" if proto == "eigrp" else "show ip ospf neighbor"
        rows = _parse_nxos(cmd, await send_command(self._conn, cmd))
        return [
            RoutingNeighbor(
                protocol=proto,
                neighbor=str(r.get("neighbor_id") or r.get("ip_address") or ""),
                state=str(r.get("state") or "") or None,
                interface=str(r.get("interface") or "") or None,
                up_down=str(r.get("uptime") or "") or None,
            )
            for r in rows
            if r.get("neighbor_id") or r.get("ip_address")
        ]

    async def get_redundancy(self) -> list[RedundancyGroup]:
        assert self._conn is not None
        rows = _parse_nxos("show hsrp all", await send_command(self._conn, "show hsrp all"))
        return [
            RedundancyGroup(
                interface=shorten_interface_name(str(r.get("interface") or "")),
                group=str(r.get("group_number") or "") or None,
                protocol="hsrp",
                state=str(r.get("hsrp_router_state") or "") or None,
                virtual_ip=str(r.get("primary_ipv4_address") or "") or None,
                active_router=str(r.get("active_router") or "") or None,
                standby_router=str(r.get("standby_router") or "") or None,
            )
            for r in rows
        ]

    async def list_etherchannels(self) -> list[dict[str, Any]]:
        assert self._conn is not None
        rows = _parse_nxos(
            "show port-channel summary",
            await send_command(self._conn, "show port-channel summary"),
        )
        return [
            {
                "bundle_name": str(r.get("bundle_name") or ""),
                "bundle_status": str(r.get("bundle_status") or ""),
                "protocol": str(r.get("bundle_protocol") or ""),
                "members": list(r.get("member_interface") or [])
                if isinstance(r.get("member_interface"), list)
                else ([str(r.get("member_interface"))] if r.get("member_interface") else []),
            }
            for r in rows
        ]

    async def list_vrfs(self) -> list[dict[str, Any]]:
        assert self._conn is not None
        rows = _parse_nxos("show vrf", await send_command(self._conn, "show vrf"))
        return [
            {
                "name": str(r.get("name") or ""),
                "default_rd": str(r.get("id") or ""),
                "protocols": str(r.get("state") or ""),
                "interfaces": "",
            }
            for r in rows
        ]

    async def get_acls(self, name: str | None = None) -> list[dict[str, Any]]:
        assert self._conn is not None
        cmd = f"show access-lists {name}" if name else "show access-lists"
        rows = _parse_nxos("show access-lists", await send_command(self._conn, cmd))
        grouped: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            acl_name = str(r.get("acl_name") or name or "ACL")
            grouped.setdefault(acl_name, []).append(
                {
                    "line": r.get("line_num") or "",
                    "action": r.get("action") or "",
                    "protocol": r.get("protocol") or "",
                    "source": r.get("src_host") or r.get("src_network") or "any",
                    "destination": r.get("dst_host") or r.get("dst_network") or "any",
                }
            )
        return [{"name": k, "acl_type": "ip", "entries": v} for k, v in grouped.items()]

    async def get_resources(self) -> SystemResources:
        assert self._conn is not None
        rows = _parse_nxos(
            "show processes cpu", await send_command(self._conn, "show processes cpu")
        )
        first = rows[0] if rows else {}
        return SystemResources(
            cpu_5_sec_pct=_to_int(first.get("five_sec") or first.get("cpu_5_sec")),
            cpu_1_min_pct=_to_int(first.get("one_min") or first.get("cpu_1_min")),
            cpu_5_min_pct=_to_int(first.get("five_min") or first.get("cpu_5_min")),
        )

    async def get_environment(self) -> EnvironmentStatus:
        assert self._conn is not None
        rows = _parse_nxos("show environment", await send_command(self._conn, "show environment"))
        supplies: list[dict[str, str]] = []
        for r in rows:
            if r.get("power_supply") or r.get("model"):
                supplies.append(
                    {
                        "module": str(r.get("power_supply") or r.get("module") or "PS"),
                        "pid": str(r.get("model") or ""),
                        "status": str(r.get("status") or ""),
                        "watts": str(r.get("actual_output") or ""),
                    }
                )
        return EnvironmentStatus(power_supplies=supplies)

    async def get_inventory(self) -> list[InventoryItem]:
        assert self._conn is not None
        rows = _parse_nxos("show inventory", await send_command(self._conn, "show inventory"))
        return [
            InventoryItem(
                name=str(r.get("name") or ""),
                description=str(r.get("descr") or "") or None,
                pid=str(r.get("pid") or "") or None,
                vid=str(r.get("vid") or "") or None,
                serial_number=str(r.get("sn") or "") or None,
            )
            for r in rows
        ]

    async def get_clock_status(self) -> ClockStatus:
        assert self._conn is not None
        raw = await send_command(self._conn, "show clock")
        rows = _parse_nxos("show clock", raw)
        first = rows[0] if rows else {}
        time_str = raw.strip().splitlines()[0] if raw.strip() else None
        return ClockStatus(
            time=str(first.get("time") or time_str or "") or None,
            timezone=str(first.get("timezone") or "") or None,
        )

    async def get_logs(self, count: int = 50, severity: str | None = None) -> list[LogEntry]:
        assert self._conn is not None
        raw = await send_command(self._conn, f"show logging last {count}")
        entries: list[LogEntry] = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            if severity and severity.lower() not in line.lower():
                continue
            entries.append(LogEntry(timestamp="", message=redact_text(line)[:400]))
            if len(entries) >= count:
                break
        return entries

    async def get_transceivers(self) -> list[dict[str, Any]]:
        assert self._conn is not None
        rows = _parse_nxos(
            "show interface transceiver details",
            await send_command(self._conn, "show interface transceiver details"),
        )
        return [
            {
                "interface": shorten_interface_name(str(r.get("interface") or "")),
                "temperature_c": r.get("temperature") or "",
                "voltage_v": r.get("voltage") or "",
                "current_ma": r.get("current") or "",
                "tx_power_dbm": r.get("tx_power") or "",
                "rx_power_dbm": r.get("rx_power") or "",
            }
            for r in rows
        ]

    # ---------------------------------------------------------------- writes

    async def shutdown_interface(self, name: str) -> None:
        await self._configure_interface(name, "shutdown")

    async def no_shutdown_interface(self, name: str) -> None:
        await self._configure_interface(name, "no shutdown")

    async def set_interface_description(self, name: str, description: str) -> None:
        await self._configure_interface(name, f"description {description}")

    async def set_interface_vlan(self, name: str, vlan_id: int) -> None:
        assert self._conn is not None
        full = expand_interface_name(name)
        response = await self._conn.send_configs(
            [
                f"interface {full}",
                "switchport",
                "switchport mode access",
                f"switchport access vlan {vlan_id}",
            ]
        )
        if response.failed:
            raise NetcomplyError(
                f"NX-OS rejected VLAN assignment on {full}.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )

    async def create_vlan(self, vlan_id: int, name: str) -> None:
        assert self._conn is not None
        response = await self._conn.send_configs([f"vlan {vlan_id}", f"name {name}"])
        if response.failed:
            raise NetcomplyError(
                f"NX-OS rejected VLAN {vlan_id} creation.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )

    async def delete_vlan(self, vlan_id: int) -> None:
        assert self._conn is not None
        response = await self._conn.send_configs([f"no vlan {vlan_id}"])
        if response.failed:
            raise NetcomplyError(
                f"NX-OS rejected VLAN {vlan_id} deletion.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )

    async def save_config(self) -> None:
        assert self._conn is not None
        resp = await self._conn.send_command("copy running-config startup-config")
        if resp.failed:
            raise NetcomplyError(
                "NX-OS copy running-config startup-config failed.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )

    async def _configure_interface(self, name: str, command: str) -> None:
        assert self._conn is not None
        full = expand_interface_name(name)
        response = await self._conn.send_configs([f"interface {full}", command])
        if response.failed:
            raise NetcomplyError(
                f"NX-OS rejected configuration command for {full}.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )
