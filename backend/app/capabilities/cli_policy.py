"""cli.show command policy (CAPABILITIES.md §6.9, SECURITY.md §11).

Allow-list + platform-aware validation. Never a naive 'starts with show'.
Denies chaining, aliases, and any output modifier that can write or
exfiltrate data (| redirect / | tee / | append / URL or file targets).
"""

from __future__ import annotations

import re

from app.core.errors import ErrorCode, NetcomplyError

_CHAINING_RE = re.compile(r"[;&]|&&|\n|\r")
_URL_TARGET_RE = re.compile(r"(tftp|ftp|scp|http|https)://|flash:|bootflash:|disk0:", re.IGNORECASE)
_MODIFIER_RE = re.compile(r"\|\s*(\w+)")
_BENIGN_FILTERS = {"include", "exclude", "begin", "count", "section"}
_DANGEROUS_MODIFIERS = {"redirect", "tee", "append"}

_ALLOW_LIST: list[re.Pattern[str]] = [
    re.compile(r"^show version$", re.IGNORECASE),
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
]

_EXPENSIVE_RE = re.compile(r"^show tech-support", re.IGNORECASE)


def validate_show_command(command: str) -> str:
    """Return the normalized command if allowed; raise otherwise."""
    cmd = command.strip()

    if _CHAINING_RE.search(cmd):
        raise _reject(cmd, "command chaining is not allowed")
    if _URL_TARGET_RE.search(cmd):
        raise _reject(cmd, "commands targeting files or URLs are not allowed")
    if _EXPENSIVE_RE.search(cmd):
        raise _reject(cmd, "expensive diagnostics are disabled by policy")

    pipe = _MODIFIER_RE.search(cmd)
    if pipe:
        modifier = pipe.group(1).lower()
        if modifier in _DANGEROUS_MODIFIERS:
            raise _reject(cmd, f"output modifier '| {modifier}' can write or exfiltrate data")
        if modifier not in _BENIGN_FILTERS:
            raise _reject(cmd, f"output modifier '| {modifier}' is not allow-listed")
        base = cmd.split("|", 1)[0].strip()
    else:
        base = cmd

    if not any(p.match(base) for p in _ALLOW_LIST):
        raise _reject(base, "command is not in the read-only allow-list")
    return cmd


def _reject(command: str, reason: str) -> NetcomplyError:
    return NetcomplyError(
        f"Command rejected by cli.show policy: {reason}.",
        code=ErrorCode.COMMAND_REJECTED,
        http_status=422,
        details={"command": command},
    )
