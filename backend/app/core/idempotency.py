"""Idempotency-Key handling for state-changing creation endpoints (API.md §22).

Replay safety: same key + same body returns the stored response; same key +
different body is a 409 IDEMPOTENCY_CONFLICT.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser
from app.core.errors import ErrorCode, NetcomplyError
from app.models.idempotency import IdempotencyKey


def _hash_body(body: dict[str, Any]) -> str:
    canonical = json.dumps(body, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


async def idempotency_lookup(
    session: AsyncSession,
    user: CurrentUser,
    scope: str,
    key: str | None,
    body: dict[str, Any],
) -> dict[str, Any] | None:
    """Return the stored response for a replayed key, None on first use."""
    if not key:
        return None
    result = await session.execute(
        select(IdempotencyKey).where(
            IdempotencyKey.user_id == user.id,
            IdempotencyKey.key == key,
            IdempotencyKey.endpoint_scope == scope,
        )
    )
    record = result.scalar_one_or_none()
    if record is None:
        return None
    if record.request_hash != _hash_body(body):
        raise NetcomplyError(
            "Idempotency key was already used with a different request body.",
            code=ErrorCode.IDEMPOTENCY_CONFLICT,
            http_status=409,
        )
    return record.response_json


async def idempotency_store(
    session: AsyncSession,
    user: CurrentUser,
    scope: str,
    key: str | None,
    body: dict[str, Any],
    response: dict[str, Any],
) -> None:
    if not key:
        return
    session.add(
        IdempotencyKey(
            user_id=user.id,
            key=key,
            endpoint_scope=scope,
            request_hash=_hash_body(body),
            response_json=response,
            expires_at=datetime.now(UTC) + timedelta(hours=24),
        )
    )
    await session.flush()
