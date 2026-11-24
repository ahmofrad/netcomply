"""Task and recovery submission failures are terminal and secret-free."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.errors import ErrorCode, NetcomplyError
from app.tasks.service import TaskService


async def test_unstarted_runner_marks_committed_task_failed():
    task = SimpleNamespace(id=uuid4())
    service = TaskService(
        AsyncMock(),
        SimpleNamespace(submit=lambda *_: (_ for _ in ()).throw(RuntimeError("stopped"))),
    )
    service._fail = AsyncMock()

    with pytest.raises(NetcomplyError) as exc:
        await service._submit(task)

    assert exc.value.code == ErrorCode.COLLECTION_QUEUE_UNAVAILABLE
    service._fail.assert_awaited_once()
    assert service._fail.await_args.args[0] is task


async def test_stuck_task_recovery_redacts_exception_text():
    from app.execution.runner import TaskRunner

    task_id = uuid4()
    task = SimpleNamespace(id=task_id, status="EXECUTING")
    session = SimpleNamespace(get=AsyncMock(return_value=task), commit=AsyncMock())

    class Sessions:
        @asynccontextmanager
        async def __call__(self):
            yield session

    runner = TaskRunner()
    runner._sessionmaker = Sessions()

    await runner._fail_stuck_task(task_id, "password=never-persist-this")
    assert "never-persist-this" not in task.error_message
    assert len(task.error_message) <= 350
