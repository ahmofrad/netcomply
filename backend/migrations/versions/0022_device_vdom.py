"""Add optional VDOM column to devices for multi-VDOM FortiGate targets.

Revision ID: 0022_device_vdom
Revises: 0021_task_parent_id
Create Date: 2026-12-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022_device_vdom"
down_revision: str | None = "0021_task_parent_id"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("devices", sa.Column("vdom", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("devices", "vdom")
