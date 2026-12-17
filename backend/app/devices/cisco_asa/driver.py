"""Cisco ASA firewall driver over async SSH / Scrapli + ntc-templates (DEVICE_DRIVERS.md §25g)."""

from __future__ import annotations

import re
from typing import Any

from ntc_templates.parse import parse_output

from app.core.errors import ErrorCode, NetcomplyError, ParsingFailedError
from app.core.security import redact_text
from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import (
    ArpEntry,
    DeviceFacts,
    HostKeyInfo,
    InterfaceErrors,
    InterfaceState,
    InventoryItem,
    LogEntry,
    Route,
    RoutingNeighbor,
    SystemResources,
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


def _netmask_to_prefix(mask: str | None) -> int | None:
    if not mask:
        return None
    try:
        import ipaddress

        return ipaddress.IPv4Network(f"0.0.0.0/{mask.strip()}").prefixlen  # noqa: S104  # nosec B104
    except ValueError:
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


def _parse_asa(command: str, output: str) -> list[dict[str, Any]]:
    rows = parse_output(platform="cisco_asa", command=command, data=output)
    return rows or []


async def _asa_on_open(conn: Any) -> None:
    await conn.acquire_priv("privilege_exec")
    await conn.send_command("terminal pager 0")


class CiscoASADriver:
    platform = "asa"

    SUPPORTED = {
        "device.get_facts",
        "device.get_config",
        "config.backup",
        "interface.list",
        "interface.get",
        "interface.errors",
        "arp.list",
        "routing.get_routes",
        "routing.get_neighbors",
        "acl.list",
        "ha.status",
        "vpn.ipsec.list",
        "system.get_resources",
        "system.get_inventory",
        "system.get_logs",
        "cli.show",
        "cli.diagnostic",
        "interface.shutdown",
        "interface.no_shutdown",
        "interface.set_description",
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
        from scrapli.driver import AsyncNetworkDriver
        from scrapli.driver.network.base_driver import PrivilegeLevel

        privs = {
            "exec": PrivilegeLevel(
                pattern=r"^[a-zA-Z0-9.\-_@/:]+>\s*$",
                name="exec",
                previous_priv="",
                deescalate="",
                escalate="",
                escalate_auth=False,
                escalate_prompt="",
            ),
            "privilege_exec": PrivilegeLevel(
                pattern=r"^[a-zA-Z0-9.\-_@/:]+#\s*$",
                name="privilege_exec",
                previous_priv="exec",
                deescalate="disable",
                escalate="enable",
                escalate_auth=True,
                escalate_prompt=r"Password:\s*$",
            ),
            "configuration": PrivilegeLevel(
                pattern=r"^[a-zA-Z0-9.\-_@/:]+\(config[a-zA-Z0-9\-/]*\)#\s*$",
                name="configuration",
                previous_priv="privilege_exec",
                deescalate="end",
                escalate="configure terminal",
                escalate_auth=False,
                escalate_prompt="",
            ),
        }
        kwargs = build_scrapli_kwargs(target, secret, privilege_levels=privs)
        kwargs["default_desired_privilege_level"] = "privilege_exec"
        kwargs["on_open"] = _asa_on_open
        conn = AsyncNetworkDriver(**kwargs)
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
        rows = _parse_asa("show version", raw)
        first = rows[0] if rows else {}
        hostname = str(first.get("hostname") or "").strip()
        if not hostname and self._target:
            hostname = self._target.hostname
        if not hostname:
            raise ParsingFailedError("Could not parse ASA hostname from show version.")
        model = first.get("model") or first.get("hardware")
        return DeviceFacts(
            hostname=hostname,
            vendor="cisco",
            platform="asa",
            model=_first_str(model),
            serial_number=_first_str(first.get("serial")),
            os_version=_first_str(first.get("version")),
        )

    async def run_show(self, command: str) -> str:
        assert self._conn is not None
        return await send_command(self._conn, command)

    async def get_config(self, config_type: str = "running") -> str:
        assert self._conn is not None
        cmd = "show startup-config" if config_type == "startup" else "show running-config"
        return await send_command(self._conn, cmd)

    async def list_interfaces(self, filters: dict[str, Any] | None = None) -> list[InterfaceState]:
        assert self._conn is not None
        brief = _parse_asa(
            "show interface ip brief", await send_command(self._conn, "show interface ip brief")
        )
        details = _parse_asa("show interface", await send_command(self._conn, "show interface"))
        by_name: dict[str, dict[str, Any]] = {}
        for d in details:
            iname = str(d.get("interface") or "").strip()
            if iname:
                by_name[shorten_interface_name(iname).lower()] = d

        out: list[InterfaceState] = []
        for row in brief:
            raw_if = str(row.get("interface") or "").strip()
            if not raw_if:
                continue
            full = expand_interface_name(raw_if)
            short = shorten_interface_name(raw_if)
            det = by_name.get(short.lower(), {})
            status_raw = str(row.get("status") or "").lower()
            proto_raw = str(row.get("proto") or "").lower()
            admin = (
                "down" if "administratively down" in status_raw or status_raw == "down" else "up"
            )
            oper = "up" if proto_raw == "up" and "up" in status_raw else "down"
            zone = str(det.get("interface_zone") or "").strip()
            desc = str(det.get("description") or "").strip() or (f"nameif {zone}" if zone else None)
            out.append(
                InterfaceState(
                    name=full,
                    short_name=short,
                    description=desc,
                    admin_status=admin,
                    oper_status=oper,
                    mode="routed",
                )
            )
        f = filters or {}
        if f.get("admin_status"):
            out = [i for i in out if i.admin_status == f["admin_status"]]
        if f.get("oper_status"):
            out = [i for i in out if i.oper_status == f["oper_status"]]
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
        raw = await send_command(self._conn, "show interface")
        rows = _parse_asa("show interface", raw)
        out: list[InterfaceErrors] = []
        for d in rows:
            iname = str(d.get("interface") or "").strip()
            if not iname:
                continue
            link = str(d.get("link_status") or "").lower()
            out.append(
                InterfaceErrors(
                    name=expand_interface_name(iname),
                    short_name=shorten_interface_name(iname),
                    description=(str(d.get("description") or "").strip()) or None,
                    admin_status="down" if "administratively down" in link else "up",
                    oper_status="up"
                    if str(d.get("protocol_status") or "").lower() == "up"
                    else "down",
                    input_errors=0,
                    output_errors=0,
                    crc_errors=0,
                )
            )
        return out

    async def list_arp(self, ip_address: str | None = None) -> list[ArpEntry]:
        assert self._conn is not None
        rows = _parse_asa("show arp", await send_command(self._conn, "show arp"))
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
        rows = _parse_asa("show route", await send_command(self._conn, "show route"))
        return [
            Route(
                network=str(r.get("network") or ""),
                prefix_length=_netmask_to_prefix(r.get("netmask")),
                protocol=str(r.get("protocol") or "") or None,
                distance=_to_int(r.get("distance")),
                metric=_to_int(r.get("metric")),
                nexthop_ip=str(r.get("nexthopip") or "") or None,
                nexthop_if=str(r.get("nexthopif") or "") or None,
                uptime=str(r.get("uptime") or "") or None,
            )
            for r in rows
            if r.get("network")
        ]

    async def get_routing_neighbors(self, protocol: str = "ospf") -> list[RoutingNeighbor]:
        assert self._conn is not None
        proto = protocol.lower()
        if proto == "eigrp":
            return []
        if proto == "bgp":
            rows = _parse_asa(
                "show bgp summary", await send_command(self._conn, "show bgp summary")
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
        rows = _parse_asa(
            "show ospf neighbor", await send_command(self._conn, "show ospf neighbor")
        )
        return [
            RoutingNeighbor(
                protocol="ospf",
                neighbor=str(r.get("neighbor_id") or r.get("address") or ""),
                state=str(r.get("state") or "") or None,
                interface=str(r.get("interface") or "") or None,
                up_down=str(r.get("dead_time") or "") or None,
            )
            for r in rows
            if r.get("neighbor_id") or r.get("address")
        ]

    async def get_acls(self, name: str | None = None) -> list[dict[str, Any]]:
        assert self._conn is not None
        cmd = f"show access-list {name}" if name else "show access-list"
        rows = _parse_asa("show access-list", await send_command(self._conn, cmd))
        grouped: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            acl_name = str(r.get("name") or name or "ACL")
            grouped.setdefault(acl_name, []).append(
                {
                    "line": r.get("line_num") or "",
                    "action": r.get("action") or "",
                    "protocol": r.get("protocol") or "",
                    "source": r.get("src_host") or r.get("src_network") or "any",
                    "destination": r.get("dst_host") or r.get("dst_network") or "any",
                    "matches": r.get("hit_count") or "",
                }
            )
        return [{"name": k, "acl_type": "extended", "entries": v} for k, v in grouped.items()]

    async def get_ha_status(self) -> dict[str, Any]:
        assert self._conn is not None
        raw = await send_command(self._conn, "show failover")
        rows = _parse_asa("show failover", raw)
        first = rows[0] if rows else {}
        state = str(first.get("state") or ("On" if "Failover On" in raw else "Off"))
        role = str(first.get("role") or ("Primary" if "Primary" in raw else "Standalone"))
        mate_state = (
            "Active"
            if "Other host" in raw and "Active" in raw
            else ("Standby Ready" if "Standby Ready" in raw else "unknown")
        )
        sync_status = (
            "standalone"
            if "Failover Off" in raw
            else ("in-sync" if "Standby Ready" in raw or "Active" in raw else "out-of-sync")
        )
        return {
            "mode": "failover" if state.lower() == "on" else "standalone",
            "group_name": "ASA-Failover",
            "sync_status": sync_status,
            "members": [
                {
                    "hostname": self._target.hostname if self._target else "This host",
                    "serial": "",
                    "role": role,
                    "state": state,
                },
                {
                    "hostname": "Mate",
                    "serial": "",
                    "role": "Secondary" if role.lower() == "primary" else "Primary",
                    "state": mate_state,
                },
            ]
            if state.lower() == "on"
            else [],
        }

    async def get_ipsec_tunnels(self) -> list[dict[str, Any]]:
        assert self._conn is not None
        rows = _parse_asa(
            "show crypto ipsec sa", await send_command(self._conn, "show crypto ipsec sa")
        )
        return [
            {
                "name": str(r.get("crypto_map_tag") or f"sa-{r.get('sequence_number', '')}"),
                "phase1_name": str(r.get("crypto_map_tag") or ""),
                "remote_gateway": str(
                    r.get("current_peer") or r.get("remote_crypto_endpoint") or ""
                ),
                "status": "up"
                if (_to_int(r.get("inbound_remaining_lifetime")) or 1) > 0
                else "down",
                "incoming_bytes": _to_int(r.get("packets_decrypted")) or 0,
                "outgoing_bytes": _to_int(r.get("packets_encrypted")) or 0,
                "proxy_src": str(r.get("local_identity_addr") or ""),
                "proxy_dst": str(r.get("remote_identity_addr") or ""),
            }
            for r in rows
        ]

    async def get_resources(self) -> SystemResources:
        assert self._conn is not None
        cpu_raw = await send_command(self._conn, "show cpu usage")
        mem_raw = await send_command(self._conn, "show memory")
        cpu_5s = cpu_1m = cpu_5m = None
        if m := re.search(
            r"5 seconds\s*=\s*(\d+)%;\s*1 minute:\s*(\d+)%;\s*5 minutes:\s*(\d+)%",
            cpu_raw,
        ):
            cpu_5s, cpu_1m, cpu_5m = int(m.group(1)), int(m.group(2)), int(m.group(3))
        mem_used = mem_free = mem_total = None
        if um := re.search(r"Used memory:\s*(\d+)\s+bytes", mem_raw):
            mem_used = int(um.group(1))
        if fm := re.search(r"Free memory:\s*(\d+)\s+bytes", mem_raw):
            mem_free = int(fm.group(1))
        if tm := re.search(r"Total memory:\s*(\d+)\s+bytes", mem_raw):
            mem_total = int(tm.group(1))
        return SystemResources(
            cpu_5_sec_pct=cpu_5s,
            cpu_1_min_pct=cpu_1m,
            cpu_5_min_pct=cpu_5m,
            memory_used_bytes=mem_used,
            memory_free_bytes=mem_free,
            memory_total_bytes=mem_total,
        )

    async def get_inventory(self) -> list[InventoryItem]:
        assert self._conn is not None
        rows = _parse_asa("show inventory", await send_command(self._conn, "show inventory"))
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

    async def get_logs(self, count: int = 50, severity: str | None = None) -> list[LogEntry]:
        assert self._conn is not None
        raw = await send_command(self._conn, "show logging")
        lines = [line.strip() for line in raw.splitlines() if line.strip()]
        entries: list[LogEntry] = []
        for line in reversed(lines):
            if severity and severity.lower() not in line.lower():
                continue
            entries.append(LogEntry(timestamp="", message=redact_text(line)[:400]))
            if len(entries) >= count:
                break
        return entries

    # ---------------------------------------------------------------- writes

    async def shutdown_interface(self, name: str) -> None:
        await self._configure_interface(name, "shutdown")

    async def no_shutdown_interface(self, name: str) -> None:
        await self._configure_interface(name, "no shutdown")

    async def set_interface_description(self, name: str, description: str) -> None:
        await self._configure_interface(name, f"description {description}")

    async def save_config(self) -> None:
        assert self._conn is not None
        resp = await self._conn.send_command("write memory")
        if resp.failed:
            raise NetcomplyError(
                "ASA write memory failed.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )

    async def _configure_interface(self, name: str, command: str) -> None:
        assert self._conn is not None
        full = expand_interface_name(name)
        response = await self._conn.send_configs([f"interface {full}", command])
        if response.failed:
            raise NetcomplyError(
                f"ASA rejected configuration command for {full}.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )
