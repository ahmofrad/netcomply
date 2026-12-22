"""Integration tests for camera follow-up API endpoints and persisted evidence."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

pytestmark = pytest.mark.integration


def _ip() -> str:
    value = uuid.uuid4().int
    return f"10.{(value >> 16) % 200 + 20}.{(value >> 8) % 200 + 20}.{value % 200 + 20}"


async def _create_device(client, *, platform: str, device_type: str, role: str, vendor: str):
    response = await client.post(
        "/api/v1/devices",
        json={
            "hostname": f"CAM-{platform}-{uuid.uuid4().hex[:8]}",
            "management_ip": _ip(),
            "vendor": vendor,
            "platform": platform,
            "device_type": device_type,
            "role": role,
            "transport": {"type": "https", "port": 443},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_camera_fleet_history_reports_links_thresholds_and_cooldowns(client):
    from app.database.session import get_sessionmaker
    from app.models.cameras import (
        CameraHostCooldown,
        CameraLink,
        CameraObservation,
    )

    camera = await _create_device(
        client, platform="isapi", device_type="camera", role="camera", vendor="hikvision"
    )
    nvr = await _create_device(
        client, platform="nvr", device_type="nvr", role="nvr", vendor="hikvision"
    )
    camera_id = uuid.UUID(camera["id"])
    nvr_id = uuid.UUID(nvr["id"])
    now = datetime.now(UTC)

    async with get_sessionmaker()() as session:
        for index, observed in enumerate((now - timedelta(hours=1), now)):
            session.add(
                CameraObservation(
                    device_id=camera_id,
                    observed_at=observed,
                    health="warning" if index else "ok",
                    uptime_seconds=100,
                    current_time=observed.isoformat(),
                    cpu_usage_percent=95 if index else 20,
                    memory_usage_percent=30,
                    storage_total=1,
                    storage_problems=0,
                    stream_count=1,
                    enabled_stream_count=1,
                    cert_not_after=now + timedelta(days=20),
                    health_json={"health": "ok", "cpu_usage_percent": 20},
                    streams_json=[
                        {"channel_id": "101", "enabled": True, "resolution": "1920x1080"}
                    ],
                    storage_json=[
                        {
                            "name": "hdd",
                            "status": "OK",
                            "total_bytes": 1000,
                            "free_bytes": 800 - index * 100,
                        }
                    ],
                    checks_json=[
                        {
                            "id": "resources",
                            "label": "CPU and memory",
                            "status": "warning" if index else "ok",
                            "message": "High resource usage.",
                            "passed": not index,
                        }
                    ],
                    unread_json=["model"],
                    recording_json={"available": True, "supported": True, "recording": True},
                    channels_json=[],
                    retention_json={"available": index == 1, "estimated_days_left": 7.0},
                    changes_json=[
                        {"field": "health", "from": "ok", "to": "warning"}
                    ]
                    if index
                    else [],
                )
            )
        link = CameraLink(
            camera_id=camera_id,
            nvr_id=nvr_id,
            source="nvr_discovery",
            status="proposed",
            channel_id="1",
            evidence_json={"matched_by": "source_ip", "source_ip": camera["management_ip"]},
        )
        session.add(link)
        session.add(
            CameraHostCooldown(
                host="192.0.2.50",
                blocked_until=now + timedelta(minutes=10),
                failure_count=3,
                last_failure_at=now,
                last_device_id=camera_id,
            )
        )
        await session.commit()
        link_id = link.id

    health = await client.get("/api/v1/cameras/health", params={"search": camera["hostname"]})
    assert health.status_code == 200, health.text
    payload = health.json()
    assert payload["total"] == 1
    assert payload["proposed_links"] >= 1
    item = payload["items"][0]
    assert item["device"]["id"] == camera["id"]
    assert item["status"] == "warning"
    assert item["unread"] == ["model"]
    assert item["recording"]["recording"] is True
    assert item["retention"]["estimated_days_left"] == 7.0
    assert item["changes"][0]["field"] == "health"
    assert "network_context" in item

    history = await client.get(f"/api/v1/cameras/devices/{camera['id']}/history")
    assert history.status_code == 200, history.text
    history_payload = history.json()
    assert len(history_payload["items"]) == 2
    assert history_payload["items"][0]["streams"][0]["channel_id"] == "101"

    unread = await client.get("/api/v1/cameras/unread-report")
    assert unread.status_code == 200, unread.text
    unread_payload = unread.json()
    assert any(row["field"] == "model" for row in unread_payload["unread_fields"])

    links = await client.get("/api/v1/cameras/links")
    assert links.status_code == 200, links.text
    proposals = links.json()["proposed"]
    assert any(row["id"] == str(link_id) for row in proposals)

    confirm = await client.post(f"/api/v1/cameras/links/{link_id}/confirm")
    assert confirm.status_code == 200, confirm.text
    assert confirm.json()["status"] == "confirmed"

    impact = await client.get(f"/api/v1/devices/{nvr['id']}/impact")
    assert impact.status_code == 200, impact.text
    assert impact.json()["affected_cameras"] == 1
    assert impact.json()["cameras"][0]["id"] == camera["id"]

    put_global = await client.put(
        "/api/v1/cameras/thresholds", json={"storage_min_free_percent": 42}
    )
    assert put_global.status_code == 200, put_global.text
    assert put_global.json()["thresholds"]["storage_min_free_percent"] == 42

    put_device = await client.put(
        "/api/v1/cameras/thresholds",
        json={"device_id": camera["id"], "storage_min_free_percent": 55},
    )
    assert put_device.status_code == 200, put_device.text
    assert put_device.json()["thresholds"]["storage_min_free_percent"] == 55
    device_get = await client.get(
        "/api/v1/cameras/thresholds", params={"device_id": camera["id"]}
    )
    assert device_get.json()["thresholds"]["storage_min_free_percent"] == 55
    assert device_get.json()["thresholds"]["clock_drift_seconds"] == 300

    cooldowns = await client.get("/api/v1/cameras/cooldowns")
    assert cooldowns.status_code == 200, cooldowns.text
    assert any(row["host"] == "192.0.2.50" and row["active"] for row in cooldowns.json()["items"])
    cleared = await client.delete("/api/v1/cameras/cooldowns/192.0.2.50")
    assert cleared.status_code == 204, cleared.text
    cooldowns_after = await client.get("/api/v1/cameras/cooldowns")
    assert not any(
        row["host"] == "192.0.2.50" for row in cooldowns_after.json()["items"]
    )

    sweep = await client.post(
        "/api/v1/cameras/sweep", json={"device_ids": [camera["id"]]}
    )
    assert sweep.status_code == 202, sweep.text
    assert sweep.json()["status"] == "QUEUED"


async def test_fleet_health_uses_only_latest_observation_per_device(client):
    from app.database.session import get_sessionmaker
    from app.models.cameras import CameraObservation

    first = await _create_device(
        client, platform="isapi", device_type="camera", role="camera", vendor="hikvision"
    )
    second = await _create_device(
        client, platform="dahua", device_type="camera", role="camera", vendor="dahua"
    )
    now = datetime.now(UTC)

    async with get_sessionmaker()() as session:
        for device, latest_health in ((first, "ok"), (second, "warning")):
            device_id = uuid.UUID(device["id"])
            older_health = "critical" if device is first else "ok"
            for hours_ago, health_value in (
                (2, "unknown"),
                (1, older_health),
                (0, latest_health),
            ):
                session.add(
                    CameraObservation(
                        device_id=device_id,
                        observed_at=now - timedelta(hours=hours_ago),
                        health=health_value,
                        health_json={"health": health_value},
                        checks_json=[
                            {
                                "id": "health",
                                "label": "Device health",
                                "status": health_value,
                                "message": f"Health is {health_value}.",
                                "passed": health_value == "ok",
                            }
                        ],
                    )
                )
        await session.commit()

    for device, expected in ((first, "ok"), (second, "warning")):
        response = await client.get(
            "/api/v1/cameras/health", params={"search": device["hostname"]}
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["total"] == 1
        item = payload["items"][0]
        assert item["device"]["id"] == device["id"]
        assert item["status"] == expected


async def test_onvif_device_create_and_threshold_scope_validation(client):
    camera = await _create_device(
        client, platform="onvif", device_type="camera", role="camera", vendor="generic"
    )
    assert camera["platform"] == "onvif"
    assert camera["vendor"] == "generic"
    bad = await client.put(
        "/api/v1/cameras/thresholds",
        json={
            "device_id": camera["id"],
            "site_id": str(uuid.uuid4()),
            "storage_min_free_percent": 10,
        },
    )
    assert bad.status_code == 422, bad.text
