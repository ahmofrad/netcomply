"""Notification delivery prefs, approval delegations, and list indexes.

Revision ID: 0019_delivery_delegation_scale
Revises: 0018_notifications
Create Date: 2026-12-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019_delivery_delegation_scale"
down_revision: str | None = "0018_notifications"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("notify_email", sa.Boolean(), nullable=False, server_default="true"),
    )
    op.add_column("users", sa.Column("notify_webhook_url", sa.String(1024), nullable=True))

    op.add_column(
        "approvals",
        sa.Column(
            "delegated_from_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_table(
        "approval_delegations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "delegator_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "delegate_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default="now()", nullable=False),
    )
    op.create_index("ix_approval_delegations_delegator", "approval_delegations", ["delegator_id"])
    op.create_index("ix_approval_delegations_delegate", "approval_delegations", ["delegate_id"])

    # Item 12: composite indexes for the list and detail hot paths.
    op.create_index("ix_tasks_status_created_at", "tasks", ["status", "created_at"])
    op.create_index(
        "ix_chat_messages_session_created", "chat_messages", ["session_id", "created_at"]
    )
    op.create_index("ix_notifications_user_created", "notifications", ["user_id", "created_at"])
    op.create_index(
        "ix_audit_events_task_created_at", "audit_events", ["task_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_audit_events_task_created_at", table_name="audit_events")
    op.drop_index("ix_notifications_user_created", table_name="notifications")
    op.drop_index("ix_chat_messages_session_created", table_name="chat_messages")
    op.drop_index("ix_tasks_status_created_at", table_name="tasks")
    op.drop_index("ix_approval_delegations_delegate", table_name="approval_delegations")
    op.drop_index("ix_approval_delegations_delegator", table_name="approval_delegations")
    op.drop_table("approval_delegations")
    op.drop_column("approvals", "delegated_from_user_id")
    op.drop_column("users", "notify_webhook_url")
    op.drop_column("users", "notify_email")
