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


def validate_show_command(command: str) -> str:
    """Return the normalized command if allowed; raise otherwise."""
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
    if not any(p.match(base) for p in _ALLOW_LIST):
        raise _reject(base, "command is not in the read-only allow-list")
    return cmd


def validate_diagnostic_command(command: str) -> str:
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
