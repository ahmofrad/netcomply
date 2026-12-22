"""Hikvision and Dahua camera integration tests.

Uses httpx.MockTransport with Digest auth instead of real cameras. No camera is
contacted and every request is checked to be read-only metadata.
"""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _reset_camera_guard():
    from app.devices.base.camera_http import reset_camera_request_guards

    reset_camera_request_guards()

_WWW_AUTH = 'Digest realm="camera", nonce="nonce123", qop="auth", algorithm=MD5'

_HIK_INFO = """<DeviceInfo>
  <deviceName>Front Door</deviceName>
  <model>DS-2CD2143G2-I</model>
  <serialNumber>DS-SN-001</serialNumber>
  <macAddress>aa:bb:cc:dd:ee:01</macAddress>
  <firmwareVersion>V5.7.3</firmwareVersion>
  <firmwareReleasedDate>build 230401</firmwareReleasedDate>
</DeviceInfo>"""
_HIK_STATUS = """<DeviceStatus>
  <deviceUpTime>86400</deviceUpTime>
  <currentDeviceTime>2026-12-21T10:00:00+04:00</currentDeviceTime>
  <cpuUtilization>12</cpuUtilization><memoryUtilization>35</memoryUtilization>
</DeviceStatus>"""
_HIK_STREAMS = """<StreamingChannelList><StreamingChannel>
  <id>101</id><channelName>Front Door Main</channelName><enabled>true</enabled>
  <Video><videoCodecType>H.265</videoCodecType>
    <videoResolutionWidth>2688</videoResolutionWidth>
    <videoResolutionHeight>1520</videoResolutionHeight>
    <maxFrameRate>2000</maxFrameRate><vbrUpperCap>4096</vbrUpperCap></Video>
</StreamingChannel></StreamingChannelList>"""
_HIK_STORAGE = """<Storage><hddList><hdd>
  <id>1</id><storageType>HDD</storageType><status>OK</status>
  <capacity>1907729</capacity><freeSpace>1275753</freeSpace><property>RW</property>
</hdd></hddList></Storage>"""


def _digest_or_401(request: httpx.Request) -> httpx.Response | None:
    if not request.headers.get("authorization", "").startswith("Digest "):
        return httpx.Response(
            401, headers={"WWW-Authenticate": _WWW_AUTH}, text="Unauthorized"
        )
    return None


class _FakeHikvision:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, request.url.path))
        auth = _digest_or_401(request)
        if auth is not None:
            return auth
        path = request.url.path
        if path == "/ISAPI/System/deviceInfo":
            return httpx.Response(200, text=_HIK_INFO)
        if path == "/ISAPI/System/status":
            return httpx.Response(200, text=_HIK_STATUS)
        if path == "/ISAPI/Streaming/channels":
            return httpx.Response(200, text=_HIK_STREAMS)
        if path == "/ISAPI/ContentMgmt/Storage":
            return httpx.Response(200, text=_HIK_STORAGE)
        if path == "/ISAPI/Smart/storageDetection":
            return httpx.Response(404, text="not found")
        return httpx.Response(404, text="not found")


class _FakeDahua:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        entry = f"{request.url.path}?{request.url.query.decode()}"
        self.requests.append((request.method, entry))
        auth = _digest_or_401(request)
        if auth is not None:
            return auth
        path = request.url.path
        action = request.url.params.get("action")
        name = request.url.params.get("name")
        if path == "/cgi-bin/magicBox.cgi" and action == "getSystemInfoNew":
            return httpx.Response(
                200,
                text=(
                    "info.deviceType=IPC-HFW2431S-S-S2\n"
                    "info.serialNumber=DH-SN-001\n"
                    "info.softwareVersion=2.800.0000000.0.R\n"
                    "info.hardwareVersion=1.00\n"
                    "info.machineName=Front Gate\n"
                    "info.macAddress=aa:bb:cc:dd:ee:02\n"
                    "info.deviceUpTime=3600\n"
                    "info.cpuUsage=22\n"
                    "info.memoryUsage=48"
                ),
            )
        if path == "/cgi-bin/magicBox.cgi" and action == "getDeviceType":
            return httpx.Response(200, text="type=IPC-HFW2431S-S-S2")
        if path == "/cgi-bin/magicBox.cgi" and action == "getSerialNo":
            return httpx.Response(200, text="sn=DH-SN-001")
        if path == "/cgi-bin/magicBox.cgi" and action == "getSoftwareVersion":
            return httpx.Response(200, text="version=2.800.0000000.0.R,build:2023-05-01")
        if path == "/cgi-bin/magicBox.cgi" and action == "getHardwareVersion":
            return httpx.Response(200, text="version=1.00")
        if path == "/cgi-bin/magicBox.cgi" and action == "getMachineName":
            return httpx.Response(200, text="name=Front Gate")
        if path == "/cgi-bin/global.cgi" and action == "getCurrentTime":
            return httpx.Response(200, text="result=2026-12-21 10:00:00")
        if path == "/cgi-bin/configManager.cgi" and name == "Encode":
            return httpx.Response(
                200,
                text=(
                    "table.Encode[0].MainFormat[0].Video.Width=2688\n"
                    "table.Encode[0].MainFormat[0].Video.Height=1520\n"
                    "table.Encode[0].MainFormat[0].Video.Compression=H.265\n"
                    "table.Encode[0].MainFormat[0].Video.FPS=20\n"
                    "table.Encode[0].MainFormat[0].Video.BitRate=4096\n"
                    "table.Encode[0].MainFormat[0].Video.Enable=true\n"
                    "table.Encode[0].ExtraFormat[0].Video.Width=704\n"
                    "table.Encode[0].ExtraFormat[0].Video.Height=480\n"
                    "table.Encode[0].ExtraFormat[0].Video.Compression=H.264\n"
                    "table.Encode[0].ExtraFormat[0].Video.FPS=15\n"
                    "table.Encode[0].ExtraFormat[0].Video.BitRate=512"
                ),
            )
        if path == "/cgi-bin/storageDevice.cgi" and action == "getDeviceAllInfo":
            return httpx.Response(
                200,
                text=(
                    "list.info[0].Name=/dev/sda\n"
                    "list.info[0].State=Success\n"
                    "list.info[0].Detail[0].TotalBytes=1000000000\n"
                    "list.info[0].Detail[0].UsedBytes=250000000\n"
                    "list.info[0].Detail[0].IsError=false\n"
                    "list.info[0].Detail[0].Type=SD"
                ),
            )
        return httpx.Response(404, text="not found")


async def _wait(client, task_id: str, states: set[str], timeout_seconds: float = 20.0) -> dict:
    body: dict = {}
    for _ in range(int(timeout_seconds * 10)):
        body = (await client.get(f"/api/v1/tasks/{task_id}")).json()
        if body["status"] in states:
            return body
        await asyncio.sleep(0.1)
    raise AssertionError(f"Task {task_id} stuck at {body.get('status')}")


def _patch_drivers(monkeypatch, hik: _FakeHikvision, dahua: _FakeDahua) -> None:
    from app.devices import registry as dev_registry
    from app.devices.dahua.driver import DahuaCgiDriver
    from app.devices.hikvision.driver import HikvisionIsapiDriver

    orig_create = dev_registry.create

    def fake_create(device):
        if device.platform == "isapi":
            return HikvisionIsapiDriver(transport=httpx.MockTransport(hik.handler))
        if device.platform == "dahua":
            return DahuaCgiDriver(transport=httpx.MockTransport(dahua.handler))
        return orig_create(device)

    monkeypatch.setattr(dev_registry, "create", fake_create)

    async def no_hk(_host: str, _port: int):
        return None

    monkeypatch.setattr("app.devices.hikvision.driver.get_tls_host_key", no_hk)
    monkeypatch.setattr("app.devices.dahua.driver.get_tls_host_key", no_hk)


async def _create_camera_device(client, platform: str) -> str:
    is_hik = platform == "isapi"
    cred = (
        await client.post(
            "/api/v1/credential-profiles",
            json={
                "name": f"cam-{uuid.uuid4().hex[:6]}",
                "secret": {"username": "viewer", "password": "secret"},
            },
        )
    ).json()["id"]
    created = await client.post(
        "/api/v1/devices",
        json={
            "hostname": f"CAM-{platform.upper()}-{uuid.uuid4().hex[:6]}",
            "management_ip": f"10.91.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}",
            "vendor": "hikvision" if is_hik else "dahua",
            "platform": platform,
            "device_type": "camera",
            "role": "camera",
            "transport": {"type": "https", "port": 443},
            "credential_profile_id": cred,
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["device_type"] == "camera"
    assert body["role"] == "camera"
    assert body["transport"] == {"type": "https", "port": 443}
    return body["id"]


async def test_create_camera_devices_and_read_only_capabilities(client, monkeypatch):
    hik = _FakeHikvision()
    dahua = _FakeDahua()
    _patch_drivers(monkeypatch, hik, dahua)
    hik_id = await _create_camera_device(client, "isapi")
    dahua_id = await _create_camera_device(client, "dahua")

    for device_id, platform in ((hik_id, "isapi"), (dahua_id, "dahua")):
        results: dict[str, dict] = {}
        for capability in (
            "device.get_facts",
            "camera.get_health",
            "camera.list_streams",
            "camera.list_storage",
        ):
            task = (
                await client.post(
                    "/api/v1/tasks",
                    json={
                        "type": "OBSERVE",
                        "targets": {"device_ids": [device_id]},
                        "actions": [{"capability": capability, "parameters": {}}],
                    },
                )
            ).json()
            final = await _wait(client, task["id"], {"SUCCESS", "FAILED"})
            assert final["status"] == "SUCCESS", (capability, final.get("error_message"))
            item = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()["items"][0]
            results[capability] = item["data"]
        facts = results["device.get_facts"]["facts"]
        assert facts["platform"] == platform
        assert facts["device_type" if "device_type" in facts else "model"]
        health = results["camera.get_health"]["camera_health"]
        assert health["platform"] == platform
        assert health["storage_total"] == 1
        assert results["camera.list_streams"]["camera_streams"]
        assert results["camera.list_storage"]["camera_storage"][0]["status"] in {
            "OK",
            "Success",
        }
        audit = (
            await client.get(f"/api/v1/audit-events?task_id={task['id']}")
        ).json()
        event_types = {row["event_type"] for row in audit["items"]}
        assert "task.created" in event_types
        assert "execution.completed" in event_types

    for fake in (hik, dahua):
        assert all(method == "GET" for method, _ in fake.requests)
        for _, target in fake.requests:
            lower = target.lower()
            assert "rtsp" not in lower
            assert "snapshot" not in lower
            assert "picture" not in lower

    rejected = await client.post(
        "/api/v1/tasks",
        json={
            "type": "OBSERVE",
            "targets": {"device_ids": [hik_id]},
            "actions": [{"capability": "camera.reboot", "parameters": {}}],
        },
    )
    assert rejected.status_code in {400, 422}, rejected.text


async def test_camera_permissions_allow_operator_reads_and_deny_viewer_tasks(
    client, monkeypatch
):
    hik = _FakeHikvision()
    dahua = _FakeDahua()
    _patch_drivers(monkeypatch, hik, dahua)
    device_id = await _create_camera_device(client, "isapi")

    suffix = uuid.uuid4().hex[:6]
    for username, role in ((f"cam-view-{suffix}", "viewer"), (f"cam-op-{suffix}", "operator")):
        created = await client.post(
            "/api/v1/users",
            json={"username": username, "password": "test-password-123", "roles": [role]},
        )
        assert created.status_code == 201, created.text

    viewer_login = (
        await client.post(
            "/api/v1/auth/login",
            json={"username": f"cam-view-{suffix}", "password": "test-password-123"},
        )
    ).json()["access_token"]
    viewer_headers = {"Authorization": f"Bearer {viewer_login}"}
    viewer_me = (await client.get("/api/v1/auth/me", headers=viewer_headers)).json()
    assert {
        "camera.get_health",
        "camera.list_streams",
        "camera.list_storage",
    }.issubset(set(viewer_me["permissions"]))
    viewer_task = await client.post(
        "/api/v1/tasks",
        headers=viewer_headers,
        json={
            "type": "OBSERVE",
            "targets": {"device_ids": [device_id]},
            "actions": [{"capability": "camera.list_storage", "parameters": {}}],
        },
    )
    assert viewer_task.status_code == 403

    operator_login = (
        await client.post(
            "/api/v1/auth/login",
            json={"username": f"cam-op-{suffix}", "password": "test-password-123"},
        )
    ).json()["access_token"]
    operator_headers = {"Authorization": f"Bearer {operator_login}"}
    operator_task = await client.post(
        "/api/v1/tasks",
        headers=operator_headers,
        json={
            "type": "OBSERVE",
            "targets": {"device_ids": [device_id]},
            "actions": [{"capability": "camera.list_storage", "parameters": {}}],
        },
    )
    assert operator_task.status_code == 201, operator_task.text
    final = await _wait(client, operator_task.json()["id"], {"SUCCESS", "FAILED"})
    assert final["status"] == "SUCCESS", final.get("error_message")


async def test_camera_checks_reads_latest_observation_and_nvr_impact(client):
    from datetime import UTC, datetime

    from app.database.session import get_sessionmaker
    from app.models.cameras import CameraLink, CameraObservation

    camera_id = await _create_camera_device(client, "isapi")
    nvr_response = await client.post(
        "/api/v1/devices",
        json={
            "hostname": f"NVR-{uuid.uuid4().hex[:6]}",
            "management_ip": f"10.92.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}",
            "vendor": "hikvision",
            "platform": "nvr",
            "device_type": "nvr",
            "role": "nvr",
            "transport": {"type": "https", "port": 443},
        },
    )
    assert nvr_response.status_code == 201, nvr_response.text
    nvr = nvr_response.json()
    assert nvr["device_type"] == "nvr"
    assert nvr["role"] == "nvr"

    async def checks_task() -> dict:
        task = (
            await client.post(
                "/api/v1/tasks",
                json={
                    "type": "OBSERVE",
                    "targets": {"device_ids": [camera_id]},
                    "actions": [{"capability": "camera.get_checks", "parameters": {}}],
                },
            )
        ).json()
        final = await _wait(client, task["id"], {"SUCCESS", "FAILED"})
        assert final["status"] == "SUCCESS", final.get("error_message")
        return (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()[
            "items"
        ][0]["data"]

    before = await checks_task()
    assert before["available"] is False
    assert before["checks"] == []

    observed = datetime.now(UTC)
    async with get_sessionmaker()() as session:
        session.add(
            CameraObservation(
                device_id=uuid.UUID(camera_id),
                observed_at=observed,
                health="ok",
                current_time=observed.isoformat(),
                storage_total=1,
                storage_problems=0,
                stream_count=1,
                enabled_stream_count=1,
                health_json={"health": "ok"},
                streams_json=[{"channel_id": "101", "enabled": True}],
                storage_json=[{"name": "hdd 1", "status": "OK"}],
                checks_json=[
                    {"id": "storage_health", "label": "Storage health", "status": "ok"}
                ],
                unread_json=["model"],
            )
        )
        session.add(
            CameraLink(
                camera_id=uuid.UUID(camera_id),
                nvr_id=uuid.UUID(nvr["id"]),
                source="test",
            )
        )
        await session.commit()

    after = await checks_task()
    assert after["available"] is True
    assert after["observed_at"] == observed.isoformat()
    assert after["checks"][0]["status"] == "ok"
    assert after["unread"] == ["model"]
    assert after["impact"]["affected_nvrs"] == 1
    assert after["impact"]["nvrs"][0]["id"] == nvr["id"]
