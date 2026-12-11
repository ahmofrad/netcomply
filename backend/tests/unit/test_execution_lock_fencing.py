"""Long execution calls cannot silently continue after write-lock expiry."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.errors import ErrorCode, NetcomplyError
from app.execution.locks import DeviceLockService
from app.execution.service import ExecutionEngine


async def test_write_lock_renewal_rejects_expired_owner():

    session = SimpleNamespace(
        execute=AsyncMock(return_value=SimpleNamespace(rowcount=0)),
        flush=AsyncMock(),
    )
    with pytest.raises(NetcomplyError) as exc:
        await DeviceLockService(session).renew(uuid4(), uuid4())
    assert exc.value.code == ErrorCode.DEVICE_LOCK_CONFLICT


async def test_execution_connection_is_bounded_and_lock_is_renewed(monkeypatch):
    execution_id, device_id = uuid4(), uuid4()
    execution = SimpleNamespace(id=execution_id, task_id=uuid4())
    task = SimpleNamespace(id=execution.task_id)
    device = SimpleNamespace(id=device_id, enabled=True, site_id=None)
    engine = ExecutionEngine(SimpleNamespace(get=AsyncMock(return_value=device)))
    engine.locks.acquire = AsyncMock()
    engine.locks.renew = AsyncMock()
    engine.locks.release = AsyncMock()
    engine.audit.record = AsyncMock()
    engine._step = AsyncMock()

    async def connect(*_):
        return SimpleNamespace(close=AsyncMock()), None

    monkeypatch.setattr("app.execution.service.open_device_driver", connect)

    outcome = await engine._run_device_items(task, execution, device_id, [])
    assert outcome["failed"] == 0
    assert engine.locks.renew.await_count >= 2
    engine.locks.renew.assert_awaited_with(device_id, execution_id)
    engine.locks.release.assert_awaited_once_with(device_id, execution_id)


async def test_execution_connection_timeout_fails_items_and_releases_lock(monkeypatch):
    execution = SimpleNamespace(id=uuid4(), task_id=uuid4())
    task = SimpleNamespace(id=execution.task_id)
    device = SimpleNamespace(id=uuid4(), enabled=True, site_id=None)
    item = SimpleNamespace()
    engine = ExecutionEngine(SimpleNamespace(get=AsyncMock(return_value=device)))
    engine.locks.acquire = AsyncMock()
    engine.locks.release = AsyncMock()
    engine.audit.record = AsyncMock()
    engine._fail_item = AsyncMock()

    async def timeout(awaitable):
        awaitable.close()
        raise TimeoutError()

    engine._device_call = timeout

    outcome = await engine._run_device_items(task, execution, device.id, [item])
    assert outcome["failed"] == 1
    engine._fail_item.assert_awaited_once()
    assert engine._fail_item.await_args.args[3] == ErrorCode.COMMAND_TIMEOUT.value
    engine.locks.release.assert_awaited_once_with(device.id, execution.id)


async def test_execution_item_and_step_errors_redact_complete_secrets():

    added = []
    session = SimpleNamespace(add=added.append, flush=AsyncMock())
    engine = ExecutionEngine(session)
    engine.audit.record = AsyncMock()
    execution = SimpleNamespace(id=uuid4())
    task = SimpleNamespace(id=uuid4())
    item = SimpleNamespace(
        id=uuid4(), device_id=uuid4(), resource_id="Gi1/0/1", status=None, reason=None
    )

    await engine._fail_item(
        task,
        execution,
        item,
        "INTERNAL_ERROR",
        '{"password": "two words,; with \\"quoted\\" content"}',
    )
    step = added[0]
    assert "two words" not in item.reason
    assert "quoted" not in item.reason
    assert "two words" not in step.error_message
    assert "quoted" not in step.error_message
