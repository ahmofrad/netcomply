"""Camera follow-ups: history, recording, links, thresholds, shared cooldowns.

Revision ID: 0029_camera_followups
Down revision: 0028_camera_monitoring
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0029_camera_followups"
down_revision: str | None = "0028_camera_monitoring"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "camera_observations",
        sa.Column("recording_json", JSONB(), nullable=True),
    )
    op.add_column(
        "camera_observations",
        sa.Column("channels_json", JSONB(), nullable=False, server_default="[]"),
    )
    op.add_column(
        "camera_observations",
        sa.Column("retention_json", JSONB(), nullable=True),
    )
    op.add_column(
        "camera_observations",
        sa.Column("changes_json", JSONB(), nullable=False, server_default="[]"),
    )
    op.add_column(
        "camera_links",
        sa.Column("status", sa.String(length=16), nullable=False, server_default="confirmed"),
    )
    op.add_column(
        "camera_links",
        sa.Column("channel_id", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "camera_links",
        sa.Column("evidence_json", JSONB(), nullable=False, server_default="{}"),
    )
    op.create_index("ix_camera_links_status", "camera_links", ["status"])

    op.create_table(
        "camera_thresholds",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("scope_key", sa.String(length=96), nullable=False),
        sa.Column(
            "site_id",
            sa.UUID(),
            sa.ForeignKey("sites.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "device_id",
            sa.UUID(),
            sa.ForeignKey("devices.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("thresholds_json", JSONB(), nullable=False, server_default="{}"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("scope_key", name="uq_camera_thresholds_scope"),
    )
    op.create_index("ix_camera_thresholds_site", "camera_thresholds", ["site_id"])
    op.create_index("ix_camera_thresholds_device", "camera_thresholds", ["device_id"])

    op.create_table(
        "camera_host_cooldowns",
        sa.Column("host", sa.String(length=255), primary_key=True),
        sa.Column("blocked_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("failure_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("last_failure_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "last_device_id",
            sa.UUID(),
            sa.ForeignKey("devices.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_table("camera_host_cooldowns")
    op.drop_index("ix_camera_thresholds_device", table_name="camera_thresholds")
    op.drop_index("ix_camera_thresholds_site", table_name="camera_thresholds")
    op.drop_table("camera_thresholds")
    op.drop_index("ix_camera_links_status", table_name="camera_links")
    op.drop_column("camera_links", "evidence_json")
    op.drop_column("camera_links", "channel_id")
    op.drop_column("camera_links", "status")
    op.drop_column("camera_observations", "changes_json")
    op.drop_column("camera_observations", "retention_json")
    op.drop_column("camera_observations", "channels_json")
    op.drop_column("camera_observations", "recording_json")
