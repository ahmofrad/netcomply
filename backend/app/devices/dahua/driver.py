"""Dahua camera driver over the CGI HTTP API (DEVICE_DRIVERS.md §25l).

Read-only inventory and monitoring for Dahua cameras. The driver sends only
GET requests under /cgi-bin/ and never requests video, audio, or snapshots.
Responses are deterministic key=value text lines.
"""

from __future__ import annotations

import re
import ssl
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.errors import (
    AuthenticationFailedError,
    CommandTimeoutError,
    DeviceUnreachableError,
    ErrorCode,
    NetcomplyError,
    ParsingFailedError,
)
from app.core.security import redact_text
from app.devices.base.camera_http import CameraRequestGuard, mark_auth_failure
from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import (
    CameraChannel,
    CameraHealth,
    CameraRecording,
    CameraStorageDevice,
    CameraStream,
    DeviceFacts,
    HostKeyInfo,
)
from app.devices.base.tls import get_tls_host_key

_MAX_RESPONSE_BYTES = 2_000_000
_MAX_STREAMS = 64
_MAX_STORAGE = 32

_SYSTEM_INFO_NEW = "/cgi-bin/magicBox.cgi?action=getSystemInfoNew"
_SYSTEM_INFO = "/cgi-bin/magicBox.cgi?action=getSystemInfo"
_DEVICE_TYPE = "/cgi-bin/magicBox.cgi?action=getDeviceType"
_SERIAL_NO = "/cgi-bin/magicBox.cgi?action=getSerialNo"
_SOFTWARE_VERSION = "/cgi-bin/magicBox.cgi?action=getSoftwareVersion"
_HARDWARE_VERSION = "/cgi-bin/magicBox.cgi?action=getHardwareVersion"
_MACHINE_NAME = "/cgi-bin/magicBox.cgi?action=getMachineName"
_CURRENT_TIME = "/cgi-bin/global.cgi?action=getCurrentTime"
_ENCODE_CONFIG = "/cgi-bin/configManager.cgi?action=getConfig&name=Encode"
_STORAGE_INFO = "/cgi-bin/storageDevice.cgi?action=getDeviceAllInfo"
_RECORD_STATE = "/cgi-bin/recordManager.cgi?action=getRecordState"
_REMOTE_DEVICE = "/cgi-bin/configManager.cgi?action=getConfig&name=RemoteDevice"
_REMOTE_DEVICE_RE = re.compile(r"^table\.RemoteDevice\[(\d+)\]\.(.+)$")

_OK_STATES = {
    "ok",
    "normal",
    "good",
    "online",
    "available",
    "success",
    "rw",
    "readwrite",
    "read/write",
    "healthy",
}
_TRUE = {"true", "1", "yes", "enabled", "enable", "on"}
_FALSE = {"false", "0", "no", "disabled", "disable", "off"}
_ENCODE_RE = re.compile(r"^table\.Encode\[(\d+)\]\.([A-Za-z]+)\[(\d+)\]\.(.+)$")
_STORAGE_INFO_RE = re.compile(r"^list\.info\[(\d+)\]\.(.+)$")
_STORAGE_DETAIL_RE = re.compile(r"^Detail\[(\d+)\]\.(.+)$")


def _norm(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower())


def _parse_kv(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key:
            out[key] = value.strip()
    if not out:
        raise ParsingFailedError("Dahua returned an unrecognized key=value response.")
    return out


def _kv_get(data: dict[str, str], *names: str) -> str | None:
    wanted = {_norm(name) for name in names}
    for key, value in data.items():
        normalized = _norm(key)
        leaf = _norm(key.rsplit(".", 1)[-1])
        if normalized in wanted or leaf in wanted:
            if value:
                return value
    return None


def _to_int(value: str | None) -> int | None:
    if value is None:
        return None
    match = re.search(r"-?\d+", value.replace(",", ""))
    if not match:
        return None
    try:
        return int(match.group(0))
    except ValueError:
        return None


def _to_float(value: str | None) -> float | None:
    if value is None:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", value.replace(",", ""))
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def _to_bool(value: str | None) -> bool | None:
    if value is None:
        return None
    lower = value.strip().lower()
    if lower in _TRUE:
        return True
    if lower in _FALSE:
        return False
    return None


def _is_problem(value: str | None) -> bool:
    if not value:
        return False
    normalized = value.strip().lower().replace("_", "").replace("-", "")
    return bool(normalized) and normalized not in _OK_STATES


class DahuaCgiDriver:
    platform = "dahua"
    vendor_name = "dahua"

    SUPPORTED = {
        "device.get_facts",
        "camera.get_health",
        "camera.list_streams",
        "camera.list_storage",
        "camera.get_recording",
    }

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._client: httpx.AsyncClient | None = None
        self._transport = transport
        self._target: ConnectionTarget | None = None
        self._guard = CameraRequestGuard()
        self.last_unread: list[str] = []

    def set_auth_failure_handler(self, handler) -> None:
        self._guard.on_auth_failure = handler

    def supported_capabilities(self) -> set[str]:
        return set(self.SUPPORTED)

    # ------------------------------------------------------------- lifecycle

    async def open(self, target: ConnectionTarget, secret: Any) -> None:
        settings = get_settings()
        username = getattr(secret, "username", "") or ""
        password = secret.password or ""
        if not username:
            raise AuthenticationFailedError(
                "A Dahua camera user name is required in the credential profile."
            )
        verify: bool | str
        if settings.dahua_ca_bundle:
            verify = settings.dahua_ca_bundle
        else:
            verify = settings.dahua_verify_tls
        self._target = target
        self._client = httpx.AsyncClient(
            base_url=f"https://{target.host}:{target.port}",
            verify=verify,
            timeout=float(settings.dahua_timeout_seconds),
            auth=httpx.DigestAuth(username, password),
            transport=self._transport,
        )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def get_host_key(self) -> HostKeyInfo | None:
        """TLS pinning via TOFU policy (SECURITY.md §10.1)."""
        if self._target is None:
            return None
        return await get_tls_host_key(self._target.host, self._target.port)

    # ------------------------------------------------------------- transport

    @staticmethod
    def _rejected(response: httpx.Response, message: str) -> NetcomplyError:
        detail = redact_text(response.text)[:300] or "no details"
        return NetcomplyError(
            f"{message} (HTTP {response.status_code}): {detail}",
            code=ErrorCode.COMMAND_REJECTED,
            http_status=502,
        )

    async def _get_bytes(
        self, path: str, *, optional: bool = False, allow_empty: bool = False
    ) -> bytes | None:
        assert self._client is not None
        try:
            host = self._target.host if self._target is not None else ""
            response = await self._guard.get(self._client, path, host=host)
        except httpx.TimeoutException as exc:
            raise CommandTimeoutError(f"The Dahua camera request timed out (GET {path}).") from exc
        except httpx.HTTPError as exc:
            cause = exc.__cause__ or exc.__context__
            if isinstance(cause, ssl.SSLError) or "certificate verify failed" in str(exc).lower():
                raise DeviceUnreachableError(
                    "Dahua camera TLS certificate verification failed. Supply a trusted CA bundle "
                    "(NETCOMPLY_DAHUA_CA_BUNDLE) or use TOFU mode "
                    "(NETCOMPLY_DAHUA_VERIFY_TLS=false)."
                ) from exc
            raise DeviceUnreachableError(
                "The Dahua camera management interface could not be reached."
            ) from exc
        if response.status_code == 401:
            if self._target is not None:
                mark_auth_failure(self._target.host)
            raise AuthenticationFailedError(
                "Authentication failed for the Dahua camera API. Check the credential profile "
                "and camera account permissions."
            )
        if response.status_code == 403:
            raise self._rejected(
                response, "The Dahua camera account is not permitted to read this resource."
            )
        if response.status_code in (404, 405, 501):
            if optional:
                return None
            raise self._rejected(
                response, f"The Dahua camera does not support or has disabled {path}."
            )
        if response.status_code >= 400:
            raise self._rejected(response, "The Dahua camera request was rejected.")
        content = response.content
        if len(content) > _MAX_RESPONSE_BYTES:
            raise ParsingFailedError("Dahua response exceeded the size limit.")
        if not content.strip():
            if allow_empty or optional:
                return b""
            raise ParsingFailedError("Dahua returned an empty response.")
        return content

    async def _get_text(
        self, path: str, *, optional: bool = False, allow_empty: bool = False
    ) -> str | None:
        content = await self._get_bytes(path, optional=optional, allow_empty=allow_empty)
        if content is None:
            return None
        return content.decode("utf-8", errors="replace")

    # --------------------------------------------------------------- reads

    async def _system_info(self) -> dict[str, str]:
        raw = await self._get_text(_SYSTEM_INFO_NEW, optional=True)
        if raw:
            try:
                return _parse_kv(raw)
            except ParsingFailedError:
                pass
        raw = await self._get_text(_SYSTEM_INFO, optional=True)
        if raw:
            return _parse_kv(raw)
        return {}

    async def _optional_action(self, path: str) -> dict[str, str]:
        raw = await self._get_text(path, optional=True)
        if not raw:
            return {}
        try:
            return _parse_kv(raw)
        except ParsingFailedError:
            return {}

    async def get_facts(self) -> DeviceFacts:
        assert self._target is not None
        info = await self._system_info()
        device_type = await self._optional_action(_DEVICE_TYPE)
        serial_no = await self._optional_action(_SERIAL_NO)
        software = await self._optional_action(_SOFTWARE_VERSION)
        hardware = await self._optional_action(_HARDWARE_VERSION)
        machine = await self._optional_action(_MACHINE_NAME)

        model = _kv_get(device_type, "type", "deviceType") or _kv_get(
            info, "deviceType", "deviceClass", "model"
        )
        serial = _kv_get(serial_no, "sn", "serialNumber") or _kv_get(
            info, "serialNumber", "serialNo", "sn"
        )
        firmware = _kv_get(software, "version") or _kv_get(
            info, "softwareVersion", "updateSerial"
        )
        hardware_version = _kv_get(hardware, "version") or _kv_get(info, "hardwareVersion")
        device_name = _kv_get(machine, "name") or _kv_get(
            info, "machineName", "deviceName", "name"
        )
        mac = _kv_get(info, "macAddress", "mac", "physicalAddress")
        if not any(
            (model, serial, firmware, hardware_version, device_name)
        ):
            raise ParsingFailedError("Dahua system info response has no identifying fields.")
        values = {
            "model": model,
            "serial_number": serial,
            "os_version": firmware,
            "device_name": device_name,
            "mac_address": mac,
            "hardware_version": hardware_version,
        }
        self.last_unread = [name for name, value in values.items() if not value]
        return DeviceFacts(
            hostname=self._target.hostname,
            vendor=self.vendor_name,
            platform=self.platform,
            model=model,
            serial_number=serial,
            os_version=firmware,
            device_name=device_name,
            mac_address=mac,
            hardware_version=hardware_version,
        )

    async def list_streams(self) -> list[CameraStream]:
        raw = await self._get_text(_ENCODE_CONFIG)
        assert raw is not None
        data = _parse_kv(raw)
        grouped: dict[tuple[int, str], dict[str, str]] = {}
        for key, value in data.items():
            if not key.startswith("table.Encode["):
                continue
            match = _ENCODE_RE.match(key)
            if match is None:
                continue
            channel, format_name = int(match.group(1)), match.group(2).lower()
            if format_name not in {"mainformat", "extraformat"}:
                continue
            field = match.group(4).lower()
            grouped.setdefault((channel, format_name), {})[field] = value
        if not grouped:
            raise ParsingFailedError("Dahua Encode response has no stream configuration.")
        out: list[CameraStream] = []
        for (channel, format_name), fields in grouped.items():
            width = _to_int(fields.get("video.width"))
            height = _to_int(fields.get("video.height"))
            resolution = f"{width}x{height}" if width and height else None
            if resolution is None:
                resolution = fields.get("video.resolution") or fields.get("resolution")
            enabled = _to_bool(
                fields.get("video.enable")
                or fields.get("enable")
                or fields.get(f"{format_name}.enable")
            )
            out.append(
                CameraStream(
                    channel_id=str(channel + 1),
                    name=fields.get("name") or fields.get("video.name"),
                    stream_type="main" if format_name == "mainformat" else "sub",
                    enabled=enabled,
                    resolution=resolution,
                    codec=fields.get("video.compression") or fields.get("video.codec"),
                    frame_rate=_to_float(fields.get("video.fps") or fields.get("video.framerate")),
                    bitrate_kbps=_to_int(
                        fields.get("video.bitrate")
                        or fields.get("video.bitrateupper")
                        or fields.get("video.bitratecontrol")
                    ),
                )
            )
            if len(out) >= _MAX_STREAMS:
                break
        unread: list[str] = []
        if not out:
            unread.append("streams")
        else:
            for field in ("enabled", "resolution", "codec", "frame_rate", "bitrate_kbps"):
                if all(getattr(row, field) is None for row in out):
                    unread.append(f"stream.{field}")
        self.last_unread = unread
        return out

    async def list_storage(self) -> list[CameraStorageDevice]:
        raw = await self._get_text(_STORAGE_INFO, allow_empty=True)
        if raw is None or not raw.strip():
            self.last_unread = ["storage"]
            return []
        data = _parse_kv(raw)
        info: dict[int, dict[str, Any]] = {}
        for key, value in data.items():
            match = _STORAGE_INFO_RE.match(key)
            if match is None:
                continue
            index = int(match.group(1))
            rest = match.group(2)
            entry = info.setdefault(index, {"fields": {}, "details": {}})
            detail_match = _STORAGE_DETAIL_RE.match(rest)
            if detail_match is not None:
                detail_index = int(detail_match.group(1))
                field = detail_match.group(2).lower()
                entry["details"].setdefault(detail_index, {})[field] = value
            else:
                entry["fields"][rest.lower()] = value
        if len(info) > _MAX_STORAGE:
            info = dict(sorted(info.items())[:_MAX_STORAGE])
        out: list[CameraStorageDevice] = []
        for index in sorted(info):
            entry = info[index]
            fields: dict[str, str] = entry["fields"]
            details: dict[int, dict[str, str]] = entry["details"]
            total: int | None = None
            used: int | None = None
            error = False
            health: str | None = None
            storage_type = fields.get("type")
            path: str | None = None
            for detail_index in sorted(details):
                detail = details[detail_index]
                detail_total = _to_int(detail.get("totalbytes"))
                detail_used = _to_int(detail.get("usedbytes"))
                if detail_total is not None:
                    total = (total or 0) + detail_total
                if detail_used is not None:
                    used = (used or 0) + detail_used
                if (detail.get("iserror") or "").strip().lower() == "true":
                    error = True
                health = health or detail.get("healthdataflag") or None
                storage_type = storage_type or detail.get("type")
                path = path or detail.get("path")
            if total is None:
                total = _to_int(fields.get("totalbytes"))
            if used is None:
                used = _to_int(fields.get("usedbytes"))
            free = (
                total - used
                if total is not None and used is not None and 0 <= used <= total
                else None
            )
            name = fields.get("name") or path or f"Storage {index + 1}"
            status = fields.get("state")
            if error:
                health = "error"
            if health is None and _is_problem(status):
                health = "warning"
            out.append(
                CameraStorageDevice(
                    name=name,
                    type=storage_type,
                    status=status,
                    health=health,
                    total_bytes=total,
                    used_bytes=used,
                    free_bytes=free,
                )
            )
        unread: list[str] = []
        if not out:
            unread.append("storage")
        else:
            for field in ("status", "total_bytes", "free_bytes"):
                if all(getattr(row, field) is None for row in out):
                    unread.append(f"storage.{field}")
        self.last_unread = unread
        return out

    async def get_recording(self) -> CameraRecording:
        """Read recording state only. This never downloads video or tracks."""
        raw = await self._get_text(_RECORD_STATE, optional=True)
        if not raw:
            self.last_unread = ["recording"]
            return CameraRecording(
                available=False,
                supported=True,
                message="The recording state endpoint was not available.",
            )
        try:
            data = _parse_kv(raw)
        except ParsingFailedError as exc:
            self.last_unread = ["recording"]
            return CameraRecording(available=False, supported=True, message=str(exc))
        status = _kv_get(data, "recording", "record", "status", "recordState")
        recording = _to_bool(status)
        if recording is None and status:
            lowered = status.strip().lower()
            if lowered in {"recording", "active", "running"}:
                recording = True
            elif lowered in {"idle", "stopped", "inactive"}:
                recording = False
        last_recorded = _kv_get(
            data, "lastRecordTime", "last_record_time", "lastRecordedTime", "endTime"
        )
        tracks_total = _to_int(_kv_get(data, "tracks", "trackCount", "total"))
        tracks_recording = _to_int(
            _kv_get(data, "recordingTracks", "activeTracks", "recordingCount")
        )
        available = bool(status or last_recorded or tracks_total)
        if tracks_recording is not None and recording is None:
            recording = tracks_recording > 0
        self.last_unread = [] if available else ["recording"]
        return CameraRecording(
            available=available,
            supported=True,
            recording=recording,
            tracks_total=tracks_total,
            tracks_recording=tracks_recording,
            last_recorded_at=last_recorded,
            message=None if available else "Recording state was not reported.",
        )

    async def list_channels(self) -> list[CameraChannel]:
        """Read NVR remote device channel metadata. No live video is requested."""
        raw = await self._get_text(_REMOTE_DEVICE, optional=True)
        if not raw:
            self.last_unread = ["channels"]
            return []
        try:
            data = _parse_kv(raw)
        except ParsingFailedError:
            self.last_unread = ["channels"]
            return []
        grouped: dict[int, dict[str, str]] = {}
        for key, value in data.items():
            match = _REMOTE_DEVICE_RE.match(key)
            if match is None:
                continue
            grouped.setdefault(int(match.group(1)), {})[match.group(2).lower()] = value
        out: list[CameraChannel] = []
        for index in sorted(grouped)[:_MAX_STREAMS]:
            fields = grouped[index]
            out.append(
                CameraChannel(
                    channel_id=str(index + 1),
                    name=fields.get("name"),
                    source_ip=fields.get("address") or fields.get("ip"),
                    source_mac=fields.get("mac") or fields.get("macaddress"),
                    enabled=_to_bool(fields.get("enable")),
                )
            )
        self.last_unread = [] if out else ["channels"]
        return out

    async def get_health(self) -> CameraHealth:
        raw_time = await self._get_text(_CURRENT_TIME)
        assert raw_time is not None
        time_data = _parse_kv(raw_time)
        current_time = _kv_get(time_data, "result", "currentTime", "time")
        if current_time is None:
            raise ParsingFailedError("Dahua getCurrentTime response has no time value.")
        info = await self._system_info()
        uptime = _to_int(
            _kv_get(info, "deviceUpTime", "upTime", "uptime", "deviceRunTime")
        )
        cpu = _to_float(
            _kv_get(info, "cpuUsage", "cpuUtilization", "cpuUsagePercent", "cpuPercent")
        )
        memory = _to_float(
            _kv_get(
                info,
                "memoryUsage",
                "memoryUtilization",
                "memoryUsagePercent",
                "memoryPercent",
            )
        )
        rows = await self.list_storage()
        storage_unread = list(self.last_unread)
        problems = sum(
            1 for row in rows if _is_problem(row.status) or _is_problem(row.health)
        )
        values = {
            "uptime_seconds": uptime,
            "current_time": current_time,
            "cpu_usage_percent": cpu,
            "memory_usage_percent": memory,
        }
        unread = [name for name, value in values.items() if value is None]
        unread.extend(item for item in storage_unread if item not in unread)
        self.last_unread = unread
        return CameraHealth(
            vendor=self.vendor_name,
            platform=self.platform,
            uptime_seconds=uptime,
            current_time=current_time,
            cpu_usage_percent=cpu,
            memory_usage_percent=memory,
            storage_total=len(rows),
            storage_problems=problems,
            health="warning" if problems else "ok",
        )


class DahuaNvrDriver(DahuaCgiDriver):
    """Read-only Dahua NVR monitoring over the same CGI resources."""

    platform = "nvr"
    vendor_name = "dahua"
    SUPPORTED = set(DahuaCgiDriver.SUPPORTED) | {"camera.list_channels"}
