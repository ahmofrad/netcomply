"""Camera and NVR monitoring evidence, links, thresholds, and host cooldowns."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UUIDPrimaryKeyMixin


class CameraObservation(UUIDPrimaryKeyMixin, Base):
    """One camera/NVR sweep observation. Rows are append-only history."""

    __tablename__ = "camera_observations"
    __table_args__ = (
        Index("ix_camera_observations_device_observed", "device_id", "observed_at"),
    )

    device_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), nullable=False
    )
    collection_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("collection_runs.id", ondelete="SET NULL"), nullable=True
    )
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    health: Mapped[str | None] = mapped_column(String(32), nullable=True)
    uptime_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    current_time: Mapped[str | None] = mapped_column(String(128), nullable=True)
    cpu_usage_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    memory_usage_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    storage_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    storage_problems: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stream_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    enabled_stream_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cert_not_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    health_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    streams_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    storage_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    checks_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    unread_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    recording_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    channels_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    retention_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    changes_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default="now()", nullable=False
    )


class CameraLink(UUIDPrimaryKeyMixin, Base):
    """A camera that records to an NVR, or a parent-child channel link."""

    __tablename__ = "camera_links"
    __table_args__ = (
        UniqueConstraint("camera_id", "nvr_id", name="uq_camera_links_camera_nvr"),
        Index("ix_camera_links_nvr", "nvr_id"),
        Index("ix_camera_links_status", "status"),
    )

    camera_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), nullable=False
    )
    nvr_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), nullable=False
    )
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="netbox")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="confirmed")
    channel_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    evidence_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default="now()", nullable=False
    )


class CameraThreshold(UUIDPrimaryKeyMixin, Base):
    """Per-scope camera check threshold override (global, site, or device)."""

    __tablename__ = "camera_thresholds"
    __table_args__ = (
        UniqueConstraint("scope_key", name="uq_camera_thresholds_scope"),
        Index("ix_camera_thresholds_site", "site_id"),
        Index("ix_camera_thresholds_device", "device_id"),
    )

    scope_key: Mapped[str] = mapped_column(String(96), nullable=False)
    site_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sites.id", ondelete="CASCADE"), nullable=True
    )
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), nullable=True
    )
    thresholds_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default="now()", nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default="now()", nullable=False
    )


class CameraHostCooldown(Base):
    """Database-shared authentication cooldown for one camera/NVR host."""

    __tablename__ = "camera_host_cooldowns"

    host: Mapped[str] = mapped_column(String(255), primary_key=True)
    blocked_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    last_failure_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_device_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("devices.id", ondelete="SET NULL"), nullable=True
    )
