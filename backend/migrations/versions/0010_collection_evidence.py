"""Per-device collection-stage evidence and partial coverage.

Revision ID: 0010_collection_evidence
Revises: 0009_ldap
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010_collection_evidence"
down_revision: str | None = "0009_ldap"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "collection_runs",
        sa.Column("devices_partial", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_table(
        "device_collection_states",
        sa.Column("device_id", sa.Uuid(), nullable=False),
        sa.Column("stage", sa.String(16), nullable=False),
        sa.Column("latest_run_id", sa.Uuid(), nullable=True),
        sa.Column("last_attempted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_succeeded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="NEVER_COLLECTED"),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("error_message", sa.String(512), nullable=True),
        sa.ForeignKeyConstraint(["device_id"], ["devices.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["latest_run_id"], ["collection_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("device_id", "stage"),
        sa.CheckConstraint("stage IN ('FACTS', 'INTERFACES')", name="ck_collection_stage"),
        sa.CheckConstraint(
            "status IN ('NEVER_COLLECTED', 'RUNNING', 'SUCCESS', 'PARTIAL', 'FAILED')",
            name="ck_device_collection_status",
        ),
    )
    op.create_index(
        "ix_device_collection_state_run",
        "device_collection_states",
        ["latest_run_id"],
    )
    op.execute(
        """
        INSERT INTO device_collection_states (device_id, stage, status)
        SELECT devices.id, stages.stage, 'NEVER_COLLECTED'
        FROM devices
        CROSS JOIN (VALUES ('FACTS'), ('INTERFACES')) AS stages(stage)
        """
    )


def downgrade() -> None:
    op.drop_index("ix_device_collection_state_run", table_name="device_collection_states")
    op.drop_table("device_collection_states")
    op.drop_column("collection_runs", "devices_partial")
