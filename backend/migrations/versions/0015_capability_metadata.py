"""Administrator-managed metadata for registered capabilities."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015_capability_metadata"
down_revision: str | None = "0014_mcp_access_groups"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "capability_metadata_overrides",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("capability_name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("risk", sa.String(length=16), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "risk IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')",
            name="ck_capability_metadata_risk",
        ),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("capability_name"),
    )


def downgrade() -> None:
    op.drop_table("capability_metadata_overrides")
