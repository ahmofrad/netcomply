"""Persist interface shutdown block reasons in current state and history.

Revision ID: 0026_iface_block_reason
Down revision: 0025_device_role_server

RouterOS topology and tunnel membership reasons were only in live driver
results. Store them with collected interface state and transition history so
planning, observations, and audit evidence keep the reason.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0026_iface_block_reason"
down_revision: str | None = "0025_device_role_server"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "interface_state_current",
        sa.Column("shutdown_block_reason", sa.String(length=256), nullable=True),
    )
    op.add_column(
        "interface_state_history",
        sa.Column("shutdown_block_reason", sa.String(length=256), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("interface_state_history", "shutdown_block_reason")
    op.drop_column("interface_state_current", "shutdown_block_reason")
