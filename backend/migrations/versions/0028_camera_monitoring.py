"""Add camera/NVR monitoring evidence, links, filters, and the nvr role.

Revision ID: 0028_camera_monitoring
Down revision: 0027_device_role_camera
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0028_camera_monitoring"
down_revision: str | None = "0027_device_role_camera"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ROLES = (
    "core",
    "distribution",
    "access",
    "edge",
    "firewall",
    "wireless_controller",
    "load_balancer",
    "storage",
    "server",
    "camera",
    "nvr",
    "out_of_band",
)
_PREVIOUS_ROLES = tuple(role for role in _ROLES if role != "nvr")


def upgrade() -> None:
    op.drop_constraint("ck_devices_role_enum", "devices", type_="check")
    op.create_check_constraint(
        "ck_devices_role_enum",
        "devices",
        sa.text(f"role IS NULL OR role IN {_ROLES}"),
    )
    op.add_column("collection_runs", sa.Column("filters_json", JSONB(), nullable=True))
    op.create_table(
        "camera_observations",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "device_id",
            sa.UUID(),
            sa.ForeignKey("devices.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "collection_run_id",
            sa.UUID(),
            sa.ForeignKey("collection_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("health", sa.String(length=32), nullable=True),
        sa.Column("uptime_seconds", sa.Integer(), nullable=True),
        sa.Column("current_time", sa.String(length=128), nullable=True),
        sa.Column("cpu_usage_percent", sa.Float(), nullable=True),
        sa.Column("memory_usage_percent", sa.Float(), nullable=True),
        sa.Column("storage_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("storage_problems", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("stream_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("enabled_stream_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cert_not_after", sa.DateTime(timezone=True), nullable=True),
        sa.Column("health_json", JSONB(), nullable=True),
        sa.Column("streams_json", JSONB(), nullable=False, server_default="[]"),
        sa.Column("storage_json", JSONB(), nullable=False, server_default="[]"),
        sa.Column("checks_json", JSONB(), nullable=False, server_default="[]"),
        sa.Column("unread_json", JSONB(), nullable=False, server_default="[]"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_camera_observations_device_observed",
        "camera_observations",
        ["device_id", "observed_at"],
    )
    op.create_table(
        "camera_links",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "camera_id",
            sa.UUID(),
            sa.ForeignKey("devices.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "nvr_id",
            sa.UUID(),
            sa.ForeignKey("devices.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source", sa.String(length=32), nullable=False, server_default="netbox"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("camera_id", "nvr_id", name="uq_camera_links_camera_nvr"),
    )
    op.create_index("ix_camera_links_nvr", "camera_links", ["nvr_id"])


def downgrade() -> None:
    op.drop_index("ix_camera_links_nvr", table_name="camera_links")
    op.drop_table("camera_links")
    op.drop_index("ix_camera_observations_device_observed", table_name="camera_observations")
    op.drop_table("camera_observations")
    op.drop_column("collection_runs", "filters_json")
    conn = op.get_bind()
    conn.execute(sa.text("UPDATE devices SET role = NULL WHERE role = 'nvr'"))
    op.drop_constraint("ck_devices_role_enum", "devices", type_="check")
    op.create_check_constraint(
        "ck_devices_role_enum",
        "devices",
        sa.text(f"role IS NULL OR role IN {_PREVIOUS_ROLES}"),
    )
