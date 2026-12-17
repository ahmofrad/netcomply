"""Task model (DATA_MODEL.md §15-§17). Milestone 1 uses tasks to run
connectivity tests; the full task engine arrives in Milestone 2+."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import TaskStatus, TaskType
from app.models.base import Base, UUIDPrimaryKeyMixin


class Task(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "tasks"
    __table_args__ = (
        Index("ix_tasks_status", "status"),
        Index("ix_tasks_task_type", "task_type"),
        Index("ix_tasks_requester", "requester_id"),
        Index("ix_tasks_created_at", "created_at"),
        # Item 12: list filters by status and sorts by created_at.
        Index("ix_tasks_status_created_at", "status", "created_at"),
        Index("ix_tasks_parent_task_id", "parent_task_id"),
    )

    task_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default=TaskType.OBSERVE.value
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=TaskStatus.CREATED.value
    )
    requester_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    chat_session_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    parent_task_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True
    )
    original_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    intent_version: Mapped[str | None] = mapped_column(String(16), nullable=True)
    intent_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="api")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default="now()", nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default="now()", onupdate=None, nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    targets: Mapped[list[TaskTarget]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )


class TaskTarget(UUIDPrimaryKeyMixin, Base):
    """Concrete resolved targets, persisted for audit (DATA_MODEL.md §16)."""

    __tablename__ = "task_targets"

    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # NULL only for an explicitly resolved outbound MCP target (source_metadata
    # records server/tool identity); it is never treated as a device row.
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("devices.id", ondelete="RESTRICT"), nullable=True
    )
    selector_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    resolved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default="now()", nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")

    task: Mapped[Task] = relationship(back_populates="targets")


class TaskAction(UUIDPrimaryKeyMixin, Base):
    """Normalized requested capabilities (DATA_MODEL.md §17)."""

    __tablename__ = "task_actions"

    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sequence: Mapped[int] = mapped_column(nullable=False, default=0)
    capability_name: Mapped[str] = mapped_column(String(128), nullable=False)
    capability_version: Mapped[str | None] = mapped_column(String(16), nullable=True)
    parameters_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    access_type: Mapped[str] = mapped_column(String(8), nullable=False, default="read")
    risk: Mapped[str] = mapped_column(String(16), nullable=False, default="LOW")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default="now()", nullable=False
    )
