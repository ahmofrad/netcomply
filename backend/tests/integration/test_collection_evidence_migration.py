"""Collection evidence migration preserves devices and earlier observations."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import text


def _minimal_device(device_id: uuid.UUID) -> dict[str, object]:
    now = datetime.now(UTC)
    return {
        "id": device_id,
        "hostname": f"evidence-{device_id.hex[:8]}",
        "management_ip": "198.51.100.240",
        "vendor": "cisco",
        "platform": "iosxe",
        "device_type": "switch",
        "transport_type": "ssh",
        "transport_port": 22,
        "enabled": True,
        "protected": False,
        "connectivity_status": "UNKNOWN",
        "created_at": now,
        "updated_at": now,
    }


async def test_migration_initializes_stage_evidence_without_touching_observations(migrated_db):
    """Run migration 0010 over a populated 0009 database on a disposable schema."""
    import asyncio
    import os
    import subprocess
    import sys
    from pathlib import Path

    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(migrated_db["async"])
    schema = f"evidence_{uuid.uuid4().hex}"
    env = os.environ.copy()
    env["NETCOMPLY_DATABASE_URL"] = migrated_db["async"]
    env["NETCOMPLY_DATABASE_URL_SYNC"] = migrated_db["sync"]
    env["ALEMBIC_TEST_SCHEMA"] = schema
    backend = Path.cwd()
    device_id = uuid.uuid4()
    current_id = uuid.uuid4()

    try:
        # Build the exact preceding schema in a dedicated disposable schema.
        # Alembic receives its schema through the migration environment; no
        # shared test database is stamped backwards or has rows deleted.
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0009_ldap",
            cwd=backend,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()
        result = subprocess.CompletedProcess(
            ["alembic", "upgrade"], process.returncode, stdout, stderr
        )
        assert result.returncode == 0, result.stderr

        async with engine.begin() as conn:
            await conn.execute(text(f'SET search_path TO "{schema}"'))
            await conn.execute(
                text(
                    "INSERT INTO devices (id, hostname, management_ip, vendor, platform, "
                    "device_type, transport_type, transport_port, enabled, protected, "
                    "connectivity_status, created_at, updated_at) VALUES "
                    "(:id, :hostname, :management_ip, :vendor, :platform, :device_type, "
                    ":transport_type, :transport_port, :enabled, :protected, "
                    ":connectivity_status, :created_at, :updated_at)"
                ),
                _minimal_device(device_id),
            )
            await conn.execute(
                text(
                    "INSERT INTO collection_runs (id, started_at, trigger, devices_total, "
                    "devices_succeeded, devices_failed) VALUES "
                    "(:id, :started_at, 'manual', 1, 1, 0)"
                ),
                {"id": current_id, "started_at": datetime.now(UTC)},
            )
            await conn.execute(
                text(
                    "INSERT INTO interface_state_current (device_id, interface_name, short_name, "
                    "admin_status, oper_status, is_uplink, is_port_channel_member, state_since, "
                    "first_seen_at, last_seen_at) VALUES (:device_id, 'Gi1/0/1', 'Gi1/0/1', "
                    "'up', 'up', false, false, :now, :now, :now)"
                ),
                {"device_id": device_id, "now": datetime.now(UTC)},
            )

        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0010_collection_evidence",
            cwd=backend,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()
        result = subprocess.CompletedProcess(
            ["alembic", "upgrade"], process.returncode, stdout, stderr
        )
        assert result.returncode == 0, result.stderr

        async with engine.connect() as conn:
            await conn.execute(text(f'SET search_path TO "{schema}"'))
            rows = (
                await conn.execute(
                    text(
                        "SELECT stage, status, last_attempted_at, last_succeeded_at "
                        "FROM device_collection_states WHERE device_id = :device_id ORDER BY stage"
                    ),
                    {"device_id": device_id},
                )
            ).all()
            assert [(row.stage, row.status) for row in rows] == [
                ("FACTS", "NEVER_COLLECTED"),
                ("INTERFACES", "NEVER_COLLECTED"),
            ]
            assert all(
                row.last_attempted_at is None and row.last_succeeded_at is None for row in rows
            )
            assert (
                await conn.execute(text("SELECT count(*) FROM interface_state_current"))
            ).scalar_one() == 1
            assert (
                await conn.execute(text("SELECT devices_partial FROM collection_runs"))
            ).scalar_one() == 0
    finally:
        async with engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await engine.dispose()
        await asyncio.sleep(0)
