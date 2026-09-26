"""Local user account parsing for Cisco IOS/IOS-XE configs (CAPABILITIES).

Returns normalized accounts only — credential material is never included.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_USERNAME_RE = re.compile(r"^username\s+(\S+)(.*)$", re.IGNORECASE)
_PRIVILEGE_RE = re.compile(r"privilege\s+(\d+)", re.IGNORECASE)
_SECRET_NUM_RE = re.compile(r"secret\s+(\d+)", re.IGNORECASE)
_ALGO_TYPE_RE = re.compile(r"algorithm-type\s+(\w+)", re.IGNORECASE)


@dataclass(frozen=True)
class LocalUser:
    username: str
    privilege: int
    secret_type: str | None


def parse_local_users(running_config: str) -> list[LocalUser]:
    users: list[LocalUser] = []
    seen: set[str] = set()
    for line in running_config.splitlines():
        stripped = line.strip()
        match = _USERNAME_RE.match(stripped)
        if not match:
            continue
        username, rest = match.groups()
        if username in seen:
            continue
        seen.add(username)
        priv = _PRIVILEGE_RE.search(rest)
        # Prefer the numeric secret encoding (5/8/9); fall back to the
        # algorithm-type keyword on newer IOS-XE syntax.
        secret_num = _SECRET_NUM_RE.search(rest)
        algo = _ALGO_TYPE_RE.search(rest)
        secret_type = secret_num.group(1) if secret_num else (algo.group(1) if algo else None)
        users.append(
            LocalUser(
                username=username,
                privilege=int(priv.group(1)) if priv else 1,
                secret_type=secret_type,
            )
        )
    return users
