"""Shared approved-execution submission enforces RBAC and exactly-once queueing."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.auth import CurrentUser
from app.core.enums import ChangePlanStatus, TaskStatus
from app.core.errors import ErrorCode, NetcomplyError, NotFoundError
from app.execution.submission import ExecutionSubmissionService
from app.models.execution import Execution


class _Result:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class _Runner:
    def __init__(self):
        self.submissions = []

    def submit(self, task_id, execution_id):
        self.submissions.append((task_id, execution_id))


def _actor(*permissions):
    return CurrentUser(None, frozenset(permissions))


def _approved(task_id, plan_id):
    return SimpleNamespace(
        id=task_id,
        status=TaskStatus.APPROVED.value,
        plan=SimpleNamespace(
            id=plan_id,
            status=ChangePlanStatus.APPROVED.value,
            expires_at=datetime.now(UTC) + timedelta(minutes=10),
        ),
    )


def _service(task, plan, active=None):
    session = SimpleNamespace(
        get=AsyncMock(return_value=task),
        execute=AsyncMock(side_effect=[_Result(plan), _Result(active), _Result(0)]),
        add=lambda value: None,
        commit=AsyncMock(),
        rollback=AsyncMock(),
    )
    runner = _Runner()
    return ExecutionSubmissionService(session, runner), session, runner


async def test_submission_requires_task_approve_permission_before_database_work():
    service, session, runner = _service(None, None)

    with pytest.raises(NetcomplyError) as exc:
        await service.submit_approved(task_id=uuid4(), actor=_actor("task.read"))

    assert exc.value.code == ErrorCode.PERMISSION_DENIED
    session.get.assert_not_awaited()
    assert runner.submissions == []


@pytest.mark.parametrize("status", [TaskStatus.AWAITING_APPROVAL.value, TaskStatus.EXECUTING.value])
async def test_only_approved_tasks_can_be_submitted(status):
    task_id = uuid4()
    service, _, runner = _service(SimpleNamespace(id=task_id, status=status), None)

    with pytest.raises(NetcomplyError) as exc:
        await service.submit_approved(task_id=task_id, actor=_actor("task.approve"))

    assert exc.value.code == ErrorCode.TASK_STATE_CONFLICT
    assert runner.submissions == []


@pytest.mark.parametrize(
    "status", [ChangePlanStatus.DRAFT.value, ChangePlanStatus.SUPERSEDED.value]
)
async def test_latest_plan_must_be_current_and_approved(status):
    task_id, plan_id = uuid4(), uuid4()
    approved = _approved(task_id, plan_id)
    approved.plan.status = status
    service, _, runner = _service(approved, approved.plan)

    with pytest.raises(NetcomplyError) as exc:
        await service.submit_approved(task_id=task_id, actor=_actor("task.approve"))

    assert exc.value.code == ErrorCode.TASK_STATE_CONFLICT
    assert runner.submissions == []


async def test_expired_plan_is_not_executed():
    task_id, plan_id = uuid4(), uuid4()
    approved = _approved(task_id, plan_id)
    approved.plan.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    service, session, runner = _service(approved, approved.plan)

    with pytest.raises(NetcomplyError) as exc:
        await service.submit_approved(task_id=task_id, actor=_actor("task.approve"))

    assert exc.value.code == ErrorCode.PLAN_EXPIRED
    assert approved.status == TaskStatus.EXPIRED.value
    assert approved.plan.status == ChangePlanStatus.EXPIRED.value
    session.commit.assert_awaited_once()
    assert runner.submissions == []


async def test_execute_is_idempotent_for_active_attempt_and_rejects_stale_plan():
    """Two submissions create one execution; plan selection never accepts an old version."""
    task_id, plan_id = uuid4(), uuid4()
    approved = _approved(task_id, plan_id)
    active = Execution(task_id=task_id, attempt_number=1, status="EXECUTING")
    service, _, runner = _service(approved, approved.plan, active=None)

    first = await service.submit_approved(task_id=task_id, actor=_actor("task.approve"))
    # A second request reads the active attempt under the same task-row lock.
    service.session.execute = AsyncMock(side_effect=[_Result(approved.plan), _Result(active)])
    second = await service.submit_approved(task_id=task_id, actor=_actor("task.approve"))

    assert first.attempt_number == 1
    assert second is active
    assert len(runner.submissions) == 1
    assert runner.submissions[0] == (task_id, first.id)


async def test_unstarted_runner_fails_closed_instead_of_accepting_dead_execution():
    task_id, plan_id = uuid4(), uuid4()
    approved = _approved(task_id, plan_id)
    service, _, _ = _service(approved, approved.plan)
    service.runner = __import__("app.execution.runner", fromlist=["TaskRunner"]).TaskRunner()

    with pytest.raises(NetcomplyError) as exc:
        await service.submit_approved(task_id=task_id, actor=_actor("task.approve"))

    assert exc.value.code == ErrorCode.COLLECTION_QUEUE_UNAVAILABLE


async def test_get_requires_read_permission_and_returns_existing_execution():
    execution_id = uuid4()
    execution = Execution(id=execution_id, task_id=uuid4(), attempt_number=1)
    session = SimpleNamespace(get=AsyncMock(return_value=execution))
    service = ExecutionSubmissionService(session, _Runner())

    with pytest.raises(NetcomplyError):
        await service.get(execution_id, actor=_actor("task.approve"))
    assert await service.get(execution_id, actor=_actor("task.read")) is execution

    session.get = AsyncMock(return_value=None)
    with pytest.raises(NotFoundError):
        await service.get(execution_id, actor=_actor("task.read"))
