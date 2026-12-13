"""Approver notifications + chat message search support.

Revision ID: 0018_notifications
Revises: 0017_user_token_version
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018_notifications"
down_revision: str | None = "0017_user_token_version"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "notifications",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("title", sa.String(256), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("task_id", sa.Uuid(), sa.ForeignKey("tasks.id", ondelete="CASCADE"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default="now()", nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_notifications_created", "notifications", ["created_at"])
    op.create_index("ix_notifications_user", "notifications", ["user_id"])
    # Plain column + trigger-maintained FTS vector. (A generated column over
    # to_tsvector is not immutable in Postgres, so it cannot be used here.)
    op.execute("ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS search_tsv tsvector")
    op.execute(
        "CREATE OR REPLACE FUNCTION chat_messages_search_tsv() RETURNS trigger AS $$ "
        "BEGIN NEW.search_tsv := to_tsvector('simple', NEW.content); RETURN NEW; END; "
        "$$ LANGUAGE plpgsql"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_chat_messages_search_tsv ON chat_messages; "
        "CREATE TRIGGER trg_chat_messages_search_tsv BEFORE INSERT OR UPDATE OF content "
        "ON chat_messages FOR EACH ROW EXECUTE FUNCTION chat_messages_search_tsv()"
    )
    op.execute("UPDATE chat_messages SET search_tsv = to_tsvector('simple', content) WHERE search_tsv IS NULL")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_chat_messages_search ON chat_messages USING GIN (search_tsv)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_chat_messages_search")
    op.execute("DROP TRIGGER IF EXISTS trg_chat_messages_search_tsv ON chat_messages")
    op.execute("DROP FUNCTION IF EXISTS chat_messages_search_tsv()")
    op.execute("ALTER TABLE chat_messages DROP COLUMN IF EXISTS search_tsv")
    op.drop_index("ix_notifications_user", table_name="notifications")
    op.drop_index("ix_notifications_created", table_name="notifications")
    op.drop_table("notifications")
