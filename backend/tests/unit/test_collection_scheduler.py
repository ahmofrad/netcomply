"""Scheduled and manual collection share one asynchronous owner."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.auth import CurrentUser
from app.core.errors import ErrorCode, NetcomplyError
from app.inventory.collection_service import CollectionService


class _Runner:
    def __init__(self):
        self.runs = []

    def submit_collection(self, run_id):
        self.runs.append(run_id)


async def test_manual_request_requires_device_test_permission():
    service = CollectionService(AsyncMock(), _Runner())
    actor = CurrentUser(None, frozenset({"device.read"}))
    with pytest.raises(NetcomplyError) as exc:
        await service.request_run(trigger="manual", actor=actor)
    assert exc.value.code == ErrorCode.PERMISSION_DENIED


async def test_expired_collection_lease_is_recoverable_and_active_run_conflicts():
    now = datetime.now(UTC)
    active = SimpleNamespace(id=uuid4(), run_id=uuid4(), expires_at=now + timedelta(minutes=5))
    service = CollectionService(AsyncMock(), _Runner())
    service._active_lease = AsyncMock(return_value=active)

    with pytest.raises(NetcomplyError) as exc:
        await service.request_run(
            trigger="manual",
            actor=CurrentUser(None, frozenset({"device.test"})),
        )
    assert exc.value.code == ErrorCode.COLLECTION_ALREADY_RUNNING
    assert exc.value.details == {"collection_run_id": str(active.run_id)}

    active.expires_at = now - timedelta(seconds=1)
    service._recover_lease = AsyncMock()
    service._create_run = AsyncMock(return_value=SimpleNamespace(id=uuid4()))
    run = await service.request_run(
        trigger="scheduled", actor=CurrentUser(None, frozenset({"device.test"}))
    )
    service._recover_lease.assert_awaited_once_with(active)
    service._create_run.assert_awaited_once()
    assert service.runner.runs == [run.id]
