"""Audit events (DATA_MODEL.md §26). Append-oriented: application code must
never update existing rows."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UUIDPrimaryKeyMixin


class AuditEvent(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_event_type", "event_type"),
        Index("ix_audit_events_actor", "actor_user_id"),
        Index("ix_audit_events_task", "task_id"),
        Index("ix_audit_events_device", "device_id"),
        Index("ix_audit_events_created_at", "created_at"),
        # Item 12: a task's audit trail is read in created_at order.
        Index("ix_audit_events_task_created_at", "task_id", "created_at"),
    )

    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    execution_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    device_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    source_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default="now()", nullable=False
    )
