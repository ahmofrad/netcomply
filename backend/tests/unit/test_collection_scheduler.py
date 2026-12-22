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


async def test_request_run_passes_camera_filters_to_new_run():
    service = CollectionService(AsyncMock(), _Runner())
    service._active_lease = AsyncMock(return_value=None)
    run = SimpleNamespace(id=uuid4())
    service._create_run = AsyncMock(return_value=run)
    filters = {"device_types": ["camera", "nvr"], "role": "camera", "site": "HQ"}
    result = await service.request_run(
        trigger="manual",
        actor=CurrentUser(None, frozenset({"device.test"})),
        filters=filters,
    )
    assert result is run
    assert service._create_run.await_args.kwargs["filters"] == filters


async def test_camera_sweep_loop_uses_configured_role_and_site(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from app.inventory.collector import CollectionScheduler

    settings = SimpleNamespace(
        collection_enabled=True,
        camera_sweep_enabled=True,
        camera_sweep_interval_seconds=60,
        camera_sweep_role="camera",
        camera_sweep_site="HQ",
    )

    class _Ctx:
        async def __aenter__(self):
            return AsyncMock()

        async def __aexit__(self, *args):
            return False

    requests = []

    async def fake_request(self, *, trigger, actor, filters=None):
        requests.append((trigger, filters))
        return SimpleNamespace()

    monkeypatch.setattr("app.inventory.collector.get_settings", lambda: settings)
    monkeypatch.setattr(
        "app.inventory.collection_service.CollectionService.request_run", fake_request
    )
    monkeypatch.setattr("app.execution.runner.get_runner", lambda: SimpleNamespace())

    async def cancel_sleep(_seconds):
        raise asyncio.CancelledError

    monkeypatch.setattr("app.inventory.collector.asyncio.sleep", cancel_sleep)
    scheduler = CollectionScheduler(lambda: _Ctx())
    try:
        await scheduler._camera_loop()
    except asyncio.CancelledError:
        pass
    assert requests == [
        (
            "scheduled",
            {"device_types": ["camera", "nvr"], "role": "camera", "site": "HQ"},
        )
    ]
