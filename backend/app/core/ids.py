"""Identifier helpers (DATA_MODEL.md §3): UUIDv7 with typed API prefixes.

uuid.uuid7() is only available on Python 3.13+; v0.1 supports Python 3.12,
so an RFC 9562-compliant fallback is provided.
"""

from __future__ import annotations

import secrets
import time
import uuid


def _uuid7_fallback() -> uuid.UUID:
    """RFC 9562 §5.7 UUIDv7: 48-bit unix-epoch ms, version, variant, random."""
    ms = time.time_ns() // 1_000_000
    rand = secrets.token_bytes(10)
    data = bytearray(16)
    data[0:6] = ms.to_bytes(6, "big")
    data[6] = 0x70 | (rand[0] & 0x0F)  # version 7
    data[7] = rand[1]
    data[8] = 0x80 | (rand[2] & 0x3F)  # variant 10xx
    data[9:16] = rand[3:10]
    return uuid.UUID(bytes=bytes(data))


def new_uuid() -> uuid.UUID:
    if hasattr(uuid, "uuid7"):
        return uuid.uuid7()
    return _uuid7_fallback()


def prefixed_id(prefix: str, value: uuid.UUID) -> str:
    return f"{prefix}_{value.hex}"
