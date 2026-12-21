"""cli.show command policy (CAPABILITIES.md §6.9, SECURITY.md §11).

Allow-list + platform-aware validation. Never a naive 'starts with show'.
Denies chaining, aliases, and any output modifier that can write or
exfiltrate data (| redirect / | tee / | append / URL or file targets).
"""

from __future__ import annotations

import re

from app.core.errors import ErrorCode, NetcomplyError

_CHAINING_RE = re.compile(r"[;&]|\|\||&&|\n|\r")
# File/URL exfil targets. bootdisk/disk2/nvram cover the common IOS flash
# aliases; the generic "<word>:" form is caught by the modifier check below
# for piped variants and here for bare command arguments.
_URL_TARGET_RE = re.compile(
    r"(tftp|ftp|scp|http|https)://|flash:|bootflash:|disk0:|disk2:|bootdisk:|nvram:",
    re.IGNORECASE,
)
_MODIFIER_RE = re.compile(r"\|\s*(\w+)")
_BENIGN_FILTERS = {"include", "exclude", "begin", "count", "section"}
_DANGEROUS_MODIFIERS = {"redirect", "tee", "append", "format", "save"}

_COMMON_ALLOW_LIST: list[re.Pattern[str]] = [
    re.compile(r"^show version$", re.IGNORECASE),
    re.compile(r"^show clock( detail)?$", re.IGNORECASE),
    re.compile(r"^show inventory$", re.IGNORECASE),
    re.compile(r"^show running-config interface [a-z0-9 /\-\.]+$", re.IGNORECASE),
]

_ALLOW_LIST_BY_PLATFORM: dict[str, list[re.Pattern[str]]] = {
    "iosxe": [
        re.compile(r"^show interfaces$", re.IGNORECASE),
        re.compile(r"^show interfaces status$", re.IGNORECASE),
        re.compile(r"^show interfaces switchport$", re.IGNORECASE),
        re.compile(r"^show ip interface brief$", re.IGNORECASE),
        re.compile(r"^show vlan brief$", re.IGNORECASE),
        re.compile(r"^show spanning-tree [a-z0-9 \-]+$", re.IGNORECASE),
        re.compile(r"^show cdp neighbors( detail)?$", re.IGNORECASE),
        re.compile(r"^show lldp neighbors( detail)?$", re.IGNORECASE),
        re.compile(r"^show etherchannel summary$", re.IGNORECASE),
        re.compile(r"^show mac address-table( [a-z0-9 \-/\.]+)?$", re.IGNORECASE),
        re.compile(r"^show arp( [a-z0-9 \-/\.]+)?$", re.IGNORECASE),
        re.compile(r"^show monitor session( \d+| all)?$", re.IGNORECASE),
        re.compile(r"^show ip route( [a-z0-9 \-/\.]+)?$", re.IGNORECASE),
        re.compile(r"^show ip ospf neighbor( [a-z0-9 \-/\.]+)?$", re.IGNORECASE),
        re.compile(r"^show ip bgp summary$", re.IGNORECASE),
        re.compile(r"^show vrf( [a-z0-9 \-_]+)?$", re.IGNORECASE),
        re.compile(r"^show processes cpu$", re.IGNORECASE),
    ],
    "nxos": [
        re.compile(r"^show interface(s)?( [a-z0-9 /\-\.]+)?$", re.IGNORECASE),
        re.compile(r"^show interface(s)? status$", re.IGNORECASE),
        re.compile(r"^show interface(s)? switchport$", re.IGNORECASE),
        re.compile(r"^show ip interface brief( vrf all)?$", re.IGNORECASE),
        re.compile(r"^show vlan( brief)?$", re.IGNORECASE),
        re.compile(r"^show mac address-table( [a-z0-9 \-/\.]+)?$", re.IGNORECASE),
        re.compile(r"^show ip arp( [a-z0-9 \-/\.]+)?$", re.IGNORECASE),
        re.compile(r"^show cdp neighbors( detail)?$", re.IGNORECASE),
        re.compile(r"^show lldp neighbors( detail)?$", re.IGNORECASE),
        re.compile(r"^show port-channel summary$", re.IGNORECASE),
        re.compile(r"^show vpc( brief)?$", re.IGNORECASE),
        re.compile(r"^show hsrp all$", re.IGNORECASE),
        re.compile(r"^show ip route( [a-z0-9 \-/\.]+)?$", re.IGNORECASE),
        re.compile(r"^show ip ospf neighbor( [a-z0-9 \-/\.]+)?$", re.IGNORECASE),
        re.compile(r"^show ip bgp summary( vrf [a-z0-9\-_]+)?$", re.IGNORECASE),
        re.compile(r"^show vrf$", re.IGNORECASE),
        re.compile(r"^show access-lists( [a-z0-9\-_]+)?$", re.IGNORECASE),
        re.compile(r"^show environment( temperature)?$", re.IGNORECASE),
        re.compile(r"^show processes cpu$", re.IGNORECASE),
    ],
    "asa": [
        re.compile(r"^show interface(s)?( ip brief| [a-z0-9 /\-\.]+)?$", re.IGNORECASE),
        re.compile(r"^show route( [a-z0-9 \-/\.]+)?$", re.IGNORECASE),
        re.compile(r"^show arp( [a-z0-9 \-/\.]+)?$", re.IGNORECASE),
        re.compile(r"^show access-list( [a-z0-9\-_]+)?$", re.IGNORECASE),
        re.compile(r"^show failover$", re.IGNORECASE),
        re.compile(r"^show crypto ipsec sa$", re.IGNORECASE),
        re.compile(r"^show vpn-sessiondb( detail [a-z0-9\-_]+)?$", re.IGNORECASE),
        re.compile(r"^show xlate( count)?$", re.IGNORECASE),
        re.compile(r"^show conn( count)?$", re.IGNORECASE),
        re.compile(r"^show cpu usage( detailed)?$", re.IGNORECASE),
        re.compile(r"^show memory$", re.IGNORECASE),
        re.compile(r"^show logging$", re.IGNORECASE),
        re.compile(r"^show nat$", re.IGNORECASE),
    ],
}
_ALLOW_LIST_BY_PLATFORM["ios"] = _ALLOW_LIST_BY_PLATFORM["iosxe"]
_ALLOW_LIST_BY_PLATFORM["fake"] = _ALLOW_LIST_BY_PLATFORM["iosxe"]
_ALLOW_LIST_BY_PLATFORM["routeros"] = [
    re.compile(r"^/system identity print$", re.IGNORECASE),
    re.compile(r"^/system resource print$", re.IGNORECASE),
    re.compile(r"^/system health print$", re.IGNORECASE),
    re.compile(r"^/system routerboard print$", re.IGNORECASE),
    re.compile(r"^/interface print( (brief|detail|stats))?$", re.IGNORECASE),
    re.compile(r"^/interface ethernet print stats$", re.IGNORECASE),
    re.compile(r"^/ip address print$", re.IGNORECASE),
    re.compile(r"^/ipv6 address print$", re.IGNORECASE),
    re.compile(r"^/ip route print( (detail|static|connected|dynamic))?$", re.IGNORECASE),
    re.compile(r"^/ipv6 route print( (detail|static|connected|dynamic))?$", re.IGNORECASE),
    re.compile(r"^/ip arp print$", re.IGNORECASE),
    re.compile(r"^/ip neighbor print$", re.IGNORECASE),
    re.compile(r"^/ipv6 neighbor print$", re.IGNORECASE),
    re.compile(r"^/ip firewall filter print$", re.IGNORECASE),
    re.compile(r"^/ip firewall nat print$", re.IGNORECASE),
    re.compile(r"^/ip dhcp-server lease print$", re.IGNORECASE),
    re.compile(r"^/ip ipsec active-peers print$", re.IGNORECASE),
    re.compile(r"^/ip service print$", re.IGNORECASE),
    re.compile(r"^/interface bridge host print$", re.IGNORECASE),
    re.compile(r"^/interface bridge port print$", re.IGNORECASE),
    re.compile(r"^/interface bridge vlan print$", re.IGNORECASE),
    re.compile(r"^/interface vlan print$", re.IGNORECASE),
    re.compile(r"^/interface bonding print$", re.IGNORECASE),
    re.compile(r"^/routing rule print$", re.IGNORECASE),
]

_EXPENSIVE_RE = re.compile(r"^show tech-support", re.IGNORECASE)

# Read-only verbs accepted by the diagnostic-session policy. Each command must
# START with one of these; everything else (config-mode verbs, exec verbs with
# side effects, file operations) is rejected by default.
_DIAGNOSTIC_VERBS = (
    "show",
    "ping",
    "traceroute",
    "trace",
    "ping6",
    "traceroute6",
)


def validate_show_command(command: str, *, platform: str = "iosxe") -> str:
    """Return the normalized command if allowed on ``platform``; raise otherwise."""
    cmd = command.strip()

    if _CHAINING_RE.search(cmd):
        raise _reject(cmd, "command chaining is not allowed")
    if _URL_TARGET_RE.search(cmd):
        raise _reject(cmd, "commands targeting files or URLs are not allowed")
    if _EXPENSIVE_RE.search(cmd):
        raise _reject(cmd, "expensive diagnostics are disabled by policy")

    # Validate EVERY pipe modifier, not just the first: a second modifier
    # after a benign filter ("| include x | tee flash:") must not escape.
    for pipe in _MODIFIER_RE.finditer(cmd):
        modifier = pipe.group(1).lower()
        if modifier in _DANGEROUS_MODIFIERS:
            raise _reject(cmd, f"output modifier '| {modifier}' can write or exfiltrate data")
        if modifier not in _BENIGN_FILTERS:
            raise _reject(cmd, f"output modifier '| {modifier}' is not allow-listed")

    base = cmd.split("|", 1)[0].strip()
    platform_key = platform.lower()
    if platform_key == "routeros":
        # RouterOS commands start with '/'. Never mix in the Cisco common list.
        patterns = _ALLOW_LIST_BY_PLATFORM["routeros"]
    else:
        patterns = _COMMON_ALLOW_LIST + _ALLOW_LIST_BY_PLATFORM.get(
            platform_key, _ALLOW_LIST_BY_PLATFORM["iosxe"]
        )
    if not any(p.match(base) for p in patterns):
        raise _reject(base, "command is not in the read-only allow-list")
    return cmd


def validate_diagnostic_command(command: str, *, platform: str = "iosxe") -> str:
    """Validate one command of a diagnostic session (CAPABILITIES.md §6.10).

    Read-verb allow-list instead of the exact-command allow-list used by
    cli.show: sessions are for open-ended troubleshooting, so any read-verb
    command is permitted — but chaining, config-mode entry, file/URL targets,
    expensive dumps, and every output modifier are still enforced.
    """
    cmd = command.strip()
    if not cmd:
        raise _reject(cmd, "empty command")

    if _CHAINING_RE.search(cmd):
        raise _reject(cmd, "command chaining is not allowed")
    if _URL_TARGET_RE.search(cmd):
        raise _reject(cmd, "commands targeting files or URLs are not allowed")
    if _EXPENSIVE_RE.search(cmd):
        raise _reject(cmd, "expensive diagnostics are disabled by policy")

    lowered = cmd.lower()
    if lowered.startswith("conf") or lowered.startswith("config"):
        raise _reject(cmd, "configuration mode is not allowed in diagnostic sessions")
    if lowered.startswith("reload") or lowered.startswith("write"):
        raise _reject(cmd, "exec commands with side effects are not allowed")

    for pipe in _MODIFIER_RE.finditer(cmd):
        modifier = pipe.group(1).lower()
        if modifier in _DANGEROUS_MODIFIERS:
            raise _reject(cmd, f"output modifier '| {modifier}' can write or exfiltrate data")
        if modifier not in _BENIGN_FILTERS:
            raise _reject(cmd, f"output modifier '| {modifier}' is not allow-listed")

    base = cmd.split("|", 1)[0].strip().lower()
    if not base.startswith(_DIAGNOSTIC_VERBS):
        raise _reject(
            base, f"command must start with a read-only verb ({', '.join(_DIAGNOSTIC_VERBS)})"
        )
    return cmd


def _reject(command: str, reason: str) -> NetcomplyError:
    return NetcomplyError(
        f"Command rejected by cli.show policy: {reason}.",
        code=ErrorCode.COMMAND_REJECTED,
        http_status=422,
        details={"command": command},
    )
