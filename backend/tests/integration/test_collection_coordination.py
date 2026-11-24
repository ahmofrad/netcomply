"""Asynchronous collection, recoverable leases, and collection/write exclusion."""

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from test_state_history import _device

from app.database.session import get_sessionmaker
from app.execution.locks import DeviceLockService
from app.inventory.collector import StateCollector
from app.models.collection_coordination import CollectionLease
from app.models.execution import DeviceLock, Execution
from app.models.history import CollectionRun
from app.models.tasks import Task


async def _run_id(response):
    assert response.status_code == 202, response.text
    return response.json()["id"]


async def _wait_run(run_id: str):
    for _ in range(2400):
        async with get_sessionmaker()() as session:
            run = await session.get(CollectionRun, run_id)
            if run.finished_at is not None:
                return run
        await asyncio.sleep(0.1)
    raise AssertionError(
        f"Collection {run_id} did not finish: "
        f"{run.devices_succeeded + run.devices_partial + run.devices_failed}/{run.devices_total}"
    )


async def test_manual_collection_is_async_and_reports_run_coverage(client):
    await _device(client, "SW-COORD-ASYNC", "10.46.0.1")
    run_id = await _run_id(await client.post("/api/v1/collection/run"))
    run = await _wait_run(run_id)
    assert run.devices_succeeded >= 1
    status = (await client.get("/api/v1/collection/status")).json()
    assert status["last_run"]["id"] == run_id
    assert status["last_run"]["devices_partial"] == 0


async def test_expired_collection_lease_is_recoverable_and_active_run_conflicts(client):
    run_id = await _run_id(await client.post("/api/v1/collection/run"))
    async with get_sessionmaker()() as session:
        lease = (
            await session.execute(select(CollectionLease).where(CollectionLease.run_id == run_id))
        ).scalar_one()
        lease.expires_at = datetime.now(UTC) + timedelta(minutes=10)
        await session.commit()
    conflict = await client.post("/api/v1/collection/run")
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "COLLECTION_ALREADY_RUNNING"

    async with get_sessionmaker()() as session:
        lease = (
            await session.execute(select(CollectionLease).where(CollectionLease.run_id == run_id))
        ).scalar_one()
        lease.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()
    replacement_id = await _run_id(await client.post("/api/v1/collection/run"))
    replacement = await _wait_run(replacement_id)
    assert replacement.trigger == "manual"


async def test_expired_owner_cannot_commit_after_replacement(client, monkeypatch):
    device_id = await _device(client, "SW-COORD-FENCED", "10.46.0.3")
    from app.inventory.collector import StateCollector
    from app.models.history import DeviceCollectionState

    original = StateCollector._assert_sweep_owner
    entered = asyncio.Event()
    release = asyncio.Event()

    async def pause_after_connection(self, run, *, owner):
        if not entered.is_set():
            entered.set()
            await release.wait()
        await original(self, run, owner=owner)

    monkeypatch.setattr(StateCollector, "_assert_sweep_owner", pause_after_connection)
    async with get_sessionmaker()() as session:
        from app.core.auth import ALL_PERMISSIONS, CurrentUser
        from app.execution.runner import get_runner
        from app.inventory.collection_service import CollectionService
        from app.models.inventory import Device

        device = await session.get(Device, device_id)
        old_run = await CollectionService(session, get_runner())._create_run(
            trigger="manual", actor_user_id=None
        )
    old_worker = asyncio.create_task(
        StateCollector(session)._collect_device(device, old_run, sweep_owner="scheduler")
    )
    await entered.wait()
    async with get_sessionmaker()() as session:
        lease = (
            await session.execute(
                select(CollectionLease).where(CollectionLease.run_id == old_run.id)
            )
        ).scalar_one()
        lease.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()
        await CollectionService(session, get_runner()).request_run(
            trigger="manual", actor=CurrentUser(None, frozenset(ALL_PERMISSIONS))
        )
    release.set()
    import pytest

    from app.core.errors import NetcomplyError

    with pytest.raises(NetcomplyError):
        await old_worker
    async with get_sessionmaker()() as session:
        stages = list(
            (
                await session.execute(
                    select(DeviceCollectionState).where(
                        DeviceCollectionState.device_id == device_id,
                        DeviceCollectionState.latest_run_id == old_run.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert all(stage.status != "SUCCESS" for stage in stages)


async def test_write_lock_renewal_fences_expired_execution(client):
    device_id = await _device(client, "SW-COORD-WRITE-FENCED", "10.46.0.4")
    async with get_sessionmaker()() as session:
        task = Task(task_type="CHANGE", status="EXECUTING", source="api")
        session.add(task)
        await session.flush()
        execution = Execution(task_id=task.id, attempt_number=1, status="EXECUTING")
        session.add(execution)
        await session.flush()
        locks = DeviceLockService(session)
        await locks.acquire(device_id, execution.id, task.id)
        lock = await session.get(DeviceLock, device_id)
        lock.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()
        import pytest

        from app.core.errors import NetcomplyError

        with pytest.raises(NetcomplyError):
            await locks.renew(device_id, execution.id)


async def test_collection_does_not_steal_active_write_lock(client):
    device_id = await _device(client, "SW-COORD-LOCK", "10.46.0.2")
    async with get_sessionmaker()() as session:
        task = Task(task_type="CHANGE", status="EXECUTING", source="api")
        session.add(task)
        await session.flush()
        execution = Execution(task_id=task.id, attempt_number=1, status="EXECUTING")
        session.add(execution)
        await session.flush()
        await DeviceLockService(session).acquire(
            device_id, execution.id, task.id, owner_worker_id="test-writer"
        )
        original = (
            await session.execute(select(DeviceLock).where(DeviceLock.device_id == device_id))
        ).scalar_one()
        await session.commit()

        run = await StateCollector(session).collect_all(trigger="manual")
        remaining = (
            await session.execute(select(DeviceLock).where(DeviceLock.device_id == device_id))
        ).scalar_one()
        assert remaining.execution_id == original.execution_id
        assert remaining.lock_type == "write"
    assert run.devices_failed >= 1
    await _wait_run(await _run_id(await client.post("/api/v1/collection/run")))
