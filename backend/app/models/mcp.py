"""Administrator-governed outbound MCP connections (API.md §18b).

Tokens are encrypted application secrets. Cached tool descriptors are untrusted
remote data, never executable authority: only explicitly allowed names are used.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Boolean, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class McpGroup(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Local access group; grants never replace the user's role permissions."""

    __tablename__ = "mcp_groups"
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class McpGroupMember(Base):
    __tablename__ = "mcp_group_members"
    __table_args__ = (UniqueConstraint("group_id", "user_id", name="uq_mcp_group_members"),)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mcp_groups.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )


class McpServerGroupGrant(Base):
    __tablename__ = "mcp_server_group_grants"
    __table_args__ = (UniqueConstraint("server_id", "group_id", name="uq_mcp_server_groups"),)
    server_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True
    )
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mcp_groups.id", ondelete="CASCADE"), primary_key=True
    )


class McpUserPreference(Base):
    __tablename__ = "mcp_user_preferences"
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    server_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class McpServer(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "mcp_servers"

    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    url: Mapped[str] = mapped_column(String(512), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    verify_tls: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    encrypted_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    allowed_tools_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
