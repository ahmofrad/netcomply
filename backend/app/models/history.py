"""Interface state history models (v0.2, PRD §42).

Two tables with different jobs:
- interface_state_current: latest known state per (device, interface) with
  state_since — the timestamp of the last admin/oper change.
- interface_state_history: append-only transition log for audit/trending.

Honesty rule (PRD §25): state_since is only as old as actual evidence.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.enums import CollectionStage, DeviceCollectionStatus
from app.models.base import Base, UUIDPrimaryKeyMixin


class DeviceCollectionState(Base):
    """Last attempt and last good evidence for one device collection stage."""

    __tablename__ = "device_collection_states"
    __table_args__ = (Index("ix_device_collection_state_run", "latest_run_id"),)

    device_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True
    )
    stage: Mapped[CollectionStage] = mapped_column(String(16), primary_key=True)
    latest_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("collection_runs.id", ondelete="SET NULL"), nullable=True
    )
    last_attempted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_succeeded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status: Mapped[DeviceCollectionStatus] = mapped_column(
        String(16), nullable=False, default=DeviceCollectionStatus.NEVER_COLLECTED
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(512), nullable=True)


class InterfaceStateCurrent(Base):
    __tablename__ = "interface_state_current"
    __table_args__ = (
        Index("ix_iface_current_oper", "oper_status"),
        Index("ix_iface_current_state_since", "state_since"),
    )

    device_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True
    )
    interface_name: Mapped[str] = mapped_column(String(128), primary_key=True)
    short_name: Mapped[str] = mapped_column(String(64), nullable=False)
    admin_status: Mapped[str] = mapped_column(String(16), nullable=False)
    oper_status: Mapped[str] = mapped_column(String(16), nullable=False)
    mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    access_vlan: Mapped[int | None] = mapped_column(Integer, nullable=True)
    description: Mapped[str | None] = mapped_column(String(256), nullable=True)
    is_uplink: Mapped[bool] = mapped_column(nullable=False, default=False)
    is_port_channel_member: Mapped[bool] = mapped_column(nullable=False, default=False)
    shutdown_block_reason: Mapped[str | None] = mapped_column(String(256), nullable=True)
    state_since: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class InterfaceStateHistory(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "interface_state_history"
    __table_args__ = (
        Index("ix_iface_history_device", "device_id"),
        Index("ix_iface_history_observed", "observed_at"),
    )

    device_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), nullable=False
    )
    interface_name: Mapped[str] = mapped_column(String(128), nullable=False)
    admin_status: Mapped[str] = mapped_column(String(16), nullable=False)
    oper_status: Mapped[str] = mapped_column(String(16), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    collection_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("collection_runs.id", ondelete="SET NULL"), nullable=True
    )
    shutdown_block_reason: Mapped[str | None] = mapped_column(String(256), nullable=True)
    detail_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)


class CollectionRun(UUIDPrimaryKeyMixin, Base):
    """One row per collector sweep — evidence coverage for time-based queries."""

    __tablename__ = "collection_runs"

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    trigger: Mapped[str] = mapped_column(String(16), nullable=False, default="scheduled")
    devices_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    devices_succeeded: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    devices_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    devices_partial: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_summary: Mapped[str | None] = mapped_column(String(512), nullable=True)
    filters_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
