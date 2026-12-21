"""Add the `camera` predefined device role.

Revision ID: 0027_device_role_camera
Down revision: 0026_iface_block_reason

Item 5 of the NetBox device-type goal imports Hikvision and Dahua cameras with
the predefined `camera` role, so the devices.role CHECK constraint must allow it.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027_device_role_camera"
down_revision: str | None = "0026_iface_block_reason"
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
    "camera",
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
    "server",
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
    conn.execute(sa.text("UPDATE devices SET role = NULL WHERE role = 'camera'"))
    op.drop_constraint("ck_devices_role_enum", "devices", type_="check")
    op.create_check_constraint(
        "ck_devices_role_enum",
        "devices",
        sa.text(f"role IS NULL OR role IN {_PREVIOUS_ROLES}"),
    )
