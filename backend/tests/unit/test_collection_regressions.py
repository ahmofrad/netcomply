"""Regression tests for collection ownership and queue failure handling."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.errors import ErrorCode, NetcomplyError
from app.execution.locks import DeviceLockService
from app.execution.runner import TaskRunner
from app.inventory.collection_service import CollectionService
from app.inventory.collector import StateCollector
from app.models.history import CollectionRun


async def test_collection_lock_does_not_impersonate_an_execution():
    session = SimpleNamespace(
        get=AsyncMock(side_effect=[None, SimpleNamespace()]),
        execute=AsyncMock(),
        flush=AsyncMock(),
    )
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def savepoint():
        yield

    session.begin_nested = savepoint

    await DeviceLockService(session).acquire_collection(uuid4(), uuid4())

    statement = session.execute.await_args_list[0].args[0]
    values = statement.compile().params
    assert values["execution_id"] is None
    assert values["collection_run_id"] is not None


async def test_expired_lease_recovery_cannot_delete_a_replacement_owner():
    old = SimpleNamespace(id=uuid4(), owner="old", expires_at=None)
    current = SimpleNamespace(id=old.id, owner="new")
    session = SimpleNamespace(get=AsyncMock(return_value=current), rollback=AsyncMock())
    service = CollectionService(session, SimpleNamespace())

    with pytest.raises(NetcomplyError) as exc:
        await service._recover_lease(old)

    assert exc.value.code == ErrorCode.COLLECTION_ALREADY_RUNNING
    session.rollback.assert_awaited_once()


async def test_unstarted_collection_queue_does_not_return_an_accepted_dead_run():
    run_id = uuid4()
    session = SimpleNamespace(execute=AsyncMock(), commit=AsyncMock())
    service = CollectionService(session, TaskRunner())

    with pytest.raises(NetcomplyError) as exc:
        await service._enqueue_run(run_id)

    assert exc.value.code == ErrorCode.COLLECTION_QUEUE_UNAVAILABLE
    session.execute.assert_awaited_once()
    session.commit.assert_awaited_once()


async def test_collection_driver_closes_when_observation_is_cancelled(monkeypatch):
    device = SimpleNamespace(id=uuid4(), model=None, serial_number=None, os_version=None)
    state = SimpleNamespace(status="RUNNING", stage="INTERFACES")
    driver = SimpleNamespace(get_facts=AsyncMock(), close=AsyncMock())
    collector = StateCollector(AsyncMock())
    collector._start_stage = AsyncMock(return_value=state)
    monkeypatch.setattr(
        "app.inventory.collector.open_device_driver", AsyncMock(return_value=(driver, None))
    )
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.acquire_collection", AsyncMock())
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.release_collection", AsyncMock())
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.renew_collection", AsyncMock())
    driver.list_interfaces = AsyncMock(side_effect=asyncio.CancelledError())

    with pytest.raises(asyncio.CancelledError):
        await collector._collect_device(device, SimpleNamespace(id=uuid4()))

    driver.close.assert_awaited_once()


async def test_late_scoped_observation_cannot_replace_newer_stage_evidence(monkeypatch):
    from datetime import UTC, datetime, timedelta

    old = datetime.now(UTC)
    state = SimpleNamespace(
        latest_run_id=uuid4(),
        last_attempted_at=old + timedelta(seconds=10),
        last_succeeded_at=old + timedelta(seconds=10),
        status="SUCCESS",
    )
    run = SimpleNamespace(id=uuid4(), started_at=old)
    device = SimpleNamespace(id=uuid4())
    collector = StateCollector(
        SimpleNamespace(get=AsyncMock(return_value=state), commit=AsyncMock())
    )
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.acquire_collection", AsyncMock())
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.release_collection", AsyncMock())
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.renew_collection", AsyncMock())

    partial = await collector.record_observation(
        device, run, capability="interface.list", data={"interfaces": []}
    )

    assert partial is True
    assert state.latest_run_id != run.id


async def test_newer_scoped_observation_takes_collection_device_lock(monkeypatch):
    from datetime import UTC, datetime, timedelta

    run = SimpleNamespace(id=uuid4(), started_at=datetime.now(UTC))
    device = SimpleNamespace(id=uuid4(), model=None, serial_number=None, os_version=None)
    state = SimpleNamespace(
        latest_run_id=uuid4(),
        last_attempted_at=run.started_at - timedelta(seconds=10),
        last_succeeded_at=None,
        status="FAILED",
        error_code=None,
        error_message=None,
    )
    session = SimpleNamespace(get=AsyncMock(return_value=state), commit=AsyncMock())
    collector = StateCollector(session)
    collector._record_state = AsyncMock()
    collector._succeed_stage = lambda state, now: setattr(state, "status", "SUCCESS")
    acquire = AsyncMock()
    release = AsyncMock()
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.acquire_collection", acquire)
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.renew_collection", AsyncMock())
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.release_collection", release)

    partial = await collector.record_observation(
        device, run, capability="interface.list", data={"interfaces": []}
    )

    assert partial is False
    assert state.status == "SUCCESS"
    acquire.assert_awaited_once_with(device.id, run.id)
    release.assert_awaited_once_with(device.id, run.id)
    assert session.commit.await_count == 2


async def test_scoped_observation_lock_conflict_preserves_read_success(monkeypatch):
    run = SimpleNamespace(id=uuid4())
    device = SimpleNamespace(id=uuid4())
    session = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())
    collector = StateCollector(session)
    monkeypatch.setattr(
        "app.inventory.collector.DeviceLockService.acquire_collection",
        AsyncMock(side_effect=NetcomplyError("locked", code=ErrorCode.DEVICE_LOCK_CONFLICT)),
    )

    partial = await collector.record_observation(
        device, run, capability="interface.list", data={"interfaces": []}
    )

    assert partial is True
    session.rollback.assert_awaited_once()
    session.commit.assert_not_awaited()


async def test_observe_task_reloads_expired_task_before_finalization(monkeypatch):
    from app.models.tasks import Task

    task = SimpleNamespace(id=uuid4(), status="READY")
    session = SimpleNamespace(
        get=AsyncMock(return_value=None),
        execute=AsyncMock(return_value=SimpleNamespace(scalars=lambda: SimpleNamespace(all=list))),
        commit=AsyncMock(),
        flush=AsyncMock(),
        refresh=AsyncMock(
            side_effect=lambda instance, attribute_names: setattr(
                instance, "cancel_requested_at", None
            )
        ),
    )
    runner = TaskRunner()
    runner._device_semaphore = asyncio.Semaphore(1)
    monkeypatch.setattr(
        runner,
        "_run_device",
        AsyncMock(
            side_effect=lambda *_: (
                setattr(task, "id", None),
                setattr(task, "status", None),
                True,
            )[-1]
        ),
    )
    monkeypatch.setattr("app.audit.service.AuditService.record", AsyncMock())
    monkeypatch.setattr(runner, "_update_chat_summary", AsyncMock())

    task_id = task.id
    await runner._run_observe_task(session, task)

    session.get.assert_any_await(Task, task_id)
    assert task.status == "SUCCESS"


async def test_collection_device_cleanup_uses_identifiers_saved_before_rollback(monkeypatch):
    device_id, run_id = uuid4(), uuid4()
    device = SimpleNamespace(id=device_id, model=None, serial_number=None, os_version=None)
    run = SimpleNamespace(id=run_id)
    session = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())
    collector = StateCollector(session)
    collector._start_stage = AsyncMock(
        return_value=SimpleNamespace(status="RUNNING", stage="FACTS")
    )
    monkeypatch.setattr(
        "app.inventory.collector.DeviceLockService.acquire_collection",
        AsyncMock(side_effect=NetcomplyError("locked", code=ErrorCode.DEVICE_LOCK_CONFLICT)),
    )
    release = AsyncMock()
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.release_collection", release)

    with pytest.raises(NetcomplyError):
        await collector._collect_device(device, run)

    release.assert_awaited_once_with(device_id, run_id)


async def test_stage_failure_redacts_key_value_secrets():
    state = SimpleNamespace(stage="INTERFACES", status="RUNNING")
    collector = StateCollector(AsyncMock())

    await collector._fail_stage(
        SimpleNamespace(id=uuid4()),
        state,
        RuntimeError("password=never-store-this token: never-log-this"),
    )

    assert "never-store-this" not in state.error_message
    assert "never-log-this" not in state.error_message


async def test_long_driver_operation_cannot_outlive_collection_device_lock(monkeypatch):

    device = SimpleNamespace(id=uuid4(), model=None, serial_number=None, os_version=None)
    states = {
        "FACTS": SimpleNamespace(status="RUNNING", stage="FACTS"),
        "INTERFACES": SimpleNamespace(status="RUNNING", stage="INTERFACES"),
    }
    collector = StateCollector(AsyncMock())
    collector._start_stage = AsyncMock(side_effect=lambda device, run, stage: states[stage])
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.acquire_collection", AsyncMock())
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.release_collection", AsyncMock())
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.renew_collection", AsyncMock())

    async def never_returns():
        await asyncio.sleep(60)

    driver = SimpleNamespace(get_facts=never_returns, close=AsyncMock())
    monkeypatch.setattr(
        "app.inventory.collector.open_device_driver", AsyncMock(return_value=(driver, None))
    )
    monkeypatch.setattr(collector, "_driver_timeout_seconds", lambda: 0.01)
    partial = await collector._collect_device(device, SimpleNamespace(id=uuid4()))
    assert partial is True
    assert states["FACTS"].error_code == ErrorCode.COMMAND_TIMEOUT.value
    driver.close.assert_awaited_once()


async def test_collection_lease_heartbeat_requires_current_ownership():
    from datetime import UTC, datetime, timedelta

    run_id = uuid4()
    lease_id = uuid4()
    now = datetime.now(UTC)
    lease = SimpleNamespace(
        id=lease_id,
        run_id=run_id,
        owner="scheduler",
        expires_at=now + timedelta(minutes=5),
    )
    session = SimpleNamespace(
        execute=AsyncMock(
            side_effect=[
                SimpleNamespace(scalar_one_or_none=lambda: lease),
                SimpleNamespace(rowcount=1),
            ]
        ),
        commit=AsyncMock(),
    )
    service = CollectionService(session, SimpleNamespace())
    await service.heartbeat(run_id, owner="scheduler")
    statement = session.execute.await_args.args[0]
    assert statement.compile().params["run_id_1"] == run_id


async def test_collection_lease_heartbeat_rejects_replaced_owner():
    from datetime import UTC, datetime, timedelta

    run_id = uuid4()
    lease = SimpleNamespace(
        id=uuid4(),
        run_id=run_id,
        owner="replacement",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    session = SimpleNamespace(
        execute=AsyncMock(return_value=SimpleNamespace(scalar_one_or_none=lambda: lease)),
        rollback=AsyncMock(),
    )
    service = CollectionService(session, SimpleNamespace())
    with pytest.raises(NetcomplyError) as exc:
        await service.heartbeat(run_id, owner="expired")
    assert exc.value.code == ErrorCode.COLLECTION_ALREADY_RUNNING


async def test_expired_collection_owner_cannot_commit_device_evidence(monkeypatch):
    from datetime import UTC, datetime

    run = SimpleNamespace(id=uuid4(), started_at=datetime.now(UTC))
    device = SimpleNamespace(id=uuid4())
    collector = StateCollector(SimpleNamespace(commit=AsyncMock()))
    collector._start_stage = AsyncMock(
        side_effect=lambda device, run, stage: SimpleNamespace(status="RUNNING", stage=stage)
    )
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.acquire_collection", AsyncMock())
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.release_collection", AsyncMock())
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.renew_collection", AsyncMock())

    async def stalled_connection(*_):
        await asyncio.sleep(0)
        return SimpleNamespace(close=AsyncMock()), None

    monkeypatch.setattr("app.inventory.collector.open_device_driver", stalled_connection)
    monkeypatch.setattr(
        collector,
        "_assert_sweep_owner",
        AsyncMock(side_effect=NetcomplyError("lost", code=ErrorCode.COLLECTION_ALREADY_RUNNING)),
    )
    with pytest.raises(NetcomplyError) as exc:
        await collector._collect_device(device, run, sweep_owner="expired")
    assert exc.value.code == ErrorCode.COLLECTION_ALREADY_RUNNING


async def test_collection_connection_establishment_is_bounded(monkeypatch):
    device = SimpleNamespace(id=uuid4())
    run = SimpleNamespace(id=uuid4())
    states = {
        "FACTS": SimpleNamespace(status="RUNNING", stage="FACTS"),
        "INTERFACES": SimpleNamespace(status="RUNNING", stage="INTERFACES"),
    }
    collector = StateCollector(SimpleNamespace(commit=AsyncMock()))
    collector._start_stage = AsyncMock(side_effect=lambda device, run, stage: states[stage])
    collector._assert_sweep_owner = AsyncMock()
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.acquire_collection", AsyncMock())
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.release_collection", AsyncMock())

    async def never_connects(*_):
        await asyncio.sleep(60)

    monkeypatch.setattr("app.inventory.collector.open_device_driver", never_connects)
    monkeypatch.setattr(collector, "_driver_timeout_seconds", lambda: 0.01)
    with pytest.raises(TimeoutError):
        await collector._collect_device(device, run)


async def test_collection_failure_finalizes_run_and_open_stage():

    from app.core.enums import CollectionStage

    run = SimpleNamespace(id=uuid4(), finished_at=None, error_summary=None)
    state = SimpleNamespace(
        device_id=uuid4(),
        stage=CollectionStage.FACTS,
        status="RUNNING",
        latest_run_id=run.id,
        error_code=None,
        error_message=None,
    )
    session = SimpleNamespace(
        get=AsyncMock(
            side_effect=lambda model, key: (
                run if model is CollectionRun else SimpleNamespace(id=key)
            )
        ),
        execute=AsyncMock(
            return_value=SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [state]))
        ),
        commit=AsyncMock(),
    )
    collector = StateCollector(session)
    await collector.fail_run(run.id, RuntimeError("password=never-store-this"))
    assert run.finished_at is not None
    assert "never-store-this" not in run.error_summary
    assert state.status == "FAILED"


async def test_collection_status_queries_only_inventory_sweeps():
    result = SimpleNamespace(scalar_one_or_none=lambda: None)
    service = CollectionService(
        SimpleNamespace(execute=AsyncMock(return_value=result)), SimpleNamespace()
    )
    await service.latest()
    statement = service.session.execute.await_args.args[0]
    assert statement.compile().params["trigger_1"] == "observe_task"


async def test_scoped_observation_reuses_single_collection_engine():
    device = SimpleNamespace(id=uuid4())
    collector = StateCollector(SimpleNamespace(add=lambda _: None, flush=AsyncMock()))
    collector._start_stage = AsyncMock()
    run = await collector.begin_observation(device, trigger="observe_task")
    collector.record_observation = AsyncMock(return_value=False)
    collector.finish_observation = AsyncMock()

    partial = await collector.record_observation(
        device, run, capability="interface.list", data={"interfaces": []}
    )
    await collector.finish_observation(run, partial=partial)

    assert run.trigger == "observe_task"
    collector.record_observation.assert_awaited_once()
    collector.finish_observation.assert_awaited_once_with(run, partial=False)


async def test_scoped_observation_persists_normalized_evidence(monkeypatch):
    from datetime import UTC, datetime

    from app.core.enums import CollectionStage
    from app.devices.base.models import DeviceFacts, InterfaceState

    now = datetime.now(UTC)
    device = SimpleNamespace(
        id=uuid4(),
        model=None,
        serial_number=None,
        os_version=None,
        connectivity_status="UNKNOWN",
        last_seen_at=None,
        facts_updated_at=None,
    )
    states = {
        stage: SimpleNamespace(
            stage=stage,
            status="RUNNING",
            latest_run_id=None,
            last_attempted_at=None,
            last_succeeded_at=None,
            error_code=None,
            error_message=None,
        )
        for stage in CollectionStage
    }
    run = SimpleNamespace(id=uuid4())
    session = SimpleNamespace(commit=AsyncMock())
    collector = StateCollector(session)
    collector._start_stage = AsyncMock(side_effect=lambda device, run, stage: states[stage])
    collector._record_state = AsyncMock()
    driver = SimpleNamespace(
        get_facts=AsyncMock(
            return_value=DeviceFacts(
                hostname="SW-TEST",
                vendor="fake",
                platform="fake",
                model="FAKE-9000",
                serial_number="SERIAL",
                os_version="1.0",
            )
        ),
        list_interfaces=AsyncMock(
            return_value=[
                InterfaceState(
                    name="GigabitEthernet1/0/7",
                    short_name="Gi1/0/7",
                    admin_status="up",
                    oper_status="up",
                )
            ]
        ),
        close=AsyncMock(),
    )
    monkeypatch.setattr(
        "app.inventory.collector.open_device_driver", AsyncMock(return_value=(driver, None))
    )
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.acquire_collection", AsyncMock())
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.release_collection", AsyncMock())
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.renew_collection", AsyncMock())

    partial = await collector._collect_device(device, run)

    assert partial is False
    assert device.model == "FAKE-9000"
    assert device.facts_updated_at is not None
    assert device.facts_updated_at >= now
    assert states[CollectionStage.FACTS].status == "SUCCESS"
    assert states[CollectionStage.INTERFACES].status == "SUCCESS"
    collector._record_state.assert_awaited_once()
    driver.close.assert_awaited_once()


async def test_camera_collection_skips_interface_list_and_is_not_partial(monkeypatch):
    from app.core.enums import CollectionStage
    from app.devices.base.models import DeviceFacts

    device = SimpleNamespace(
        id=uuid4(),
        platform="isapi",
        device_type="camera",
        role="camera",
        model=None,
        serial_number=None,
        os_version=None,
        connectivity_status="UNKNOWN",
        last_seen_at=None,
        facts_updated_at=None,
    )
    states = {
        stage: SimpleNamespace(
            stage=stage,
            status="RUNNING",
            latest_run_id=None,
            last_attempted_at=None,
            last_succeeded_at=None,
            error_code=None,
            error_message=None,
        )
        for stage in CollectionStage
    }
    collector = StateCollector(SimpleNamespace(commit=AsyncMock()))
    collector._start_stage = AsyncMock(side_effect=lambda device, run, stage: states[stage])
    collector._record_state = AsyncMock()
    driver = SimpleNamespace(
        supported_capabilities=lambda: {
            "device.get_facts",
            "camera.get_health",
            "camera.list_streams",
            "camera.list_storage",
        },
        get_facts=AsyncMock(
            return_value=DeviceFacts(
                hostname="CAM-TEST",
                vendor="hikvision",
                platform="isapi",
                model="DS-2CD2143G2-I",
            )
        ),
        list_interfaces=AsyncMock(side_effect=AssertionError("camera has no interface.list")),
        close=AsyncMock(),
    )
    monkeypatch.setattr(
        "app.inventory.collector.open_device_driver", AsyncMock(return_value=(driver, None))
    )
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.acquire_collection", AsyncMock())
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.release_collection", AsyncMock())
    monkeypatch.setattr("app.inventory.collector.DeviceLockService.renew_collection", AsyncMock())

    partial = await collector._collect_device(device, SimpleNamespace(id=uuid4()))

    assert partial is False
    assert device.model == "DS-2CD2143G2-I"
    assert states[CollectionStage.FACTS].status == "SUCCESS"
    assert states[CollectionStage.INTERFACES].status == "SUCCESS"
    driver.list_interfaces.assert_not_awaited()
    collector._record_state.assert_not_awaited()
    driver.close.assert_awaited_once()
