"""Secret redaction for logs, API payloads and AI context (SECURITY.md §17).

Anything that can reach a log line, an API response, an audit record or an
LLM prompt should pass through these helpers first.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

REDACTED = "[REDACTED]"

# Keys whose values are always secrets regardless of content.
SENSITIVE_KEYS = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "enable_secret",
        "token",
        "access_token",
        "refresh_token",
        "api_key",
        "apikey",
        "private_key",
        "encrypted_secret_blob",
        "encrypted_enable_secret",
        "authorization",
        "secret_encryption_key",
        "community",
    }
)


def _mask_quoted(match: re.Match[str]) -> str:
    value = match.group(2)
    if value.startswith('"'):
        masked = json.dumps(REDACTED)
    elif value.startswith("'"):
        masked = f"'{REDACTED}'"
    else:
        masked = REDACTED
    return match.group(1) + masked


# Cisco and RouterOS config/output patterns that embed secrets. Order matters.
_LINE_PATTERNS: list[tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]]] = [
    (re.compile(r"(snmp-server community\s+)\S+", re.IGNORECASE), r"\1" + REDACTED),
    (re.compile(r"(tacacs-server (?:host \S+ )?key\s+)\S+", re.IGNORECASE), r"\1" + REDACTED),
    (re.compile(r"(radius-server host \S+.*key\s+)\S+", re.IGNORECASE), r"\1" + REDACTED),
    (
        re.compile(r"(username\s+\S+\s+(?:secret|password)\s+\d?\s*)\S+", re.IGNORECASE),
        r"\1" + REDACTED,
    ),
    (re.compile(r"(enable (?:secret|password)\s+\d?\s*)\S+", re.IGNORECASE), r"\1" + REDACTED),
    (re.compile(r"((?:pre-shared-key|psk)\s+)\S+", re.IGNORECASE), r"\1" + REDACTED),
    # RouterOS export values use key=value, including hyphenated keys such as
    # preshared-key, wpa2-pre-shared-key, and private-key.
    (
        re.compile(
            r"\b((?:wpa2?-)?(?:pre-shared-key|pre-?shared-key|preshared-key|"
            r"wpa2-psk|wpa-psk|private-key)\s*[=:]\s*)"
            r"(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s,;\"'}]+)",
            re.IGNORECASE,
        ),
        _mask_quoted,
    ),
    (
        re.compile(
            r"\b((?:snmp[-_])?community\s*[=:]\s*)"
            r"(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s,;\"'}]+)",
            re.IGNORECASE,
        ),
        _mask_quoted,
    ),
    # RouterOS /export writes SNMP communities as name= inside a /snmp block.
    (
        re.compile(r"(?ms)^(/snmp community[^\n]*\n)(.*?)(?=^/|\Z)"),
        lambda match: match.group(1)
        + re.sub(
            r"(\bname=)(\"(?:\\.|[^\"\\])*\"|'[^']*'|\S+)",
            _mask_quoted,
            match.group(2),
        ),
    ),
    # Driver/DB exceptions are not necessarily Cisco configuration. Mask
    # structured key/value secrets and URL userinfo before persisting them.
    (
        re.compile(
            r"\b(" + "|".join(re.escape(key) for key in sorted(SENSITIVE_KEYS)) + r")"
            r"[\"']?\s*[:=]\s*(?:Bearer\s+)?"
            r"(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s,;\"'}]+)",
            re.IGNORECASE,
        ),
        lambda match: (
            match.group(0)[: match.start(2) - match.start(0)]
            + (
                json.dumps(REDACTED)
                if match.group(2).startswith('"')
                else f"'{REDACTED}'"
                if match.group(2).startswith("'")
                else REDACTED
            )
        ),
    ),
    (re.compile(r"(://[^:/\s]+:)[^@\s]+(@)"), r"\1" + REDACTED + r"\2"),
]


def redact_text(text: str) -> str:
    """Mask secrets embedded in device configuration or command output."""
    out = text
    for pattern, repl in _LINE_PATTERNS:
        out = pattern.sub(repl, out)
    return out


def redact_value(key: str, value: Any) -> Any:
    if isinstance(value, str) and key.lower() in SENSITIVE_KEYS:
        return REDACTED
    if isinstance(value, str):
        return redact_text(value)
    return redact_deep(value)


def redact_deep(obj: Any) -> Any:
    """Recursively redact mappings/sequences by key name and text content."""
    if isinstance(obj, Mapping):
        return {k: redact_value(str(k), v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, Sequence)) and not isinstance(obj, (str, bytes)):
        return [redact_deep(v) for v in obj]
    if isinstance(obj, str):
        return redact_text(obj)
    return obj
