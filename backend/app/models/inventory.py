"""Inventory model (DATA_MODEL.md §9-§12).

v0.1 uniqueness: hostname unique (case-insensitive), management_ip unique.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import ConnectivityStatus, SecretProviderType
from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Site(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A physical or logical site devices belong to (DATA_MODEL.md §9.2).

    Replaces the free-text `devices.site` string: sites are first-class
    objects so they can carry a description and be managed (CRUD) without
    touching device rows. Deleting a site nulls devices' site_id — devices
    are never deleted by site removal.
    """

    __tablename__ = "sites"

    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class Device(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "devices"
    __table_args__ = (
        Index("uq_devices_hostname_ci", func.lower("hostname"), unique=True),
        Index("ix_devices_site_id", "site_id"),
        Index("ix_devices_role", "role"),
        Index("ix_devices_enabled", "enabled"),
    )

    hostname: Mapped[str] = mapped_column(String(253), nullable=False)
    management_ip: Mapped[str] = mapped_column(INET, unique=True, nullable=False)
    vendor: Mapped[str] = mapped_column(String(32), nullable=False)
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    serial_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    os_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    device_type: Mapped[str] = mapped_column(String(32), nullable=False, default="switch")
    role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    location: Mapped[str | None] = mapped_column(String(256), nullable=True)
    vdom: Mapped[str | None] = mapped_column(String(64), nullable=True)
    site_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sites.id", ondelete="SET NULL"), nullable=True
    )
    site: Mapped[Site | None] = relationship(lazy="selectin")
    transport_type: Mapped[str] = mapped_column(String(16), nullable=False, default="ssh")
    transport_port: Mapped[int] = mapped_column(Integer, nullable=False, default=22)
    credential_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("credential_profiles.id", ondelete="SET NULL"), nullable=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    protected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    protected_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    connectivity_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=ConnectivityStatus.UNKNOWN.value
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    facts_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    host_keys: Mapped[list[DeviceHostKey]] = relationship(
        back_populates="device", cascade="all, delete-orphan"
    )
    tags: Mapped[list[Tag]] = relationship(secondary="device_tags", back_populates="devices")


class DeviceHostKey(UUIDPrimaryKeyMixin, Base):
    """TOFU host key fingerprints (DATA_MODEL.md §9.1, SECURITY.md §10.1)."""

    __tablename__ = "device_host_keys"

    device_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    key_type: Mapped[str] = mapped_column(String(32), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(128), nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    enrolled_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default="now()", nullable=False
    )

    device: Mapped[Device] = relationship(back_populates="host_keys")

    __table_args__ = (
        Index("uq_device_host_keys_device_keytype", "device_id", "key_type", unique=True),
    )


class Tag(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "tags"

    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default="now()", nullable=False
    )

    devices: Mapped[list[Device]] = relationship(secondary="device_tags", back_populates="tags")


class DeviceTag(Base):
    __tablename__ = "device_tags"

    device_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True
    )


class CredentialProfile(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Metadata + encrypted secret material (DATA_MODEL.md §12).

    Never serialize encrypted blobs through the API.
    """

    __tablename__ = "credential_profiles"

    name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    provider_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default=SecretProviderType.DATABASE_ENCRYPTED.value
    )
    secret_reference: Mapped[str | None] = mapped_column(String(512), nullable=True)
    encrypted_secret_blob: Mapped[str | None] = mapped_column(Text, nullable=True)
    encrypted_enable_secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    username_hint: Mapped[str | None] = mapped_column(String(128), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
