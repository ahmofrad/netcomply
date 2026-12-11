"""Add a token version so a password reset invalidates existing sessions."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017_user_token_version"
down_revision: str | None = "0016_netbox_inventory_import"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("token_version", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("users", "token_version")
