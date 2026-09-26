"""Policy models (v0.4, PRD §8.3/§42). A policy is persistent desired state:
evaluate on a schedule, record findings (drift), remediate through normal
approval-gated tasks (ADR-0006/TASK_LIFECYCLE §20)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Policy(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "policies"

    name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    target_selector: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    # {"capability": "interface.unused_ports", "parameters": {"min_days": 30}}
    condition_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    # Optional remediation: {"capability": "interface.shutdown"}
    remediation_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # v0.4: remediation always requires approval (ADR-0004).
    remediation_mode: Mapped[str] = mapped_column(
        String(24), nullable=False, default="approval_required"
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    schedule_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=3600)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    findings: Mapped[list[Finding]] = relationship(
        back_populates="policy", cascade="all, delete-orphan"
    )


class PolicyRun(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "policy_runs"
    __table_args__ = (Index("ix_policy_runs_policy", "policy_id"),)

    policy_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("policies.id", ondelete="CASCADE"), nullable=False
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="RUNNING")
    trigger: Mapped[str] = mapped_column(String(16), nullable=False, default="scheduled")
    devices_evaluated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    findings_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True
    )
    error_summary: Mapped[str | None] = mapped_column(String(512), nullable=True)


class Finding(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "findings"
    __table_args__ = (
        Index("ix_findings_policy", "policy_id"),
        Index("ix_findings_status", "status"),
    )

    policy_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("policies.id", ondelete="CASCADE"), nullable=False
    )
    policy_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("policy_runs.id", ondelete="SET NULL"), nullable=True
    )
    device_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), nullable=False
    )
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False, default="interface")
    resource_id: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="OPEN")
    detail_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    policy: Mapped[Policy] = relationship(back_populates="findings")
