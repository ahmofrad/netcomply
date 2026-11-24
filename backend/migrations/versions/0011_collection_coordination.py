"""Collection ownership and collection/write device coordination.

Revision ID: 0011_collection_coordination
Revises: 0010_collection_evidence
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011_collection_coordination"
down_revision: str | None = "0010_collection_evidence"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "collection_leases",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("singleton", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("owner", sa.String(128), nullable=False),
        sa.Column("acquired_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["collection_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id"),
        sa.UniqueConstraint("singleton", name="uq_collection_lease_singleton"),
    )
    op.create_index("ix_collection_lease_expiry", "collection_leases", ["expires_at"])
    # A collection row shares the device_locks exclusion boundary. These
    # references are intentionally optional for collection-owned read locks;
    # write executions continue to supply both and their behavior is unchanged.
    op.alter_column("device_locks", "execution_id", nullable=True)
    op.alter_column("device_locks", "task_id", nullable=True)
    op.add_column("device_locks", sa.Column("collection_run_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_device_locks_collection_run",
        "device_locks",
        "collection_runs",
        ["collection_run_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.execute("DELETE FROM device_locks WHERE execution_id IS NULL OR task_id IS NULL")
    op.alter_column("device_locks", "task_id", nullable=False)
    op.alter_column("device_locks", "execution_id", nullable=False)
    op.drop_constraint("fk_device_locks_collection_run", "device_locks", type_="foreignkey")
    op.drop_column("device_locks", "collection_run_id")
    op.drop_index("ix_collection_lease_expiry", table_name="collection_leases")
    op.drop_table("collection_leases")
