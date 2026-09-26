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


# Summary-table row from plain 'show port-security':
#   Gi1/0/1        2        0          0           Report
_PS_SUMMARY_RE = re.compile(
    r"^\s*((?:Gi|Te|Fa|Et|Tw|Hu|Fo)\S+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\S+)\s*$",
    re.IGNORECASE,
)


async def get_port_security(conn: Any) -> list[PortSecurityEntry]:
    """Summary table from 'show port-security' (the verbose per-port block
    format mypy earlier versions produced is only emitted by
    'show port-security interface <name>' on current IOS-XE)."""
    output = await _send(conn, "show port-security")
    entries: list[PortSecurityEntry] = []
    for line in output.splitlines():
        m = _PS_SUMMARY_RE.match(line)
        if not m:
            continue
        entries.append(
            PortSecurityEntry(
                interface=m.group(1),
                port_status="",  # not shown in the summary table
                violation_mode=m.group(5),
                maximum=int(m.group(2)),
                current_count=int(m.group(3)),
                last_source=None,
                violation_count=int(m.group(4)),
            )
        )
    return entries


async def get_port_security_interface(conn: Any, name: str) -> PortSecurityEntry | None:
    """Verbose per-port read ('show port-security interface <name>'). Used for
    write verification — the summary table omits disabled ports entirely, so
    it cannot confirm state on a quiet device."""
    from app.devices.base.names import expand_interface_name

    output = await _send(conn, f"show port-security interface {expand_interface_name(name)}")
    current: dict[str, Any] = {
        "interface": name,
        "maximum": 1,
        "current_count": 0,
        "violation_count": 0,
        "port_status": "",
        "violation_mode": "",
        "last_source": None,
    }
    found = False
    for line in output.splitlines():
        stripped = line.strip()
        if ":" not in stripped:
            continue
        key, _, value = stripped.partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "port security":
            # 'show port-security interface' on an unsecured port reports
            # 'Disabled' here; treat as absent for verification purposes.
            if value.lower() == "disabled":
                return None
            found = True
        elif key == "port status":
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
    if not found:
        return None
    return _entry(current)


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


# --------------------------------------------------------------------------
# Wave 4: AAA/TACACS+/RADIUS, SPAN/monitor sessions, 802.1X sessions,
# transceiver DOM information.


@dataclass(frozen=True)
class AaaConfig:
    """AAA server configuration. Shared secrets are never returned — only a
    boolean recording that a key is configured (SECURITY.md §17)."""

    aaa_new_model: bool = False
    tacacs_servers: tuple[dict[str, Any], ...] = ()
    radius_servers: tuple[dict[str, Any], ...] = ()


_TACACS_SERVER_RE = re.compile(r"^tacacs server (\S+)", re.IGNORECASE)
_TACACS_HOST_RE = re.compile(r"^tacacs-server host (\S+)(?:\s+key\s+\S+)?", re.IGNORECASE)
_RADIUS_SERVER_RE = re.compile(r"^radius server (\S+)", re.IGNORECASE)
_RADIUS_HOST_RE = re.compile(r"^radius-server host (\S+)(?:\s+key\s+\S+)?", re.IGNORECASE)
_ADDRESS_RE = re.compile(r"^address ipv4 (\S+)", re.IGNORECASE)


async def get_aaa_config(conn: Any) -> AaaConfig:
    """Parse AAA server config from running-config (modern 'tacacs server X'
    named blocks and legacy 'tacacs-server host X' lines). Keys are masked."""
    running_config = await _send(conn, "show running-config")
    new_model = False
    tacacs: list[dict[str, Any]] = []
    radius: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in running_config.splitlines():
        stripped = line.strip()
        if stripped == "aaa new-model":
            new_model = True
            continue
        if m := _TACACS_SERVER_RE.match(stripped):
            current = {"name": m.group(1), "address": None, "key_configured": False}
            tacacs.append(current)
            continue
        if m := _RADIUS_SERVER_RE.match(stripped):
            current = {"name": m.group(1), "address": None, "key_configured": False}
            radius.append(current)
            continue
        if m := _TACACS_HOST_RE.match(stripped):
            tacacs.append(
                {
                    "name": None,
                    "address": m.group(1),
                    "key_configured": " key " in stripped.lower(),
                }
            )
            current = None
            continue
        if m := _RADIUS_HOST_RE.match(stripped):
            radius.append(
                {
                    "name": None,
                    "address": m.group(1),
                    "key_configured": " key " in stripped.lower(),
                }
            )
            current = None
            continue
        # Indented lines belong to the current named-server block; a flush
        # left margin (non-empty, unindented) ends it.
        if not line.startswith((" ", "\t", "!")):
            current = None
            continue
        if current is None:
            continue
        if m := _ADDRESS_RE.match(stripped):
            current["address"] = m.group(1)
        elif stripped.startswith("key "):
            current["key_configured"] = True
    return AaaConfig(
        aaa_new_model=new_model,
        tacacs_servers=tuple(tacacs),
        radius_servers=tuple(radius),
    )


@dataclass(frozen=True)
class SpanSession:
    session_id: int
    session_type: str
    source_interfaces: tuple[str, ...]
    destination_interface: str | None


_SPAN_SESSION_RE = re.compile(r"^Session\s+(\d+)\s*$", re.IGNORECASE)
_SPAN_TYPE_RE = re.compile(r"^Type\s*:\s*(\S+(?:\s+\S+)*)\s*$", re.IGNORECASE)
_SPAN_DEST_RE = re.compile(r"^Destination Ports\s*:\s*(\S+)", re.IGNORECASE)
_SPAN_SOURCE_RE = re.compile(r"^(?:Both|RX|TX)\s*:\s*(.+)$", re.IGNORECASE)


async def get_span_sessions(conn: Any) -> list[SpanSession]:
    """Hand parser — no ntc template exists for 'show monitor session all'."""
    output = await _send(conn, "show monitor session all")
    sessions: list[SpanSession] = []
    current: dict[str, Any] | None = None

    def _flush() -> None:
        if current is not None:
            sessions.append(
                SpanSession(
                    session_id=current["session_id"],
                    session_type=current["session_type"],
                    source_interfaces=tuple(current["sources"]),
                    destination_interface=current["destination"],
                )
            )

    for line in output.splitlines():
        stripped = line.strip()
        if m := _SPAN_SESSION_RE.match(stripped):
            _flush()
            current = {
                "session_id": int(m.group(1)),
                "session_type": "",
                "sources": [],
                "destination": None,
            }
            continue
        if current is None:
            continue
        if m := _SPAN_TYPE_RE.match(stripped):
            current["session_type"] = m.group(1)
        elif m := _SPAN_DEST_RE.match(stripped):
            current["destination"] = m.group(1)
        elif m := _SPAN_SOURCE_RE.match(stripped):
            current["sources"].extend(s.strip() for s in m.group(1).split(",") if s.strip())
    _flush()
    return sessions


@dataclass(frozen=True)
class Dot1xSession:
    interface: str
    mac_address: str
    method: str
    domain: str
    status: str
    session_id: str


async def get_dot1x_sessions(conn: Any) -> list[Dot1xSession]:
    """802.1X/MAB sessions via the ntc template (tabular 'show authentication
    sessions'). Empty table parses to no sessions."""
    output = await _send(conn, "show authentication sessions")
    rows = parse_output(platform="cisco_ios", command="show authentication sessions", data=output)
    return [
        Dot1xSession(
            interface=row.get("interface", ""),
            mac_address=row.get("mac_address", ""),
            method=row.get("method", ""),
            domain=row.get("domain", ""),
            status=row.get("status", ""),
            session_id=row.get("session", ""),
        )
        for row in rows or []
    ]


@dataclass(frozen=True)
class TransceiverInfo:
    interface: str
    temperature_c: float | None
    voltage_v: float | None
    current_ma: float | None
    tx_power_dbm: float | None
    rx_power_dbm: float | None


_IF_PREFIX_RE = re.compile(r"^(Te|Gi|Fa|Tw|Hu|Fo|Et)\S*\s")


async def get_transceivers(conn: Any) -> list[TransceiverInfo]:
    """DOM data from 'show interface transceiver'. The ntc template rejects
    the column-header lines, so data rows are pre-filtered to interface lines
    before TextFSM parsing (TextFSM-first with a thin preprocessor)."""
    output = await _send(conn, "show interface transceiver")
    data_lines = [line for line in output.splitlines() if _IF_PREFIX_RE.match(line)]
    if not data_lines:
        return []
    rows = parse_output(
        platform="cisco_ios", command="show interface transceiver", data="\n".join(data_lines)
    )

    def _num(value: Any) -> float | None:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    return [
        TransceiverInfo(
            interface=row.get("interface", ""),
            temperature_c=_num(row.get("temperature")),
            voltage_v=_num(row.get("voltage")),
            current_ma=_num(row.get("current")),
            tx_power_dbm=_num(row.get("tx_pwr")),
            rx_power_dbm=_num(row.get("rx_pwr")),
        )
        for row in rows or []
    ]


# --------------------------------------------------------------------------
# Wave 5: VTP status and EtherChannel bundles.


async def get_vtp_status(conn: Any) -> dict[str, Any]:
    """VTP status via the ntc template (single-row table)."""
    rows = parse_output(
        platform="cisco_ios", command="show vtp status", data=await _send(conn, "show vtp status")
    )
    return rows[0] if rows else {}


async def list_etherchannels(conn: Any) -> list[dict[str, Any]]:
    """Port-channel bundles with member ports and per-member status flags."""
    rows = parse_output(
        platform="cisco_ios",
        command="show etherchannel summary",
        data=await _send(conn, "show etherchannel summary"),
    )
    bundles: list[dict[str, Any]] = []
    for row in rows or []:
        members = row.get("member_interface") or []
        statuses = row.get("member_interface_status") or []
        bundles.append(
            {
                "group": row.get("group", ""),
                "bundle": row.get("bundle_name", ""),
                "status": row.get("bundle_status", ""),
                "protocol": row.get("bundle_protocol", ""),
                "members": [
                    {"interface": iface, "status": statuses[i] if i < len(statuses) else ""}
                    for i, iface in enumerate(members)
                ],
            }
        )
    return bundles
