"""Cisco interface collection + normalization (DEVICE_DRIVERS.md §12).

Combines 'show interfaces status', 'show interfaces switchport', and
'show etherchannel summary' into one normalized InterfaceState list.
Parsing is TextFSM-first via ntc-templates (DEVICE_DRIVERS.md §9).
"""
from __future__ import annotations

from typing import Any

from ntc_templates.parse import parse_output

from app.core.errors import ParsingFailedError
from app.devices.base.models import InterfaceState
from app.devices.base.names import expand_interface_name, shorten_interface_name

_STATUS_MAP = {
    "connected": ("up", "up"),
    "notconnect": ("up", "down"),
    "disabled": ("down", "down"),
    "err-disabled": ("up", "down"),
    "inactive": ("down", "down"),
}


def _normalize_status(raw: str) -> tuple[str, str]:
    return _STATUS_MAP.get(raw.strip().lower(), ("up", "down"))


def _parse_speed(raw: str) -> int | None:
    text = raw.strip().lower().lstrip("a-")
    if text.endswith("g"):
        try:
            return int(float(text[:-1]) * 1000)
        except ValueError:
            return None
    try:
        return int(text)
    except ValueError:
        return None


def parse_interfaces(
    status_output: str,
    switchport_output: str,
    etherchannel_output: str,
    description_output: str | None = None,
) -> list[InterfaceState]:
    status_rows = parse_output(
        platform="cisco_ios", command="show interfaces status", data=status_output
    )
    if not status_rows:
        raise ParsingFailedError("No interfaces parsed from show interfaces status output.")

    # 'show interfaces status' truncates the Name column; the description
    # table carries the full text (needed for set_description verification).
    full_descriptions: dict[str, str] = {}
    if description_output:
        desc_rows = parse_output(
            platform="cisco_ios",
            command="show interfaces description",
            data=description_output,
        )
        full_descriptions = {
            expand_interface_name(r["port"]).lower(): r.get("description") or ""
            for r in desc_rows
        }

    switchport_rows = parse_output(
        platform="cisco_ios", command="show interfaces switchport", data=switchport_output
    )
    sw_by_name = {r["interface"]: r for r in switchport_rows}

    ec_rows = parse_output(
        platform="cisco_ios", command="show etherchannel summary", data=etherchannel_output
    )
    pc_by_member: dict[str, str] = {}
    for row in ec_rows:
        for member in row.get("member_interface", []):
            pc_by_member[expand_interface_name(member).lower()] = row["bundle_name"]

    interfaces: list[InterfaceState] = []
    for row in status_rows:
        name = expand_interface_name(row["port"])
        admin_status, oper_status = _normalize_status(row.get("status", ""))

        sw = sw_by_name.get(row["port"]) or sw_by_name.get(name)
        mode: str | None = None
        access_vlan: int | None = None
        native_vlan: int | None = None
        if sw:
            admin_mode = (sw.get("admin_mode") or "").lower()
            if "trunk" in admin_mode:
                mode = "trunk"
            elif "access" in admin_mode:
                mode = "access"
            elif "routed" in admin_mode:
                mode = "routed"
            if sw.get("access_vlan") not in (None, "", "1") or mode == "access":
                try:
                    access_vlan = int(sw["access_vlan"])
                except (KeyError, TypeError, ValueError):
                    access_vlan = None
            try:
                native_vlan = int(sw["native_vlan"]) if sw.get("native_vlan") else None
            except (TypeError, ValueError):
                native_vlan = None

        port_channel = pc_by_member.get(name.lower())
        is_uplink = mode == "trunk" or port_channel is not None

        description = full_descriptions.get(name.lower()) or row.get("name") or None

        interfaces.append(
            InterfaceState(
                name=name,
                short_name=shorten_interface_name(name),
                description=description,
                admin_status=admin_status,
                oper_status=oper_status,
                mode=mode,
                access_vlan=access_vlan,
                native_vlan=native_vlan,
                speed_mbps=_parse_speed(row.get("speed", "")),
                duplex=(row.get("duplex") or "").lstrip("a-") or None,
                is_port_channel_member=port_channel is not None,
                port_channel=port_channel,
                is_uplink=is_uplink,
            )
        )
    return interfaces


def apply_filters(
    interfaces: list[InterfaceState], filters: dict[str, Any]
) -> list[InterfaceState]:
    out = interfaces
    if not filters:
        return out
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
