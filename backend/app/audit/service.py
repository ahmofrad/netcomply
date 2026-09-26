"""Audit service (ARCHITECTURE.md §6.11). Append-oriented: insert only."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import AuditEventType
from app.core.security import redact_deep
from app.models.audit import AuditEvent


class AuditService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def record(
        self,
        event_type: AuditEventType,
        *,
        actor_user_id: uuid.UUID | None = None,
        request_id: str | None = None,
        task_id: uuid.UUID | None = None,
        execution_id: uuid.UUID | None = None,
        device_id: uuid.UUID | None = None,
        source_ip: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> AuditEvent:
        event = AuditEvent(
            event_type=event_type.value,
            actor_user_id=actor_user_id,
            request_id=request_id,
            task_id=task_id,
            execution_id=execution_id,
            device_id=device_id,
            source_ip=source_ip,
            metadata_json=redact_deep(metadata or {}),
        )
        self.session.add(event)
        await self.session.flush()
        return event
