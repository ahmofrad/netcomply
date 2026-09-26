"""Wave-3 read collection: network services (NTP/DNS/syslog/SNMP), port
security, and QoS policy maps. Config-backed services are parsed from
running-config (uniform, robust); port security is a hand parser (the ntc
template rejects real output); QoS uses ntc-templates.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ntc_templates.parse import parse_output

from app.devices.cisco_ios.reads import _send


@dataclass(frozen=True)
class NetworkServices:
    ntp_servers: tuple[str, ...] = ()
    dns_servers: tuple[str, ...] = ()
    syslog_servers: tuple[str, ...] = ()
    snmp_communities: tuple[dict[str, str], ...] = ()


_NTP_RE = re.compile(r"^ntp server (\S+)", re.IGNORECASE)
_DNS_RE = re.compile(r"^ip name-server (.+)$", re.IGNORECASE)
_SYSLOG_RE = re.compile(r"^logging host (\S+)", re.IGNORECASE)
_SNMP_RE = re.compile(r"^snmp-server community (\S+)\s+(RO|RW)", re.IGNORECASE)


async def get_network_services(conn: Any) -> NetworkServices:
    """Parse service config from running-config — ntp/dns/syslog/snmp are all
    flat config lines, so one pass covers them uniformly."""
    running_config = await _send(conn, "show running-config")
    ntp: list[str] = []
    dns: list[str] = []
    syslog: list[str] = []
    snmp: list[dict[str, str]] = []
    for line in running_config.splitlines():
        stripped = line.strip()
        if m := _NTP_RE.match(stripped):
            ntp.append(m.group(1))
        if m := _DNS_RE.match(stripped):
            dns.extend(m.group(1).split())
        if m := _SYSLOG_RE.match(stripped):
            syslog.append(m.group(1))
        if m := _SNMP_RE.match(stripped):
            # Community strings are secrets; mask everything except length.
            snmp.append(
                {
                    "community": "[REDACTED]",
                    "access": m.group(2).upper(),
                    "length": str(len(m.group(1))),
                }
            )
    return NetworkServices(
        ntp_servers=tuple(ntp),
        dns_servers=tuple(dns),
        syslog_servers=tuple(syslog),
        snmp_communities=tuple(snmp),
    )


@dataclass(frozen=True)
class PortSecurityEntry:
    interface: str
    port_status: str
    violation_mode: str
    maximum: int
    current_count: int
    last_source: str | None
    violation_count: int


_PS_HEADER_RE = re.compile(r"^(Gi\w+|Te\w+|Fa\w+|Et\w+)\s*$", re.IGNORECASE)


async def get_port_security(conn: Any) -> list[PortSecurityEntry]:
    """Hand parser — the ntc port-security template rejects real output."""
    output = await _send(conn, "show port-security")
    entries: list[PortSecurityEntry] = []
    current: dict[str, Any] | None = None
    for line in output.splitlines():
        stripped = line.strip()
        header = _PS_HEADER_RE.match(stripped)
        if header and ":" not in stripped:
            if current:
                entries.append(_entry(current))
            current = {
                "interface": stripped,
                "maximum": 1,
                "current_count": 0,
                "violation_count": 0,
                "port_status": "",
                "violation_mode": "",
                "last_source": None,
            }
            continue
        if current is None or ":" not in stripped:
            continue
        key, _, value = stripped.partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "port status":
            current["port_status"] = value
        elif key == "violation mode":
            current["violation_mode"] = value
        elif key.startswith("maximum mac addresses"):
            current["maximum"] = int(value) if value.isdigit() else 1
        elif key == "total mac addresses":
            current["current_count"] = int(value) if value.isdigit() else 0
        elif key.startswith("last source address"):
            current["last_source"] = value
        elif key == "security violation count":
            current["violation_count"] = int(value) if value.isdigit() else 0
    if current:
        entries.append(_entry(current))
    return entries


def _entry(data: dict[str, Any]) -> PortSecurityEntry:
    return PortSecurityEntry(
        interface=data["interface"],
        port_status=data["port_status"],
        violation_mode=data["violation_mode"],
        maximum=data["maximum"],
        current_count=data["current_count"],
        last_source=data["last_source"],
        violation_count=data["violation_count"],
    )


async def get_qos_policies(conn: Any) -> list[dict[str, Any]]:
    rows = parse_output(
        platform="cisco_ios", command="show policy-map", data=await _send(conn, "show policy-map")
    )
    return rows or []
