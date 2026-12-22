"""Hikvision ISAPI and Dahua CGI read-only camera driver tests.

Uses httpx.MockTransport with a Digest challenge. No real camera is contacted.
"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from app.core.errors import (
    AuthenticationFailedError,
    CommandTimeoutError,
    DeviceUnreachableError,
    ErrorCode,
    NetcomplyError,
    ParsingFailedError,
)
from app.devices.base.camera_http import reset_camera_request_guards
from app.devices.base.driver import ConnectionTarget
from app.devices.dahua.driver import DahuaCgiDriver
from app.devices.hikvision.driver import HikvisionIsapiDriver

_WWW_AUTH = 'Digest realm="camera", nonce="nonce123", qop="auth", algorithm=MD5'


@pytest.fixture(autouse=True)
def _reset_camera_guard():
    reset_camera_request_guards()


def _secret(username: str = "viewer", password: str = "secret") -> SimpleNamespace:  # noqa: S107
    return SimpleNamespace(username=username, password=password, enable_secret=None)


def _target(platform: str, hostname: str = "CAM-01", host: str = "10.90.0.10") -> ConnectionTarget:
    return ConnectionTarget(
        host=host, port=443, platform=platform, device_id=f"{platform}-1", hostname=hostname
    )


def _digest_response(request: httpx.Request, *, bad_auth: bool) -> httpx.Response | None:
    auth = request.headers.get("authorization", "")
    if bad_auth or not auth.startswith("Digest "):
        return httpx.Response(
            401, headers={"WWW-Authenticate": _WWW_AUTH}, text="Unauthorized"
        )
    return None


_HIK_DEVICE_INFO = """<?xml version="1.0" encoding="UTF-8"?>
<DeviceInfo version="2.0">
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
  <cpuUtilization>12</cpuUtilization>
  <memoryUtilization>35</memoryUtilization>
</DeviceStatus>"""

_HIK_STREAMS = """<StreamingChannelList>
  <StreamingChannel>
    <id>101</id><channelName>Front Door Main</channelName><enabled>true</enabled>
    <Video><videoCodecType>H.265</videoCodecType>
      <videoResolutionWidth>2688</videoResolutionWidth>
      <videoResolutionHeight>1520</videoResolutionHeight>
      <maxFrameRate>2000</maxFrameRate><vbrUpperCap>4096</vbrUpperCap></Video>
  </StreamingChannel>
  <StreamingChannel>
    <id>102</id><channelName>Front Door Sub</channelName><enabled>true</enabled>
    <Video><videoCodecType>H.264</videoCodecType>
      <videoResolutionWidth>640</videoResolutionWidth>
      <videoResolutionHeight>480</videoResolutionHeight>
      <maxFrameRate>1500</maxFrameRate><vbrUpperCap>512</vbrUpperCap></Video>
  </StreamingChannel>
</StreamingChannelList>"""

_HIK_STORAGE = """<Storage><hddList><hdd>
  <id>1</id><storageType>HDD</storageType><status>OK</status>
  <capacity>1907729</capacity><freeSpace>1275753</freeSpace><property>RW</property>
</hdd></hddList></Storage>"""

_HIK_PATHS = {
    "/ISAPI/System/deviceInfo",
    "/ISAPI/System/status",
    "/ISAPI/Streaming/channels",
    "/ISAPI/ContentMgmt/Storage",
    "/ISAPI/Smart/storageDetection",
}


class FakeHikvision:
    def __init__(self) -> None:
        self.bad_auth = False
        self.requests: list[tuple[str, str]] = []
        self.forbidden_path: str | None = None
        self.missing_path: str | None = None
        self.timeout_path: str | None = None
        self.malformed_path: str | None = None
        self.oversize_path: str | None = None
        self.empty_storage = False
        self.detection_xml: str | None = None
        self.connect_error = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, request.url.path))
        if self.connect_error:
            raise httpx.ConnectError("certificate verify failed", request=request)
        auth = _digest_response(request, bad_auth=self.bad_auth)
        if auth is not None:
            return auth
        path = request.url.path
        if self.timeout_path == path:
            raise httpx.ReadTimeout("timeout", request=request)
        if self.forbidden_path == path:
            return httpx.Response(403, text="forbidden")
        if self.missing_path == path:
            return httpx.Response(404, text="not found")
        if self.malformed_path == path:
            return httpx.Response(200, text="<DeviceInfo><broken>")
        if self.oversize_path == path:
            return httpx.Response(200, content=b"<DeviceInfo>" + b"x" * 2_100_000)
        if path == "/ISAPI/System/deviceInfo":
            return httpx.Response(200, text=_HIK_DEVICE_INFO)
        if path == "/ISAPI/System/status":
            return httpx.Response(200, text=_HIK_STATUS)
        if path == "/ISAPI/Streaming/channels":
            return httpx.Response(200, text=_HIK_STREAMS)
        if path == "/ISAPI/ContentMgmt/Storage":
            if self.empty_storage:
                return httpx.Response(200, text="")
            return httpx.Response(200, text=_HIK_STORAGE)
        if path == "/ISAPI/Smart/storageDetection":
            if self.detection_xml is None:
                return httpx.Response(404, text="not found")
            return httpx.Response(200, text=self.detection_xml)
        return httpx.Response(404, text="not found")


_DAHUA_INFO_NEW = """info.deviceType=IPC-HFW2431S-S-S2
info.serialNumber=DH-SN-001
info.softwareVersion=2.800.0000000.0.R
info.hardwareVersion=1.00
info.machineName=Front Gate
info.macAddress=aa:bb:cc:dd:ee:02
info.deviceUpTime=3600
info.cpuUsage=22
info.memoryUsage=48"""

_DAHUA_ENCODE = """table.Encode[0].MainFormat[0].Video.Width=2688
table.Encode[0].MainFormat[0].Video.Height=1520
table.Encode[0].MainFormat[0].Video.Compression=H.265
table.Encode[0].MainFormat[0].Video.FPS=20
table.Encode[0].MainFormat[0].Video.BitRate=4096
table.Encode[0].MainFormat[0].Video.Enable=true
table.Encode[0].ExtraFormat[0].Video.Width=704
table.Encode[0].ExtraFormat[0].Video.Height=480
table.Encode[0].ExtraFormat[0].Video.Compression=H.264
table.Encode[0].ExtraFormat[0].Video.FPS=15
table.Encode[0].ExtraFormat[0].Video.BitRate=512
table.Encode[0].ExtraFormat[0].Video.Enable=true"""

_DAHUA_STORAGE = """list.info[0].Name=/dev/sda
list.info[0].State=Success
list.info[0].Detail[0].TotalBytes=1000000000
list.info[0].Detail[0].UsedBytes=250000000
list.info[0].Detail[0].IsError=false
list.info[0].Detail[0].Path=/mnt/sd
list.info[0].Detail[0].Type=SD"""


class FakeDahua:
    def __init__(self) -> None:
        self.bad_auth = False
        self.requests: list[tuple[str, str]] = []
        self.old_info_only = False
        self.forbidden_action: str | None = None
        self.missing_action: str | None = None
        self.timeout_action: str | None = None
        self.malformed_action: str | None = None
        self.oversize_action: str | None = None
        self.empty_storage = False
        self.connect_error = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        action = request.url.params.get("action")
        name = request.url.params.get("name")
        key = f"{path}?action={action}" + (f"&name={name}" if name else "")
        self.requests.append((request.method, key))
        if self.connect_error:
            raise httpx.ConnectError("certificate verify failed", request=request)
        auth = _digest_response(request, bad_auth=self.bad_auth)
        if auth is not None:
            return auth
        if self.timeout_action == key:
            raise httpx.ReadTimeout("timeout", request=request)
        if self.forbidden_action == key:
            return httpx.Response(403, text="forbidden")
        if self.missing_action == key:
            return httpx.Response(404, text="not found")
        if self.malformed_action == key:
            return httpx.Response(200, text="this is not key value text")
        if self.oversize_action == key:
            return httpx.Response(200, content=b"x" * 2_100_000)
        if path == "/cgi-bin/magicBox.cgi" and action == "getSystemInfoNew":
            if self.old_info_only:
                return httpx.Response(404, text="not found")
            return httpx.Response(200, text=_DAHUA_INFO_NEW)
        if path == "/cgi-bin/magicBox.cgi" and action == "getSystemInfo":
            return httpx.Response(200, text=_DAHUA_INFO_NEW)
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
            return httpx.Response(200, text=_DAHUA_ENCODE)
        if path == "/cgi-bin/storageDevice.cgi" and action == "getDeviceAllInfo":
            if self.empty_storage:
                return httpx.Response(200, text="")
            return httpx.Response(200, text=_DAHUA_STORAGE)
        return httpx.Response(404, text="not found")


@pytest.mark.parametrize(
    "driver_cls,fake,platform",
    [
        (HikvisionIsapiDriver, FakeHikvision, "isapi"),
        (DahuaCgiDriver, FakeDahua, "dahua"),
    ],
)
async def test_camera_facts_and_health(driver_cls, fake, platform):
    device = fake()
    driver = driver_cls(transport=httpx.MockTransport(device.handler))
    await driver.open(_target(platform), _secret())
    try:
        facts = await driver.get_facts()
        assert facts.vendor == ("hikvision" if platform == "isapi" else "dahua")
        assert facts.platform == platform
        assert facts.model in {"DS-2CD2143G2-I", "IPC-HFW2431S-S-S2"}
        assert facts.serial_number in {"DS-SN-001", "DH-SN-001"}
        assert facts.device_name in {"Front Door", "Front Gate"}
        assert facts.mac_address is not None
        if platform == "isapi":
            assert facts.os_version == "V5.7.3 (build 230401)"
        else:
            assert facts.os_version is not None and facts.os_version.startswith("2.800")

        health = await driver.get_health()
        assert health.vendor == ("hikvision" if platform == "isapi" else "dahua")
        assert health.platform == platform
        assert health.uptime_seconds in {86400, 3600}
        assert health.storage_total == 1
        assert health.storage_problems == 0
        assert health.health == "ok"
        assert health.current_time is not None
        assert health.cpu_usage_percent is not None
        assert health.memory_usage_percent is not None
    finally:
        await driver.close()

    # Read-only: only GET requests and only the documented metadata endpoints.
    assert all(method == "GET" for method, _ in device.requests)
    for _, target in device.requests:
        lower = target.lower()
        assert "rtsp" not in lower
        assert "snapshot" not in lower
        assert "picture" not in lower
        assert "mediafilefind" not in lower
        if platform == "isapi":
            assert target.split("?", 1)[0] in _HIK_PATHS
        else:
            assert target.startswith("/cgi-bin/")


async def test_hikvision_streams_and_storage():
    fake = FakeHikvision()
    driver = HikvisionIsapiDriver(transport=httpx.MockTransport(fake.handler))
    await driver.open(_target("isapi"), _secret())
    try:
        streams = await driver.list_streams()
        storage = await driver.list_storage()
    finally:
        await driver.close()
    assert len(streams) == 2
    assert streams[0].channel_id == "101"
    assert streams[0].resolution == "2688x1520"
    assert streams[0].codec == "H.265"
    assert streams[0].frame_rate == 20.0
    assert streams[0].bitrate_kbps == 4096
    assert streams[0].enabled is True
    assert len(storage) == 1
    assert storage[0].name == "hdd 1"
    assert storage[0].type == "HDD"
    assert storage[0].status == "OK"
    assert storage[0].total_bytes == 1907729 * 1024 * 1024
    assert storage[0].free_bytes == 1275753 * 1024 * 1024
    assert storage[0].used_bytes == storage[0].total_bytes - storage[0].free_bytes


async def test_dahua_streams_and_storage():
    fake = FakeDahua()
    driver = DahuaCgiDriver(transport=httpx.MockTransport(fake.handler))
    await driver.open(_target("dahua"), _secret())
    try:
        streams = await driver.list_streams()
        storage = await driver.list_storage()
    finally:
        await driver.close()
    assert len(streams) == 2
    main = next(row for row in streams if row.stream_type == "main")
    sub = next(row for row in streams if row.stream_type == "sub")
    assert main.channel_id == "1"
    assert main.resolution == "2688x1520"
    assert main.codec == "H.265"
    assert main.frame_rate == 20.0
    assert main.bitrate_kbps == 4096
    assert sub.resolution == "704x480"
    assert len(storage) == 1
    assert storage[0].name == "/dev/sda"
    assert storage[0].status == "Success"
    assert storage[0].total_bytes == 1000000000
    assert storage[0].used_bytes == 250000000
    assert storage[0].free_bytes == 750000000
    assert storage[0].type == "SD"


@pytest.mark.parametrize(
    "driver_cls,fake,platform",
    [
        (HikvisionIsapiDriver, FakeHikvision, "isapi"),
        (DahuaCgiDriver, FakeDahua, "dahua"),
    ],
)
async def test_camera_bad_auth_does_not_loop(driver_cls, fake, platform):
    device = fake()
    device.bad_auth = True
    driver = driver_cls(transport=httpx.MockTransport(device.handler))
    await driver.open(_target(platform), _secret())
    try:
        with pytest.raises(AuthenticationFailedError):
            await driver.get_facts()
    finally:
        await driver.close()
    # One unauthenticated challenge plus one Digest attempt; no lockout loop.
    assert len(device.requests) == 2
    assert all(method == "GET" for method, _ in device.requests)


@pytest.mark.parametrize(
    "driver_cls,fake,platform",
    [
        (HikvisionIsapiDriver, FakeHikvision, "isapi"),
        (DahuaCgiDriver, FakeDahua, "dahua"),
    ],
)
async def test_camera_permission_missing_and_transport_errors(driver_cls, fake, platform):
    device = fake()
    target = _target(platform)
    if platform == "isapi":
        device.forbidden_path = "/ISAPI/System/deviceInfo"
    else:
        device.forbidden_action = (
            "/cgi-bin/magicBox.cgi?action=getDeviceType"
        )
    driver = driver_cls(transport=httpx.MockTransport(device.handler))
    await driver.open(target, _secret())
    try:
        with pytest.raises(NetcomplyError) as exc:
            await driver.get_facts()
        assert exc.value.code == ErrorCode.COMMAND_REJECTED
        assert "not permitted" in exc.value.message
    finally:
        await driver.close()

    device = fake()
    if platform == "isapi":
        device.missing_path = "/ISAPI/System/deviceInfo"
    else:
        device.missing_action = "/cgi-bin/global.cgi?action=getCurrentTime"
    driver = driver_cls(transport=httpx.MockTransport(device.handler))
    await driver.open(target, _secret())
    try:
        with pytest.raises(NetcomplyError) as exc:
            if platform == "isapi":
                await driver.get_facts()
            else:
                await driver.get_health()
        assert exc.value.code == ErrorCode.COMMAND_REJECTED
        assert "does not support or has disabled" in exc.value.message
    finally:
        await driver.close()

    device = fake()
    if platform == "isapi":
        device.timeout_path = "/ISAPI/System/deviceInfo"
    else:
        device.timeout_action = "/cgi-bin/magicBox.cgi?action=getSystemInfoNew"
    driver = driver_cls(transport=httpx.MockTransport(device.handler))
    await driver.open(target, _secret())
    try:
        with pytest.raises(CommandTimeoutError):
            await driver.get_facts()
    finally:
        await driver.close()

    device = fake()
    device.connect_error = True
    driver = driver_cls(transport=httpx.MockTransport(device.handler))
    await driver.open(target, _secret())
    try:
        with pytest.raises(DeviceUnreachableError):
            await driver.get_facts()
    finally:
        await driver.close()


@pytest.mark.parametrize(
    "driver_cls,fake,platform",
    [
        (HikvisionIsapiDriver, FakeHikvision, "isapi"),
        (DahuaCgiDriver, FakeDahua, "dahua"),
    ],
)
async def test_camera_malformed_and_oversized_responses(driver_cls, fake, platform):
    target = _target(platform)
    modes = (
        ("malformed_path", "oversize_path")
        if platform == "isapi"
        else ("malformed_action", "oversize_action")
    )
    for mode in modes:
        device = fake()
        if platform == "isapi":
            setattr(device, mode, "/ISAPI/System/deviceInfo")
        else:
            setattr(device, mode, "/cgi-bin/configManager.cgi?action=getConfig&name=Encode")
        driver = driver_cls(transport=httpx.MockTransport(device.handler))
        await driver.open(target, _secret())
        try:
            with pytest.raises(ParsingFailedError):
                if platform == "isapi":
                    await driver.get_facts()
                else:
                    await driver.list_streams()
        finally:
            await driver.close()


async def test_camera_empty_storage_and_optional_endpoint_fallbacks():
    hik = FakeHikvision()
    hik.empty_storage = True
    hik.detection_xml = "<StorageDetection><healthState>abnormal</healthState></StorageDetection>"
    driver = HikvisionIsapiDriver(transport=httpx.MockTransport(hik.handler))
    await driver.open(_target("isapi"), _secret())
    try:
        assert await driver.list_storage() == []
        health = await driver.get_health()
    finally:
        await driver.close()
    assert health.storage_total == 0
    assert health.storage_problems == 1
    assert health.health == "warning"

    dahua = FakeDahua()
    dahua.empty_storage = True
    dahua.old_info_only = True
    driver = DahuaCgiDriver(transport=httpx.MockTransport(dahua.handler))
    await driver.open(_target("dahua"), _secret())
    try:
        assert await driver.list_storage() == []
        facts = await driver.get_facts()
    finally:
        await driver.close()
    assert facts.serial_number == "DH-SN-001"


@pytest.mark.parametrize(
    "driver_cls,fake,platform",
    [
        (HikvisionIsapiDriver, FakeHikvision, "isapi"),
        (DahuaCgiDriver, FakeDahua, "dahua"),
    ],
)
async def test_camera_requires_username_and_fingerprint_helper(driver_cls, fake, platform):
    driver = driver_cls(transport=httpx.MockTransport(fake().handler))
    with pytest.raises(AuthenticationFailedError):
        await driver.open(_target(platform), _secret(username=""))
    assert driver.supported_capabilities() == {
        "device.get_facts",
        "camera.get_health",
        "camera.list_streams",
        "camera.list_storage",
        "camera.get_recording",
    }
