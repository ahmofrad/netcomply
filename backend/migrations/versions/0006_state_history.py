"""Interface state history + collection runs (v0.2).

Revision ID: 0006_state_history
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_state_history"
down_revision: str | None = "0005_idempotency"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "collection_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("trigger", sa.String(length=16), nullable=False),
        sa.Column("devices_total", sa.Integer(), nullable=False),
        sa.Column("devices_succeeded", sa.Integer(), nullable=False),
        sa.Column("devices_failed", sa.Integer(), nullable=False),
        sa.Column("error_summary", sa.String(length=512), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "interface_state_current",
        sa.Column("device_id", sa.Uuid(), nullable=False),
        sa.Column("interface_name", sa.String(length=128), nullable=False),
        sa.Column("short_name", sa.String(length=64), nullable=False),
        sa.Column("admin_status", sa.String(length=16), nullable=False),
        sa.Column("oper_status", sa.String(length=16), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=True),
        sa.Column("access_vlan", sa.Integer(), nullable=True),
        sa.Column("description", sa.String(length=256), nullable=True),
        sa.Column("is_uplink", sa.Boolean(), nullable=False),
        sa.Column("is_port_channel_member", sa.Boolean(), nullable=False),
        sa.Column("state_since", sa.DateTime(timezone=True), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["device_id"], ["devices.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("device_id", "interface_name"),
    )
    op.create_index("ix_iface_current_oper", "interface_state_current", ["oper_status"])
    op.create_index("ix_iface_current_state_since", "interface_state_current", ["state_since"])
    op.create_table(
        "interface_state_history",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("device_id", sa.Uuid(), nullable=False),
        sa.Column("interface_name", sa.String(length=128), nullable=False),
        sa.Column("admin_status", sa.String(length=16), nullable=False),
        sa.Column("oper_status", sa.String(length=16), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("collection_run_id", sa.Uuid(), nullable=True),
        sa.Column("detail_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.ForeignKeyConstraint(["collection_run_id"], ["collection_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["device_id"], ["devices.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_iface_history_device", "interface_state_history", ["device_id"])
    op.create_index("ix_iface_history_observed", "interface_state_history", ["observed_at"])


def downgrade() -> None:
    op.drop_table("interface_state_history")
    op.drop_table("interface_state_current")
    op.drop_table("collection_runs")
