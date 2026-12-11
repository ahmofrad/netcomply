"""Serialize MCP server deletion against creation of its task-history targets."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@asynccontextmanager
async def lock_mcp_server_lifecycle(
    session: AsyncSession, server_id: uuid.UUID
) -> AsyncIterator[None]:
    """Hold a transaction-scoped PostgreSQL advisory lock.

    TaskTarget intentionally keeps immutable JSON lineage rather than a restrictive
    FK to a registry object that may be disabled. Both target creation and deletion
    must share this lock: a pre-delete history SELECT alone is not sufficient.
    The caller's transaction must include the subsequent history write or delete.
    """
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:identity, 0))"),
        {"identity": f"netcomply:mcp-server-lifecycle:{server_id}"},
    )
    yield
