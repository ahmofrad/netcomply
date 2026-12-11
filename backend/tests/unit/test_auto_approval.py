"""Auto-approval policy tests (PRD §17a, ADR-0008).

Policy is deterministic: LOW risk only, every actionable capability on the
allow-list, no protected devices, fails closed on anything ambiguous.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.approvals.auto_policy import AutoApprovalPolicy, parse_auto_approve_setting
from app.core.enums import ChangeItemStatus, ChangePlanStatus, RiskLevel, TaskStatus
from app.models.planning import ChangeItem, ChangePlan
from app.models.tasks import Task


class _StubResult:
    """Minimal chain: execute(...) -> .scalars().all() -> []."""

    def __init__(self, rows: list | None = None) -> None:
        self._rows = rows or []

    def scalars(self):
        return self

    def all(self):
        return self._rows


class _StubSession:
    """Returns pre-seeded ChangeItems for _plan_items queries; empty for the
    Device lookup (no protected devices)."""

    def __init__(self, items: list | None = None) -> None:
        self._items = items or []

    def add(self, obj):
        pass

    async def flush(self):
        return None

    async def execute(self, stmt):
        # First execute in evaluate() is the ChangeItem load; the second is
        # the Device lookup. Distinguish by the selected entity.
        from app.models.planning import ChangeItem as _CI

        if stmt.column_descriptions and stmt.column_descriptions[0]["entity"] is _CI:
            return _StubResult(self._items)
        return _StubResult([])


def _task() -> Task:
    return Task(task_type="CHANGE", status=TaskStatus.AWAITING_APPROVAL.value)


def _plan(risk: str = "LOW", items: list[ChangeItem] | None = None) -> ChangePlan:
    plan = ChangePlan(
        task_id=uuid.uuid4(),
        version=1,
        status=ChangePlanStatus.AWAITING_APPROVAL.value,
        risk=risk,
        expires_at=datetime.now(UTC) + timedelta(minutes=30),
    )
    plan.items = items or []
    return plan


def _item(
    capability: str = "interface.set_description",
    status: str = "PLANNED",
    device_id: uuid.UUID | None = None,
    risk: str = "LOW",
) -> ChangeItem:
    return ChangeItem(
        change_plan_id=uuid.uuid4(),
        device_id=device_id or uuid.uuid4(),
        resource_type="interface",
        resource_id="Gi1/0/15",
        capability_name=capability,
        proposed_state_json={"description": "x"},
        risk=risk,
        status=status,
    )


def _policy(allowed: set[str], session=None, items: list | None = None) -> AutoApprovalPolicy:
    policy = AutoApprovalPolicy(
        session=session if session is not None else _StubSession(items=items),
        allowed_capabilities=frozenset(allowed),
    )
    return policy


def test_parse_setting_empty_is_off():
    assert parse_auto_approve_setting("") == frozenset()
    assert parse_auto_approve_setting("  ") == frozenset()


def test_parse_setting_splits_and_strips():
    assert parse_auto_approve_setting(" a.b , c.d ,,") == frozenset({"a.b", "c.d"})


def test_disabled_policy_never_approves():
    assert _policy(set()).is_enabled() is False


@pytest.mark.asyncio
async def test_high_risk_plan_rejected():
    policy = _policy({"interface.set_description"})
    plan = _plan(risk=RiskLevel.MEDIUM.value, items=[_item()])
    assert await policy.evaluate(_task(), plan) is False


@pytest.mark.asyncio
async def test_capability_not_on_allow_list_rejected():
    policy = _policy({"interface.set_description"})
    plan = _plan(items=[_item(capability="interface.shutdown")])
    assert await policy.evaluate(_task(), plan) is False


@pytest.mark.asyncio
async def test_high_risk_capability_on_allow_list_rejected():
    """An allow-list entry for a HIGH-risk capability fails closed."""
    policy = _policy({"device.reload"})
    plan = _plan(items=[_item(capability="device.reload")])
    assert await policy.evaluate(_task(), plan) is False


@pytest.mark.asyncio
async def test_unknown_capability_on_allow_list_rejected():
    policy = _policy({"made.up.capability"})
    plan = _plan(items=[_item(capability="made.up.capability")])
    assert await policy.evaluate(_task(), plan) is False


@pytest.mark.asyncio
async def test_blocked_and_no_change_items_do_not_block_approval():
    actionable = _item()
    plan = _plan(
        items=[
            _item(status=ChangeItemStatus.BLOCKED.value, capability="interface.shutdown"),
            _item(status=ChangeItemStatus.NO_CHANGE.value, capability="vlan.create"),
            actionable,
        ]
    )
    policy = _policy({"interface.set_description"}, items=[actionable])
    assert await policy.evaluate(_task(), plan) is True


@pytest.mark.asyncio
async def test_apply_flips_state_and_records_approval():
    actionable = _item()
    task = _task()
    plan = _plan(items=[actionable])
    plan.id = uuid.uuid4()
    policy = _policy({"interface.set_description"}, items=[actionable])
    assert await policy.apply(task, plan) is True
    assert task.status == TaskStatus.APPROVED.value
    assert plan.status == ChangePlanStatus.APPROVED.value


@pytest.mark.asyncio
async def test_apply_refuses_non_awaiting_task():
    task = _task()
    task.status = TaskStatus.READY.value
    actionable = _item()
    plan = _plan(items=[actionable])
    policy = _policy({"interface.set_description"}, items=[actionable])
    assert await policy.apply(task, plan) is False
    assert task.status == TaskStatus.READY.value
