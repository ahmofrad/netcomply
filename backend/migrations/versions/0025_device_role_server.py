"""Add the `server` predefined device role.

Revision ID: 0025_device_role_server
Down revision: 0024_topology_snapshots

Item 2 of the NetBox device-type goal imports HPE ProLiant servers with the
predefined `server` role, so the devices.role CHECK constraint must allow it.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025_device_role_server"
down_revision: str | None = "0024_topology_snapshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DEVICE_ROLES = (
    "core",
    "distribution",
    "access",
    "edge",
    "firewall",
    "wireless_controller",
    "load_balancer",
    "storage",
    "server",
    "out_of_band",
)

_PREVIOUS_ROLES = (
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


def upgrade() -> None:
    op.drop_constraint("ck_devices_role_enum", "devices", type_="check")
    op.create_check_constraint(
        "ck_devices_role_enum",
        "devices",
        sa.text(f"role IS NULL OR role IN {DEVICE_ROLES}"),
    )


def downgrade() -> None:
    # Devices with the new role cannot satisfy the old constraint; clear it.
    conn = op.get_bind()
    conn.execute(sa.text("UPDATE devices SET role = NULL WHERE role = 'server'"))
    op.drop_constraint("ck_devices_role_enum", "devices", type_="check")
    op.create_check_constraint(
        "ck_devices_role_enum",
        "devices",
        sa.text(f"role IS NULL OR role IN {_PREVIOUS_ROLES}"),
    )
