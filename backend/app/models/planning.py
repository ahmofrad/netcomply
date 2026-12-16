"""Change planning and approval models (DATA_MODEL.md §19-§21).

Plans are versioned and immutable after approval; approvals bind to an exact
plan version. Replanning supersedes; old approvals never authorize new plans.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import ChangeItemStatus, ChangePlanStatus
from app.models.base import Base, UUIDPrimaryKeyMixin


class ChangePlan(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "change_plans"
    __table_args__ = (UniqueConstraint("task_id", "version", name="uq_change_plans_task_version"),)

    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default=ChangePlanStatus.DRAFT.value
    )
    risk: Mapped[str] = mapped_column(String(16), nullable=False, default="LOW")
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default="now()", nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    items: Mapped[list[ChangeItem]] = relationship(
        back_populates="plan", cascade="all, delete-orphan"
    )


class ChangeItem(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "change_items"
    __table_args__ = (Index("ix_change_items_plan", "change_plan_id"),)

    change_plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("change_plans.id", ondelete="CASCADE"), nullable=False
    )
    device_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("devices.id", ondelete="RESTRICT"), nullable=False
    )
    action_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("task_actions.id", ondelete="SET NULL"), nullable=True
    )
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(128), nullable=False)
    capability_name: Mapped[str] = mapped_column(String(128), nullable=False)
    before_state_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    proposed_state_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    prechecks_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    risk: Mapped[str] = mapped_column(String(16), nullable=False, default="MEDIUM")
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default=ChangeItemStatus.PLANNED.value
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    rollback_metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default="now()", nullable=False
    )

    plan: Mapped[ChangePlan] = relationship(back_populates="items")


class Approval(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "approvals"
    __table_args__ = (Index("ix_approvals_task", "task_id"),)

    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    change_plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("change_plans.id", ondelete="CASCADE"), nullable=False
    )
    plan_version: Mapped[int] = mapped_column(Integer, nullable=False)
    approver_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # Set when an active delegate acts on an approver's behalf (Item 11).
    delegated_from_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default="now()", nullable=False
    )


class ApprovalDelegation(UUIDPrimaryKeyMixin, Base):
    """An approver names a backup approver for a date range (Item 11)."""

    __tablename__ = "approval_delegations"
    __table_args__ = (
        Index("ix_approval_delegations_delegator", "delegator_id"),
        Index("ix_approval_delegations_delegate", "delegate_id"),
    )

    delegator_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    delegate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default="now()", nullable=False
    )
