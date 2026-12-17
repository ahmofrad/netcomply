"""Persisted network topology snapshot model."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Float, Integer
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class TopologySnapshot(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Cached network topology graph persisted across requests and restarts."""

    __tablename__ = "topology_snapshots"

    nodes_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    edges_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    built_at: Mapped[float] = mapped_column(Float, nullable=False, index=True)
    devices_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    devices_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
