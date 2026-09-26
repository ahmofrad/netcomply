"""In-memory sliding-window rate limiting (SECURITY.md §19).

Single-process scope matches the v0.1 in-process runner (ADR-0007); a shared
limiter arrives with distributed workers.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque

from fastapi import Request

from app.core.config import get_settings
from app.core.errors import ErrorCode, NetcomplyError

_buckets: dict[str, deque[float]] = defaultdict(deque)


def check_rate_limit(key: str, per_minute: int) -> None:
    now = time.monotonic()
    bucket = _buckets[key]
    while bucket and bucket[0] <= now - 60:
        bucket.popleft()
    if len(bucket) >= per_minute:
        raise NetcomplyError(
            "Rate limit exceeded. Try again shortly.",
            code=ErrorCode.RATE_LIMITED,
            http_status=429,
        )
    bucket.append(now)


def rate_limit(scope: str, per_minute: int | None = None):
    """Dependency factory for sensitive endpoints (login, chat, device test)."""

    async def limiter(request: Request) -> None:
        limit = per_minute or get_settings().rate_limit_per_minute
        client = request.client.host if request.client else "unknown"
        check_rate_limit(f"{scope}:{client}", limit)

    return limiter


def reset_rate_limits() -> None:
    """Test hook."""
    _buckets.clear()
