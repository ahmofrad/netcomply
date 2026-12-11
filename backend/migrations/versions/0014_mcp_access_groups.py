"""MCP access groups, membership, and per-user connection preferences."""

from collections.abc import Sequence
import uuid

import sqlalchemy as sa
from alembic import op

revision: str = "0014_mcp_access_groups"
down_revision: str | None = "0013_outbound_mcp"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    everyone_id = str(uuid.uuid4())
    bind.execute(
        sa.text(
            "INSERT INTO mcp_groups (id, name, description, created_at, updated_at) "
            "VALUES (:id, 'everyone', 'All provisioned Netcomply users. Role permissions still apply.', "
            "now(), now())"
        ),
        {"id": everyone_id},
    )
    bind.execute(
        sa.text(
            "INSERT INTO mcp_group_members (group_id, user_id) SELECT :group_id, id FROM users"
        ),
        {"group_id": everyone_id},
    )
    bind.execute(
        sa.text(
            "INSERT INTO mcp_server_group_grants (server_id, group_id) "
            "SELECT id, :group_id FROM mcp_servers"
        ),
        {"group_id": everyone_id},
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("DELETE FROM mcp_server_group_grants WHERE group_id IN (SELECT id FROM mcp_groups WHERE name = 'everyone')"))
    bind.execute(sa.text("DELETE FROM mcp_group_members WHERE group_id IN (SELECT id FROM mcp_groups WHERE name = 'everyone')"))
    bind.execute(sa.text("DELETE FROM mcp_groups WHERE name = 'everyone'"))
