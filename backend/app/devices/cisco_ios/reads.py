"""Read-only collection methods for Cisco IOS/IOS-XE (Wave 1, v0.5).

Each function takes an open scrapli connection, runs its command(s), parses
with ntc-templates (or a hand-rolled parser where templates are insufficient),
and returns normalized models. The driver's contract (DEVICE_DRIVERS.md):
parsing lives here, never in upper layers.
"""

from __future__ import annotations

import difflib
import re
from typing import Any

from ntc_templates.parse import parse_output

from app.core.errors import ParsingFailedError
from app.devices.base.models import (
    ArpEntry,
    ClockStatus,
    DhcpBinding,
    EnvironmentStatus,
    ErrDisabledInterface,
    InterfaceHealthRow,
    InventoryItem,
    LogEntry,
    MacEntry,
    Neighbor,
    PowerInterface,
    RedundancyGroup,
    Route,
    RoutingNeighbor,
    SpanningTreePort,
    StackMember,
    SystemResources,
    Vlan,
)
from app.devices.base.names import expand_interface_name, shorten_interface_name


async def _send(conn: Any, command: str) -> str:
    response = await conn.send_command(command)
    if response.failed:
        raise ParsingFailedError(f"Command failed: {command}")
    return response.result


def _parse(command: str, output: str) -> list[dict[str, Any]]:
    rows = parse_output(platform="cisco_ios", command=command, data=output)
    return rows or []


def _mac_digits(value: str) -> str:
    """Compare MAC addresses by their bytes, not vendor-specific separators."""
    return "".join(character for character in value.lower() if character not in ".:-")


# --------------------------------------------------------------------- neighbors


async def get_neighbors(conn: Any) -> list[Neighbor]:
    neighbors: list[Neighbor] = []
    seen: set[tuple[str, str, str]] = set()

    cdp = _parse("show cdp neighbors detail", await _send(conn, "show cdp neighbors detail"))
    for row in cdp:
        local = shorten_interface_name(row.get("local_interface") or "")
        host = row.get("neighbor_name") or row.get("neighbor_id") or ""
        key = (local, host, row.get("neighbor_interface") or "")
        if key in seen:
            continue
        seen.add(key)
        neighbors.append(
            Neighbor(
                local_interface=local,
                neighbor_hostname=host.split(".")[0],
                neighbor_interface=row.get("neighbor_interface") or None,
                neighbor_ip=row.get("mgmt_address") or None,
                platform=row.get("platform") or None,
                capabilities=row.get("capabilities") or None,
                protocol="cdp",
            )
        )

    lldp = _parse("show lldp neighbors detail", await _send(conn, "show lldp neighbors detail"))
    for row in lldp:
        local = shorten_interface_name(row.get("local_interface") or "")
        host = row.get("neighbor_name") or ""
        key = (local, host, row.get("neighbor_interface") or "")
        if key in seen:
            continue
        seen.add(key)
        neighbors.append(
            Neighbor(
                local_interface=local,
                neighbor_hostname=host.split(".")[0],
                neighbor_interface=row.get("neighbor_interface") or None,
                neighbor_ip=row.get("mgmt_address") or None,
                platform=row.get("platform") or None,
                capabilities=row.get("capabilities") or None,
                protocol="lldp",
            )
        )
    return neighbors


# ------------------------------------------------------------------------- vlan


async def list_vlans(conn: Any) -> list[Vlan]:
    rows = _parse("show vlan brief", await _send(conn, "show vlan brief"))
    vlans: list[Vlan] = []
    for row in rows:
        try:
            vlan_id = int(row["vlan_id"])
        except (KeyError, TypeError, ValueError):
            continue
        vlans.append(
            Vlan(
                vlan_id=vlan_id,
                name=row.get("vlan_name") or "",
                status=(row.get("status") or "").lower(),
                interfaces=list(row.get("interfaces") or []),
            )
        )
    return vlans


# -------------------------------------------------------------------------- mac


async def list_mac_table(
    conn: Any, mac_address: str | None = None, vlan: int | None = None, interface: str | None = None
) -> list[MacEntry]:
    rows = _parse("show mac address-table", await _send(conn, "show mac address-table"))
    entries: list[MacEntry] = []
    for row in rows:
        # TextFSM returns destination_port as a list on real output.
        port_raw = row.get("destination_port")
        if isinstance(port_raw, list):
            port_raw = port_raw[0] if port_raw else None
        port = str(port_raw) if port_raw else None
        if port:
            port = shorten_interface_name(expand_interface_name(port))
        vlan_raw = row.get("vlan_id")
        vlan_id = None
        if vlan_raw not in (None, "", "-", "All"):
            try:
                vlan_id = int(str(vlan_raw))
            except ValueError:
                vlan_id = None
        entry = MacEntry(
            mac_address=row.get("destination_address") or "",
            vlan_id=vlan_id,
            entry_type=(row.get("type") or "").lower(),
            port=port,
        )
        if mac_address and _mac_digits(mac_address) not in _mac_digits(entry.mac_address):
            continue
        if vlan is not None and entry.vlan_id != vlan:
            continue
        if interface and entry.port != shorten_interface_name(expand_interface_name(interface)):
            continue
        entries.append(entry)
    return entries


# -------------------------------------------------------------------------- arp


async def list_arp(conn: Any, ip_address: str | None = None) -> list[ArpEntry]:
    rows = _parse("show ip arp", await _send(conn, "show ip arp"))
    entries: list[ArpEntry] = []
    for row in rows:
        age_raw = (row.get("age") or "").strip()
        entries.append(
            ArpEntry(
                ip_address=row.get("ip_address") or "",
                mac_address=row.get("mac_address") or "",
                age_minutes=int(age_raw) if age_raw.isdigit() else None,
                interface=row.get("interface") or None,
            )
        )
    if ip_address:
        entries = [e for e in entries if e.ip_address == ip_address]
    return entries


# ------------------------------------------------------------------ spanning-tree


async def list_spanning_tree(conn: Any) -> list[SpanningTreePort]:
    rows = _parse("show spanning-tree", await _send(conn, "show spanning-tree"))
    ports: list[SpanningTreePort] = []
    for row in rows:
        try:
            vlan_id = int(row["vlan_id"])
        except (KeyError, TypeError, ValueError):
            continue
        ports.append(
            SpanningTreePort(
                vlan_id=vlan_id,
                interface=row.get("interface") or "",
                role=row.get("role") or "",
                status=row.get("status") or "",
                cost=int(row["cost"]) if row.get("cost", "").isdigit() else None,
            )
        )
    return ports


# ----------------------------------------------------------------------- system


async def get_resources(conn: Any) -> SystemResources:
    cpu_rows = _parse("show processes cpu", await _send(conn, "show processes cpu"))
    # The ntc memory template rejects real multi-pool output; parse the
    # processor-pool line by hand (DEVICE_DRIVERS.md §9 fallback).
    mem_raw = await _send(conn, "show processes memory")
    memory_total = memory_used = memory_free = None
    for line in mem_raw.splitlines():
        m = re.search(r"Processor Pool Total:\s*(\d+)\s+Used:\s*(\d+)\s+Free:\s*(\d+)", line)
        if m:
            memory_total, memory_used, memory_free = (int(m.group(i)) for i in (1, 2, 3))
            break
    resources = SystemResources(
        memory_total_bytes=memory_total,
        memory_used_bytes=memory_used,
        memory_free_bytes=memory_free,
    )
    if cpu_rows:
        first = cpu_rows[0]
        resources = resources.model_copy(
            update={
                "cpu_5_sec_pct": _int(first.get("cpu_usage_5_sec")),
                "cpu_1_min_pct": _int(first.get("cpu_usage_1_min")),
                "cpu_5_min_pct": _int(first.get("cpu_usage_5_min")),
            }
        )
    return resources


def _int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(str(value).rstrip("%")))
    except (TypeError, ValueError):
        return None


async def get_environment(conn: Any) -> EnvironmentStatus:
    power_rows = _parse(
        "show environment power all", await _send(conn, "show environment power all")
    )
    # Temperature output varies by platform (Inlet/Hotspot/Outlet); the
    # ntc template only knows Inlet+Hotspot, so parse temperatures by hand.
    temp_raw = await _send(conn, "show environment temperature")
    inlet = hotspot = None
    inlet_state = hotspot_state = None
    current_zone = None
    for line in temp_raw.splitlines():
        zone = re.search(r"(Inlet|Hotspot|Outlet)\s+Temperature\s+Value:\s*(\d+)", line)
        if zone:
            current_zone = zone.group(1).lower()
            value = int(zone.group(2))
            if current_zone == "inlet":
                inlet = value
            elif current_zone == "hotspot":
                hotspot = value
            continue
        state = re.search(r"Temperature\s+State:\s*(\w+)", line)
        if state and current_zone == "inlet":
            inlet_state = state.group(1)
        elif state and current_zone == "hotspot":
            hotspot_state = state.group(1)
    supplies = [
        {
            "module": row.get("ps_module") or "",
            "pid": row.get("pid") or "",
            "status": row.get("status")
            or ("not present" if "Not present" in (row.get("pid") or "") else ""),
            "watts": row.get("watts") or "",
        }
        for row in power_rows
    ]
    return EnvironmentStatus(
        power_supplies=supplies,
        inlet_temperature_c=inlet,
        inlet_state=inlet_state,
        hotspot_temperature_c=hotspot,
        hotspot_state=hotspot_state,
    )


async def get_logs(conn: Any, count: int = 50, severity: str | None = None) -> list[LogEntry]:
    rows = _parse("show logging", await _send(conn, "show logging"))
    entries: list[LogEntry] = []
    for row in rows:
        if severity and (row.get("severity") or "").lower() != severity.lower():
            continue
        ts = " ".join(p for p in [row.get("month"), row.get("day"), row.get("time")] if p)
        message = row.get("message") or ""
        if isinstance(message, list):
            message = " ".join(str(p) for p in message)
        entries.append(
            LogEntry(
                timestamp=ts,
                facility=row.get("facility") or None,
                severity=row.get("severity") or None,
                mnemonic=row.get("mnemonic") or None,
                message=message,
            )
        )
    return entries[-count:]


async def get_inventory(conn: Any) -> list[InventoryItem]:
    rows = _parse("show inventory", await _send(conn, "show inventory"))
    return [
        InventoryItem(
            name=row.get("name") or "",
            description=row.get("descr") or None,
            pid=row.get("pid") or None,
            vid=row.get("vid") or None,
            serial_number=row.get("sn") or None,
        )
        for row in rows
    ]


async def list_stack(conn: Any) -> list[StackMember]:
    rows = _parse("show switch detail", await _send(conn, "show switch detail"))
    members: list[StackMember] = []
    for row in rows:
        members.append(
            StackMember(
                switch_number=_int(row.get("switch")) or 0,
                role=row.get("role") or "",
                mac_address=row.get("mac_address") or None,
                priority=_int(row.get("priority")),
                state=row.get("state") or None,
            )
        )
    return members


# ---------------------------------------------------------------------- interfaces


async def get_err_disabled(conn: Any) -> list[ErrDisabledInterface]:
    rows = _parse(
        "show interfaces status err-disabled",
        await _send(conn, "show interfaces status err-disabled"),
    )
    return [
        ErrDisabledInterface(
            interface=shorten_interface_name(expand_interface_name(row.get("interface") or "")),
            name=row.get("name") or None,
            reason=row.get("port_error") or "",
        )
        for row in rows
    ]


async def get_power_inline(conn: Any) -> list[PowerInterface]:
    rows = _parse("show power inline", await _send(conn, "show power inline"))
    ports: list[PowerInterface] = []
    for row in rows:
        power = row.get("power") or ""
        maxw = row.get("max") or ""
        ports.append(
            PowerInterface(
                interface=shorten_interface_name(expand_interface_name(row.get("interface") or "")),
                admin_status=row.get("admin_status") or None,
                operational_status=row.get("operational_status") or None,
                power_watts=_float(power),
                device=row.get("device") or None,
                max_watts=_float(maxw),
            )
        )
    return ports


def _float(value: Any) -> float | None:
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


# ----------------------------------------------------------------------- routing


async def get_routes(conn: Any) -> list[Route]:
    rows = _parse("show ip route", await _send(conn, "show ip route"))
    routes: list[Route] = []
    for row in rows:
        routes.append(
            Route(
                network=row.get("network") or "",
                prefix_length=_int(row.get("prefix_length")),
                protocol=row.get("protocol") or row.get("type") or None,
                distance=_int(row.get("distance")),
                metric=_int(row.get("metric")),
                nexthop_ip=row.get("nexthop_ip") or None,
                nexthop_if=row.get("nexthop_if") or None,
                uptime=row.get("uptime") or None,
            )
        )
    return routes


async def get_routing_neighbors(conn: Any, protocol: str) -> list[RoutingNeighbor]:
    if protocol == "ospf":
        rows = _parse("show ip ospf neighbor", await _send(conn, "show ip ospf neighbor"))
        return [
            RoutingNeighbor(
                protocol="ospf",
                neighbor=row.get("neighbor_id") or "",
                state=row.get("state") or None,
                interface=row.get("interface") or None,
                up_down=None,
                prefixes_received=None,
            )
            for row in rows
        ]
    if protocol == "eigrp":
        rows = _parse("show ip eigrp neighbors", await _send(conn, "show ip eigrp neighbors"))
        return [
            RoutingNeighbor(
                protocol="eigrp",
                neighbor=row.get("ip_address") or row.get("address") or "",
                state=None,
                interface=row.get("interface") or None,
                up_down=row.get("uptime") or None,
                prefixes_received=_int(row.get("queue_count")),
            )
            for row in rows
        ]
    if protocol == "bgp":
        rows = _parse("show ip bgp summary", await _send(conn, "show ip bgp summary"))
        return [
            RoutingNeighbor(
                protocol="bgp",
                neighbor=row.get("bgp_neighbor") or "",
                state=row.get("state_or_prefixes_received") or None,
                interface=None,
                up_down=row.get("up_down") or None,
                prefixes_received=_int(row.get("state_or_prefixes_received")),
            )
            for row in rows
        ]
    raise ParsingFailedError(f"Unsupported routing protocol: {protocol}")


# ------------------------------------------------------------------------- dhcp

_DHCP_LINE_RE = re.compile(
    r"^(?P<ip>\d+\.\d+\.\d+\.\d+)\s+(?P<client>\S+)\s+(?P<lease>.+?)\s+(?P<type>\w+)\s+(?P<state>\w+)\s+(?P<if>\S+)?$"
)


async def get_dhcp_bindings(conn: Any) -> list[DhcpBinding]:
    """Hand-rolled parser — the ntc template rejects real binding tables."""
    output = await _send(conn, "show ip dhcp binding")
    bindings: list[DhcpBinding] = []
    for line in output.splitlines():
        match = _DHCP_LINE_RE.match(line.strip())
        if not match:
            continue
        bindings.append(
            DhcpBinding(
                ip_address=match.group("ip"),
                client_id=match.group("client"),
                lease_expiration=(match.group("lease") or "").strip() or None,
                binding_type=match.group("type"),
                state=match.group("state"),
            )
        )
    return bindings


# --------------------------------------------------------------------- redundancy


async def get_redundancy(conn: Any) -> list[RedundancyGroup]:
    groups: list[RedundancyGroup] = []
    standby_rows = _parse("show standby brief", await _send(conn, "show standby brief"))
    for row in standby_rows:
        groups.append(
            RedundancyGroup(
                interface=row.get("interface") or "",
                group=row.get("group") or None,
                protocol="hsrp",
                state=row.get("state") or None,
                virtual_ip=row.get("virtual_ip") or None,
                active_router=row.get("active_router") or None,
                standby_router=row.get("standby_router") or None,
            )
        )
    return groups


# -------------------------------------------------------------------------- diff


async def get_config_diff(conn: Any) -> dict[str, Any]:
    """Running vs startup diff summary (computed, normalized)."""
    running = await _send(conn, "show running-config")
    try:
        startup = await _send(conn, "show startup-config")
    except ParsingFailedError:
        startup = ""
    diff = list(difflib.unified_diff(startup.splitlines(), running.splitlines(), lineterm="", n=0))
    changes = [
        line for line in diff if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
    ]
    return {
        "changed_lines": len(changes),
        "has_unsaved_changes": bool(changes),
        "sample": changes[:40],
    }


# --------------------------------------------------------------------- health


async def get_interface_health(conn: Any) -> list[InterfaceHealthRow]:
    """interface.summary: merged state + error view, worst ports first.

    Joins 'show interfaces status' (state/description) with 'show interfaces'
    (error counters) — the one-shot answer to 'which ports look sick'.
    """
    status_rows = _parse("show interfaces status", await _send(conn, "show interfaces status"))
    error_rows = _parse("show interfaces", await _send(conn, "show interfaces"))

    errors_by_name: dict[str, dict[str, int]] = {}
    for row in error_rows:
        raw = row.get("interface") or ""
        name = expand_interface_name(raw)
        errors_by_name[name] = {
            "input_errors": int(row.get("input_errors") or 0),
            "output_errors": int(row.get("output_errors") or 0),
            "crc_errors": int(row.get("crc") or 0),
        }

    # Reuse the interface.list join logic for mode/port-channel/uplink data:
    # switchport + etherchannel give the safety-relevant classification.
    switchport = _parse(
        "show interfaces switchport", await _send(conn, "show interfaces switchport")
    )
    etherchannel = _parse(
        "show etherchannel summary", await _send(conn, "show etherchannel summary")
    )
    po_members: dict[str, str] = {}
    for row in etherchannel:
        for member in row.get("members") or []:
            po_members[expand_interface_name(member)] = row.get("group") or ""

    rows: list[InterfaceHealthRow] = []
    for row in status_rows:
        name = expand_interface_name(row.get("port") or "")
        short = shorten_interface_name(name)
        errors = errors_by_name.get(name, {})
        mode_raw = (row.get("vlan") or "").lower()
        mode = "trunk" if mode_raw == "trunk" else "routed" if mode_raw == "routed" else "access"
        sw = next(
            (s for s in switchport if expand_interface_name(s.get("interface") or "") == name),
            None,
        )
        if sw and (sw.get("admin_mode") or "").lower() == "trunk":
            mode = "trunk"
        po = po_members.get(name)
        rows.append(
            InterfaceHealthRow(
                name=name,
                short_name=short,
                description=row.get("description") or None,
                admin_status="down" if row.get("status") == "disabled" else "up",
                oper_status=(row.get("status") or "").lower() or "unknown",
                mode=mode,
                access_vlan=int(row["vlan"]) if str(row.get("vlan", "")).isdigit() else None,
                input_errors=errors.get("input_errors", 0),
                output_errors=errors.get("output_errors", 0),
                crc_errors=errors.get("crc_errors", 0),
                is_uplink=mode == "trunk" or po is not None,
            )
        )
    rows.sort(key=lambda r: r.total_errors, reverse=True)
    return rows


# ---------------------------------------------------------------------- clock


def _parse_clock_status(output: str) -> ClockStatus:
    """Hand-rolled: 'show clock detail' has no ntc-template."""
    time_match = re.search(
        r"^(\d{2}:\d{2}:\d{2}\.\d{3}\s+\S+\s+\S+\s+\S+\s+\d{4})", output, re.MULTILINE
    )
    tz = re.search(r"Timezone is (\S+)", output)
    offset = re.search(r"UTC offset is (\S+)", output)
    source = re.search(r"Time source is (\S+)", output)
    summer = re.search(r"Summer time starts|Summer time is (?:in effect|active)", output)
    # NTP sync: 'show clock detail' shows "Time source is NTP" only when
    # synchronized; stratum absence means unsynchronized.
    ntp_synced = bool(source and "ntp" in source.group(1).lower())
    return ClockStatus(
        time=time_match.group(1) if time_match else None,
        timezone=tz.group(1) if tz else None,
        utc_offset=offset.group(1) if offset else None,
        time_source=source.group(1) if source else None,
        ntp_synced=ntp_synced,
        summer_time="active" if summer else None,
    )


async def get_clock_status(conn: Any) -> ClockStatus:
    return _parse_clock_status(await _send(conn, "show clock detail"))
