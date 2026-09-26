"""Runbook models (v0.3, PRD §42). Runbooks are saved task templates that
instantiate Tasks through the existing pipeline (ADR-0006) — never a second
execution engine."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Runbook(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "runbooks"

    name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    target_selector: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    actions: Mapped[list[RunbookAction]] = relationship(
        back_populates="runbook",
        cascade="all, delete-orphan",
        order_by="RunbookAction.sequence",
    )


class RunbookAction(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "runbook_actions"
    __table_args__ = (Index("ix_runbook_actions_runbook", "runbook_id"),)

    runbook_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runbooks.id", ondelete="CASCADE"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    capability_name: Mapped[str] = mapped_column(String(128), nullable=False)
    # Parameters may contain {{variable}} placeholders substituted at launch.
    parameters_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    runbook: Mapped[Runbook] = relationship(back_populates="actions")
