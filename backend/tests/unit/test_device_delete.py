"""Guarded device hard-delete tests (PRD DEV-003a, DATA_MODEL.md §9).

The delete path must refuse history-bearing devices (task targets / change
items are RESTRICT FKs — history is the audit spine) and refuse enabled
devices. Deletion of a history-free disabled device proceeds and is audited.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core.errors import DeviceHasHistoryError, ValidationFailedError
from app.inventory.service import InventoryService


class _Scalars:
    def __init__(self, value):
        self._value = value

    def scalar_one(self):
        return self._value


class _Result:
    def __init__(self, value):
        self._value = value

    def scalar_one(self):
        return self._value


class _GuardSession:
    """Returns canned counts for the TaskTarget/ChangeItem count selects."""

    def __init__(self, targets_named: int, plans_named: int):
        self._targets = targets_named
        self._plans = plans_named
        self.deleted = None
        self.commit = AsyncMock()

    async def execute(self, stmt):
        from app.models.planning import ChangeItem
        from app.models.tasks import TaskTarget

        entity = stmt.column_descriptions[0]["entity"]
        if entity is TaskTarget:
            return _Result(self._targets)
        if entity is ChangeItem:
            return _Result(self._plans)
        return _Result(0)

    def add(self, obj):
        pass

    async def delete(self, obj):
        self.deleted = obj


def _device(enabled: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        hostname="SW-GONE",
        management_ip="10.99.0.9",
        enabled=enabled,
    )


@pytest.mark.asyncio
async def test_delete_refused_when_task_history_exists(monkeypatch):
    service = InventoryService(_GuardSession(targets_named=2, plans_named=0))
    monkeypatch.setattr(InventoryService, "get_device", AsyncMock(return_value=_device()))
    audit = SimpleNamespace(record=AsyncMock())
    monkeypatch.setattr(service, "audit", audit)

    with pytest.raises(DeviceHasHistoryError) as exc:
        await service.delete_device(uuid.uuid4())

    assert exc.value.code.value == "DEVICE_HAS_HISTORY"
    assert exc.value.details["tasks_named"] == 2
    assert exc.value.details["plans_named"] == 0


@pytest.mark.asyncio
async def test_delete_refused_when_plan_history_exists(monkeypatch):
    service = InventoryService(_GuardSession(targets_named=0, plans_named=1))
    monkeypatch.setattr(InventoryService, "get_device", AsyncMock(return_value=_device()))
    monkeypatch.setattr(service, "audit", SimpleNamespace(record=AsyncMock()))

    with pytest.raises(DeviceHasHistoryError):
        await service.delete_device(uuid.uuid4())


@pytest.mark.asyncio
async def test_delete_refused_while_enabled(monkeypatch):
    service = InventoryService(_GuardSession(targets_named=0, plans_named=0))
    monkeypatch.setattr(
        InventoryService, "get_device", AsyncMock(return_value=_device(enabled=True))
    )
    monkeypatch.setattr(service, "audit", SimpleNamespace(record=AsyncMock()))

    with pytest.raises(ValidationFailedError) as exc:
        await service.delete_device(uuid.uuid4())
    assert "disable" in str(exc.value.message).lower()


@pytest.mark.asyncio
async def test_delete_history_free_disabled_device_audited(monkeypatch):
    session = _GuardSession(targets_named=0, plans_named=0)
    service = InventoryService(session)
    device = _device(enabled=False)
    monkeypatch.setattr(InventoryService, "get_device", AsyncMock(return_value=device))
    audit = SimpleNamespace(record=AsyncMock())
    monkeypatch.setattr(service, "audit", audit)

    await service.delete_device(uuid.uuid4())

    assert session.deleted is device
    session.commit.assert_awaited_once()
    # The audit event records the hostname/IP so the removal remains
    # reconstructable after the row is gone.
    args, kwargs = audit.record.await_args
    assert kwargs.get("metadata", {}).get("hostname") == "SW-GONE"
