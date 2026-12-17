"""Add topology_snapshots table so Topology loads instantly without re-sweeping.

Revision ID: 0024_topology_snapshots
Revises: 0023_knowledge_base
Create Date: 2026-12-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0024_topology_snapshots"
down_revision: str | None = "0023_knowledge_base"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "topology_snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("nodes_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("edges_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("built_at", sa.Float(), nullable=False),
        sa.Column("devices_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("devices_failed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_topology_snapshots_built_at", "topology_snapshots", ["built_at"])


def downgrade() -> None:
    op.drop_index("ix_topology_snapshots_built_at", table_name="topology_snapshots")
    op.drop_table("topology_snapshots")
