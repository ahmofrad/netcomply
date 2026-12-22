"""Focused tests for camera follow-up features."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import httpx

from app.devices.base.camera_http import CameraRequestGuard, reset_camera_request_guards
from app.devices.base.driver import ConnectionTarget
from app.devices.hikvision.driver import HikvisionNvrDriver
from app.devices.onvif.driver import OnvifDriver
from app.inventory.camera_checks import evaluate_camera_checks
from app.inventory.camera_service import detect_camera_changes, forecast_storage_retention
from app.inventory.collector import CollectionScheduler
from app.models.cameras import CameraObservation


def _now() -> datetime:
    return datetime(2026, 12, 22, 10, 0, tzinfo=UTC)


def test_thresholds_change_check_outcomes():
    now = _now()
    checks = {
        row["id"]: row
        for row in evaluate_camera_checks(
            facts={"os_version": "1.0"},
            health={
                "current_time": (now - timedelta(seconds=200)).isoformat(),
                "cpu_usage_percent": 75,
                "memory_usage_percent": 60,
                "storage_problems": 0,
            },
            streams=[{"channel_id": "1", "enabled": True}],
            storage=[{"name": "sd", "total_bytes": 100, "free_bytes": 15}],
            cert_not_after=now + timedelta(days=20),
            thresholds={
                "cert_warning_days": 10,
                "storage_min_free_percent": 20,
                "clock_drift_seconds": 500,
                "cpu_warn_percent": 80,
            },
            now=now,
        )
    }
    assert checks["tls_certificate"]["status"] == "ok"
    assert checks["storage_capacity"]["status"] == "warning"
    assert checks["clock"]["status"] == "ok"
    assert checks["resources"]["status"] == "ok"


def test_retention_forecast_and_retention_check():
    now = _now()
    previous = CameraObservation(
        device_id=uuid4(),
        observed_at=now - timedelta(days=1),
        storage_json=[{"name": "hdd", "total_bytes": 1000, "free_bytes": 800}],
        streams_json=[{"channel_id": "1", "enabled": True}],
        checks_json=[],
        unread_json=[],
    )
    current_storage = [{"name": "hdd", "total_bytes": 1000, "free_bytes": 700}]
    forecast = forecast_storage_retention(previous, current_storage, now)
    assert forecast is not None and forecast["available"] is True
    assert forecast["daily_growth_bytes"] == 100
    assert forecast["estimated_days_left"] == 7.0
    checks = {
        row["id"]: row
        for row in evaluate_camera_checks(
            facts={"os_version": "1.0"},
            health={"storage_problems": 0, "current_time": now.isoformat()},
            streams=[{"channel_id": "1", "enabled": True}],
            storage=current_storage,
            retention=forecast,
            thresholds={"retention_warn_days": 10},
            now=now,
        )
    }
    assert checks["storage_retention"]["status"] == "warning"


def test_change_detection_reports_stream_storage_and_recording_changes():
    now = _now()
    previous = CameraObservation(
        device_id=uuid4(),
        observed_at=now - timedelta(hours=1),
        health="ok",
        stream_count=1,
        enabled_stream_count=1,
        storage_json=[{"name": "hdd", "total_bytes": 1000, "free_bytes": 500}],
        streams_json=[{"channel_id": "1", "enabled": True}],
        checks_json=[],
        unread_json=[],
        recording_json={"available": True, "recording": True},
        channels_json=[],
    )
    changes = detect_camera_changes(
        previous,
        health="warning",
        stream_count=0,
        enabled_stream_count=0,
        storage_rows=[{"name": "hdd", "total_bytes": 1000, "free_bytes": 400}],
        cert_not_after=None,
        recording={"available": True, "recording": False},
        channels=[{"channel_id": "1", "name": "cam"}],
        streams=[],
    )
    fields = {item["field"] for item in changes}
    assert {"health", "stream_count", "storage_free_bytes", "recording", "channel_count"} <= fields
    assert "stream_configuration" in fields


def test_recording_check_reports_active_and_inactive():
    now = _now()
    base = dict(
        facts={"os_version": "1"},
        health={"current_time": now.isoformat(), "storage_problems": 0},
        streams=[{"channel_id": "1", "enabled": True}],
        storage=[{"name": "hdd", "total_bytes": 100, "free_bytes": 50}],
        now=now,
    )
    active = {
        row["id"]: row
        for row in evaluate_camera_checks(
            **base, recording={"available": True, "supported": True, "recording": True}
        )
    }
    inactive = {
        row["id"]: row
        for row in evaluate_camera_checks(
            **base, recording={"available": True, "supported": True, "recording": False}
        )
    }
    assert active["recording"]["status"] == "ok"
    assert inactive["recording"]["status"] == "warning"


async def test_guard_calls_auth_failure_callback_once(monkeypatch):
    reset_camera_request_guards()
    import app.devices.base.camera_http as module

    monkeypatch.setattr(
        module,
        "get_settings",
        lambda: SimpleNamespace(
            camera_max_concurrent_per_host=1,
            camera_retry_attempts=2,
            camera_retry_backoff_seconds=0.0,
            camera_auth_failure_cooldown_seconds=300,
        ),
    )
    calls = []

    async def callback(host: str) -> None:
        calls.append(host)

    client = SimpleNamespace(get=_async_return(httpx.Response(401, text="no")))
    guard = CameraRequestGuard()
    guard.on_auth_failure = callback
    response = await guard.get(client, "/x", host="10.0.0.5")
    assert response.status_code == 401
    assert calls == ["10.0.0.5"]


def _async_return(value):
    async def _call(*_args, **_kwargs):
        return value

    return _call


async def test_hikvision_nvr_recording_and_channel_discovery():
    nvr = HikvisionNvrDriver(transport=httpx.MockTransport(_hik_nvr_handler))
    await nvr.open(
        ConnectionTarget(
            host="10.0.0.10", port=443, platform="nvr", device_id="1", hostname="nvr"
        ),
        SimpleNamespace(username="ro", password="secret"),
    )
    try:
        assert "camera.get_recording" in nvr.supported_capabilities()
        assert "camera.list_channels" in nvr.supported_capabilities()
        recording = await nvr.get_recording()
        assert recording.available is True
        assert recording.recording is True
        assert recording.tracks_total == 2
        channels = await nvr.list_channels()
        assert len(channels) == 1
        assert channels[0].channel_id == "1"
        assert channels[0].source_ip == "10.0.0.21"
        assert channels[0].name == "CAM-Gate"
    finally:
        await nvr.close()


async def _hik_nvr_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path.endswith("/record/status"):
        return httpx.Response(
            200,
            text=(
                "<RecordStatus><TrackList>"
                "<Track><id>1</id><status>recording</status></Track>"
                "<Track><id>2</id><status>idle</status></Track>"
                "</TrackList></RecordStatus>"
            ),
        )
    if path.endswith("/InputProxy/channels"):
        return httpx.Response(
            200,
            text=(
                "<InputProxyChannelList><InputProxyChannel>"
                "<id>1</id><name>CAM-Gate</name>"
                "<sourceIP>10.0.0.21</sourceIP><enabled>true</enabled>"
                "</InputProxyChannel></InputProxyChannelList>"
            ),
        )
    return httpx.Response(404, text="not found")


async def test_onvif_driver_uses_only_fixed_read_actions():
    actions: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode()
        for name in (
            "GetDeviceInformation",
            "GetSystemDateAndTime",
            "GetProfiles",
            "GetStreamUri",
            "GetSnapshotUri",
            "SetHostname",
            "PTZ",
        ):
            if f":{name}" in body:
                actions.append(name)
        if "GetDeviceInformation" in body:
            return httpx.Response(
                200,
                text=(
                    '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
                    '<s:Body><tds:GetDeviceInformationResponse '
                    'xmlns:tds="http://www.onvif.org/ver10/device/wsdl">'
                    "<tds:Manufacturer>Acme</tds:Manufacturer>"
                    "<tds:Model>Cam-1</tds:Model>"
                    "<tds:FirmwareVersion>1.2</tds:FirmwareVersion>"
                    "<tds:SerialNumber>SN1</tds:SerialNumber>"
                    "</tds:GetDeviceInformationResponse></s:Body></s:Envelope>"
                ),
            )
        if "GetSystemDateAndTime" in body:
            return httpx.Response(
                200,
                text=(
                    '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
                    '<s:Body><tds:GetSystemDateAndTimeResponse '
                    'xmlns:tds="http://www.onvif.org/ver10/device/wsdl">'
                    '<tds:SystemDateAndTime><tt:UTCDateTime xmlns:tt="http://www.onvif.org/ver10/schema">'
                    "<tt:Date><tt:Year>2026</tt:Year><tt:Month>12</tt:Month><tt:Day>22</tt:Day></tt:Date>"
                    "<tt:Time><tt:Hour>10</tt:Hour><tt:Minute>0</tt:Minute><tt:Second>0</tt:Second></tt:Time>"
                    "</tt:UTCDateTime></tds:SystemDateAndTime>"
                    "</tds:GetSystemDateAndTimeResponse></s:Body></s:Envelope>"
                ),
            )
        return httpx.Response(
            200,
            text=(
                '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
                '<s:Body><trt:GetProfilesResponse xmlns:trt="http://www.onvif.org/ver10/media/wsdl">'
                '<trt:Profiles token="p1" xmlns:tt="http://www.onvif.org/ver10/schema">'
                "<tt:Name>Main</tt:Name>"
                "<tt:VideoEncoderConfiguration><tt:Encoding>H264</tt:Encoding>"
                "<tt:Resolution><tt:Width>1920</tt:Width><tt:Height>1080</tt:Height></tt:Resolution>"
                "<tt:RateControl><tt:FrameRateLimit>15</tt:FrameRateLimit>"
                "<tt:BitrateLimit>2048</tt:BitrateLimit></tt:RateControl>"
                "</tt:VideoEncoderConfiguration></trt:Profiles>"
                "</trt:GetProfilesResponse></s:Body></s:Envelope>"
            ),
        )

    driver = OnvifDriver(transport=httpx.MockTransport(handler))
    await driver.open(
        ConnectionTarget(
            host="10.0.0.30", port=443, platform="onvif", device_id="1", hostname="cam"
        ),
        SimpleNamespace(username="ro", password="secret"),
    )
    try:
        facts = await driver.get_facts()
        assert facts.model == "Cam-1"
        assert facts.vendor == "generic"
        health = await driver.get_health()
        assert health.current_time == "2026-12-22T10:00:00Z"
        streams = await driver.list_streams()
        assert streams[0].resolution == "1920x1080"
        assert streams[0].codec == "H264"
        assert await driver.list_storage() == []
        assert "GetDeviceInformation" in actions
        assert "GetSystemDateAndTime" in actions
        assert "GetProfiles" in actions
        forbidden = ("GetStreamUri", "GetSnapshotUri", "SetHostname", "PTZ")
        assert not any(action in actions for action in forbidden)
    finally:
        await driver.close()


def test_multiple_camera_schedule_parser_and_fallback():
    settings = SimpleNamespace(
        camera_sweep_interval_seconds=3600,
        camera_sweep_role="",
        camera_sweep_site="",
        camera_sweep_schedules_json=(
            '[{"name":"tower","interval_seconds":300,"site":"HQ"},'
            '{"name":"gate","interval_seconds":600,"role":"camera"}]'
        ),
        camera_sweep_jitter_seconds=10,
    )
    entries = CollectionScheduler._camera_schedule_entries(settings)
    assert [e["name"] for e in entries] == ["tower", "gate"]
    assert entries[0]["interval_seconds"] == 300
    assert entries[0]["site"] == "HQ"
    settings.camera_sweep_schedules_json = '{"bad": true}'
    fallback = CollectionScheduler._camera_schedule_entries(settings)
    assert fallback[0]["name"] == "default"
