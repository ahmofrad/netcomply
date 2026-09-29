"""ldap config and group mappings

Revision ID: 0009_ldap
Revises: 0008_policies
Create Date: 2026-09-29

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009_ldap"
down_revision: str | None = "0008_policies"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ldap_config",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("server_uri", sa.String(256), nullable=False, server_default=""),
        sa.Column("bind_dn", sa.String(512), nullable=False, server_default=""),
        sa.Column("bind_password_encrypted", sa.String(1024), nullable=True),
        sa.Column("user_base_dn", sa.String(512), nullable=False, server_default=""),
        sa.Column("group_base_dn", sa.String(512), nullable=False, server_default=""),
        sa.Column(
            "user_search_filter",
            sa.String(512),
            nullable=False,
            server_default="(&(objectClass=person)(sAMAccountName={query}))",
        ),
        sa.Column(
            "group_search_filter",
            sa.String(512),
            nullable=False,
            server_default="(&(objectClass=group)(cn={query}))",
        ),
        sa.Column("member_of_attribute", sa.String(64), nullable=False, server_default="memberOf"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "ldap_group_mappings",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("dn", sa.String(512), unique=True, nullable=False),
        sa.Column("cn", sa.String(256), nullable=False, server_default=""),
        sa.Column(
            "role_id",
            sa.Uuid(),
            sa.ForeignKey("roles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("ldap_group_mappings")
    op.drop_table("ldap_config")
