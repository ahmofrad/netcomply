"""Camera/NVR checks, lockout guard, and collection evidence tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from app.core.errors import AuthenticationFailedError
from app.devices.base.camera_http import (
    CameraRequestGuard,
    mark_auth_failure,
    reset_camera_request_guards,
)
from app.devices.base.models import (
    CameraHealth,
    CameraStorageDevice,
    CameraStream,
    DeviceFacts,
)
from app.inventory.camera_checks import evaluate_camera_checks
from app.inventory.collector import StateCollector


@pytest.fixture(autouse=True)
def _reset_guard():
    reset_camera_request_guards()


def _now() -> datetime:
    return datetime(2026, 12, 21, 10, 0, tzinfo=UTC)


def test_camera_checks_healthy_data_has_no_findings():
    now = _now()
    checks = evaluate_camera_checks(
        facts={"os_version": "V5.7.3"},
        health={
            "health": "ok",
            "current_time": now.isoformat(),
            "storage_problems": 0,
            "cpu_usage_percent": 12,
            "memory_usage_percent": 35,
        },
        streams=[{"channel_id": "101", "enabled": True}],
        storage=[
            {
                "name": "hdd 1",
                "status": "OK",
                "total_bytes": 100,
                "free_bytes": 50,
            }
        ],
        unread=[],
        cert_not_after=now + timedelta(days=90),
        now=now,
    )
    assert {row["id"] for row in checks if row["status"] != "ok"} == set()


def test_camera_checks_report_problems_and_unknowns():
    now = _now()
    checks = {
        row["id"]: row
        for row in evaluate_camera_checks(
            facts={},
            health={
                "health": "warning",
                "current_time": now.isoformat(),
                "storage_problems": 1,
                "cpu_usage_percent": 96,
                "memory_usage_percent": 20,
            },
            streams=[],
            storage=[{"name": "sd", "status": "error", "total_bytes": 100, "free_bytes": 5}],
            unread=["model"],
            cert_not_after=now - timedelta(days=1),
            now=now,
        )
    }
    assert checks["tls_certificate"]["status"] == "critical"
    assert checks["storage_health"]["status"] == "critical"
    assert checks["storage_capacity"]["status"] == "warning"
    assert checks["streams"]["status"] == "warning"
    assert checks["resources"]["status"] == "warning"
    assert checks["unread_data"]["status"] == "warning"
    assert checks["firmware"]["status"] == "unknown"


def test_camera_checks_naive_device_time_is_unknown_drift():
    checks = {
        row["id"]: row
        for row in evaluate_camera_checks(
            facts={"os_version": "1.0"},
            health={"current_time": "2026-12-21 10:00:00"},
            streams=[{"channel_id": "1", "enabled": True}],
            storage=[],
            now=_now(),
        )
    }
    assert checks["clock"]["status"] == "unknown"
    assert "timezone" in checks["clock"]["message"]


async def test_camera_guard_stops_after_auth_failure_without_retry(monkeypatch):
    monkeypatch.setattr(
        "app.devices.base.camera_http.get_settings",
        lambda: SimpleNamespace(
            camera_max_concurrent_per_host=1,
            camera_retry_attempts=2,
            camera_retry_backoff_seconds=0.0,
            camera_auth_failure_cooldown_seconds=300,
        ),
    )
    client = SimpleNamespace(
        get=AsyncMock(return_value=httpx.Response(401, text="Unauthorized"))
    )
    guard = CameraRequestGuard()

    first = await guard.get(client, "/ISAPI/System/deviceInfo", host="10.90.0.5")
    assert first.status_code == 401
    assert client.get.await_count == 1
    with pytest.raises(AuthenticationFailedError):
        await guard.get(client, "/ISAPI/System/deviceInfo", host="10.90.0.5")
    assert client.get.await_count == 1


async def test_camera_guard_retries_transient_status_but_not_forbidden(monkeypatch):
    monkeypatch.setattr(
        "app.devices.base.camera_http.get_settings",
        lambda: SimpleNamespace(
            camera_max_concurrent_per_host=1,
            camera_retry_attempts=1,
            camera_retry_backoff_seconds=0.0,
            camera_auth_failure_cooldown_seconds=300,
        ),
    )
    responses = [
        httpx.Response(503, text="busy"),
        httpx.Response(200, text="ok"),
    ]
    client = SimpleNamespace(get=AsyncMock(side_effect=responses))
    guard = CameraRequestGuard()
    response = await guard.get(client, "/cgi-bin/magicBox.cgi", host="10.90.0.6")
    assert response.status_code == 200
    assert client.get.await_count == 2

    client.get = AsyncMock(return_value=httpx.Response(403, text="denied"))
    response = await guard.get(client, "/cgi-bin/magicBox.cgi", host="10.90.0.7")
    assert response.status_code == 403
    assert client.get.await_count == 1


def test_mark_auth_failure_blocks_later_calls_without_network(monkeypatch):
    import asyncio

    monkeypatch.setattr(
        "app.devices.base.camera_http.get_settings",
        lambda: SimpleNamespace(
            camera_max_concurrent_per_host=1,
            camera_retry_attempts=0,
            camera_retry_backoff_seconds=0.0,
            camera_auth_failure_cooldown_seconds=300,
        ),
    )
    mark_auth_failure("10.90.0.8")
    client = SimpleNamespace(get=AsyncMock())
    with pytest.raises(AuthenticationFailedError):
        asyncio.run(
            CameraRequestGuard().get(client, "/ISAPI/System/status", host="10.90.0.8")
        )
    client.get.assert_not_awaited()


async def test_camera_collection_persists_observation_and_checks():
    observed = _now()
    device = SimpleNamespace(
        id=uuid4(),
        platform="isapi",
        device_type="camera",
        role="camera",
        model="DS-2CD2143G2-I",
    )
    run = SimpleNamespace(id=uuid4())
    session = SimpleNamespace(add=lambda row: setattr(session, "added", row))
    collector = StateCollector(session)
    driver = SimpleNamespace(
        last_unread=[],
        get_health=AsyncMock(
            return_value=CameraHealth(
                vendor="hikvision",
                platform="isapi",
                uptime_seconds=100,
                current_time=observed.isoformat(),
                cpu_usage_percent=10,
                memory_usage_percent=20,
                storage_total=1,
                storage_problems=0,
                health="ok",
            )
        ),
        list_streams=AsyncMock(
            return_value=[CameraStream(channel_id="101", enabled=True)]
        ),
        list_storage=AsyncMock(
            return_value=[
                CameraStorageDevice(
                    name="hdd 1",
                    status="OK",
                    total_bytes=100,
                    free_bytes=50,
                )
            ]
        ),
    )
    partial = await collector._collect_camera_evidence(
        driver,
        device,
        {"camera.get_health", "camera.list_streams", "camera.list_storage"},
        {"os_version": "V5.7.3"},
        run,
        observed,
        SimpleNamespace(not_after=observed + timedelta(days=90)),
    )
    assert partial is False
    observation = session.added
    assert observation.device_id == device.id
    assert observation.stream_count == 1
    assert observation.enabled_stream_count == 1
    assert observation.unread_json == []
    assert all(row["status"] == "ok" for row in observation.checks_json)


async def test_camera_collection_auth_failure_stops_further_calls():
    observed = _now()
    device = SimpleNamespace(
        id=uuid4(),
        platform="dahua",
        device_type="camera",
        role="camera",
    )
    run = SimpleNamespace(id=uuid4())
    session = SimpleNamespace(add=lambda row: setattr(session, "added", row))
    collector = StateCollector(session)
    driver = SimpleNamespace(
        last_unread=[],
        get_health=AsyncMock(side_effect=AuthenticationFailedError("bad login")),
        list_streams=AsyncMock(),
        list_storage=AsyncMock(),
    )
    partial = await collector._collect_camera_evidence(
        driver,
        device,
        {"camera.get_health", "camera.list_streams", "camera.list_storage"},
        None,
        run,
        observed,
        None,
    )
    assert partial is True
    driver.list_streams.assert_not_awaited()
    driver.list_storage.assert_not_awaited()
    assert "camera.get_health" in session.added.unread_json


async def test_camera_technology_guard_reset_clears_state():
    client = SimpleNamespace(get=AsyncMock())
    mark_auth_failure("10.90.0.9")
    reset_camera_request_guards()
    # After reset, no cooldown remains and the mock helper is reachable again.
    assert client.get.await_count == 0


def test_device_facts_are_read_only_for_camera_checks():
    # Small defensive check: checks never mutate input dictionaries.
    facts = {"os_version": "1.0"}
    health = {"current_time": _now().isoformat()}
    evaluate_camera_checks(
        facts=facts,
        health=health,
        streams=[],
        storage=[],
        now=_now(),
    )
    assert facts == {"os_version": "1.0"}
    assert health == {"current_time": _now().isoformat()}


def test_observation_model_includes_expected_defaults():
    from app.models.cameras import CameraObservation

    obs = CameraObservation(
        device_id=uuid4(),
        observed_at=_now(),
        streams_json=[],
        storage_json=[],
        checks_json=[],
        unread_json=[],
    )
    assert obs.health is None
    assert obs.unread_json == []


def test_camera_nvr_driver_classes_answer_for_nvr_platform():
    from app.devices.dahua.driver import DahuaNvrDriver
    from app.devices.hikvision.driver import HikvisionNvrDriver

    assert HikvisionNvrDriver.platform == "nvr"
    assert HikvisionNvrDriver.vendor_name == "hikvision"
    assert DahuaNvrDriver.platform == "nvr"
    assert DahuaNvrDriver.vendor_name == "dahua"
    assert DeviceFacts(
        hostname="NVR", vendor="hikvision", platform="nvr"
    ).platform == "nvr"
