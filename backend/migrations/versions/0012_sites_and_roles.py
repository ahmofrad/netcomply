"""Sites as first-class objects; predefined device roles.

Revision ID: 0012_sites_and_roles
Down revision: 0011_collection_coordination

- Creates the `sites` table.
- Adds `devices.site_id` (FK → sites, SET NULL).
- Backfills one Site row per distinct legacy `devices.site` string and
  repoints each device; the free-text column is then dropped.
- Shrinks `devices.role` to 32 chars and constrains it to the predefined
  role vocabulary (a CHECK constraint; NULL stays allowed — role is
  optional). Rows with unknown roles are mapped to their closest role when
  unambiguous, else NULLed, so the constraint can never fail on real data.
"""

from __future__ import annotations

from collections.abc import Sequence
import uuid

import sqlalchemy as sa
from alembic import op

revision: str = "0012_sites_and_roles"
down_revision: str | None = "0011_collection_coordination"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Mirrors app.core.enums.DEVICE_ROLES (enums.py is the canonical source;
# migrations must not import application code, so the vocabulary is pinned
# here and asserted against by tests/unit/test_site_role_migration.py).
DEVICE_ROLES = (
    "core",
    "distribution",
    "access",
    "edge",
    "firewall",
    "wireless_controller",
    "load_balancer",
    "storage",
    "out_of_band",
)

# Legacy free-text role → predefined role. Unmapped values become NULL.
_ROLE_SYNONYMS = {
    "core": "core",
    "distribution": "distribution",
    "dist": "distribution",
    "access": "access",
    "access_switch": "access",
    "edge": "edge",
    "firewall": "firewall",
    "fw": "firewall",
    "wireless_controller": "wireless_controller",
    "wlc": "wireless_controller",
    "wireless": "wireless_controller",
    "load_balancer": "load_balancer",
    "lb": "load_balancer",
    "storage": "storage",
    "san": "storage",
    "out_of_band": "out_of_band",
    "oob": "out_of_band",
    "management": "out_of_band",
}


def upgrade() -> None:
    op.create_table(
        "sites",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )

    op.add_column("devices", sa.Column("site_id", sa.Uuid(), nullable=True))

    # Backfill: one site per distinct legacy string.
    conn = op.get_bind()
    sites = conn.execute(
        sa.text("SELECT DISTINCT site FROM devices WHERE site IS NOT NULL AND site <> ''")
    ).fetchall()
    site_ids: dict[str, str] = {}
    for (legacy_name,) in sites:
        # Application PKs are client-generated UUIDv7 (no DB default exists),
        # so the backfill supplies the id explicitly.
        row = conn.execute(
            sa.text("INSERT INTO sites (id, name) VALUES (:id, :name) RETURNING id"),
            {"id": uuid.uuid4(), "name": str(legacy_name).strip()},
        ).scalar_one()
        site_ids[str(legacy_name)] = str(row)
    for legacy_name, site_id in site_ids.items():
        conn.execute(
            sa.text(
                "UPDATE devices SET site_id = :sid "
                "WHERE lower(site) = lower(:name) AND site IS NOT NULL"
            ),
            {"sid": site_id, "name": legacy_name},
        )

    # Unknown-role normalization before the constraint lands.
    devices = conn.execute(
        sa.text("SELECT id, role FROM devices WHERE role IS NOT NULL")
    ).fetchall()
    for device_id, role in devices:
        normalized = str(role).strip().lower().replace(" ", "_").replace("-", "_")
        mapped = _ROLE_SYNONYMS.get(normalized)
        if mapped != str(role):
            conn.execute(
                sa.text("UPDATE devices SET role = :role WHERE id = :id"),
                {"role": mapped, "id": device_id},
            )

    op.create_foreign_key(
        "fk_devices_site_id", "devices", "sites", ["site_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index("ix_devices_site_id", "devices", ["site_id"])
    op.drop_index("ix_devices_site", table_name="devices")
    op.drop_column("devices", "site")

    op.alter_column("devices", "role", existing_type=sa.String(64), type_=sa.String(32))
    op.create_check_constraint(
        "ck_devices_role_enum",
        "devices",
        sa.text(f"role IS NULL OR role IN {DEVICE_ROLES}"),
    )


def downgrade() -> None:
    op.drop_constraint("ck_devices_role_enum", "devices", type_="check")
    op.alter_column("devices", "role", existing_type=sa.String(32), type_=sa.String(64))

    # Restore the free-text column from the FK (site name or NULL), keeping
    # devices alive even where their site row is dropped with the table.
    op.add_column("devices", sa.Column("site", sa.String(64), nullable=True))
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "UPDATE devices SET site = (SELECT s.name FROM sites s WHERE s.id = devices.site_id)"
        )
    )
    op.drop_index("ix_devices_site_id", table_name="devices")
    op.drop_constraint("fk_devices_site_id", "devices", type_="foreignkey")
    op.drop_column("devices", "site_id")
    op.drop_table("sites")
    op.create_index("ix_devices_site", "devices", ["site"])
