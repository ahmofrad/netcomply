"""Hikvision camera driver over the ISAPI HTTPS API (DEVICE_DRIVERS.md §25l).

Read-only inventory and monitoring for Hikvision DS-2CD cameras. The driver
sends only GET requests under /ISAPI/ and never requests video, audio, or
snapshots. Responses are parsed deterministically with defusedxml.
"""

from __future__ import annotations

import re
import ssl
from typing import Any

import httpx
from defusedxml import ElementTree as ET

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

_DEVICE_INFO = "/ISAPI/System/deviceInfo"
_SYSTEM_STATUS = "/ISAPI/System/status"
_STREAM_CHANNELS = "/ISAPI/Streaming/channels"
_STORAGE = "/ISAPI/ContentMgmt/Storage"
_STORAGE_DETECTION = "/ISAPI/Smart/storageDetection"
_RECORD_STATUS = "/ISAPI/ContentMgmt/record/status"
_INPUT_CHANNELS = "/ISAPI/ContentMgmt/InputProxy/channels"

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


def _snake(tag: str) -> str:
    name = tag.rsplit("}", 1)[-1]
    name = re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()
    return re.sub(r"[^a-z0-9_]+", "_", name).strip("_") or "value"


def _xml_value(element: Any) -> Any:
    children = list(element)
    if not children:
        return (element.text or "").strip()
    out: dict[str, Any] = {}
    for child in children:
        key = _snake(str(child.tag))
        value = _xml_value(child)
        if key in out:
            if isinstance(out[key], list):
                out[key].append(value)
            else:
                out[key] = [out[key], value]
        else:
            out[key] = value
    for key, value in element.attrib.items():
        out.setdefault(_snake(str(key)), str(value).strip())
    return out


def _parse_xml(content: bytes) -> dict[str, Any]:
    if not content.strip():
        raise ParsingFailedError("Hikvision returned an empty XML response.")
    if len(content) > _MAX_RESPONSE_BYTES:
        raise ParsingFailedError("Hikvision response exceeded the size limit.")
    try:
        root = ET.fromstring(content)
    except Exception as exc:
        raise ParsingFailedError("Hikvision returned a malformed XML response.") from exc
    parsed = _xml_value(root)
    if not isinstance(parsed, dict) or not parsed:
        raise ParsingFailedError("Hikvision returned an empty XML response.")
    return parsed


def _find_value(node: Any, *names: str) -> str | None:
    wanted = set(names)
    if isinstance(node, dict):
        for key, value in node.items():
            if key in wanted and not isinstance(value, (dict, list)):
                text = str(value).strip()
                if text:
                    return text
        for value in node.values():
            found = _find_value(value, *names)
            if found is not None:
                return found
    elif isinstance(node, list):
        for item in node:
            found = _find_value(item, *names)
            if found is not None:
                return found
    return None


def _find_entries(node: Any, key: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(node, dict):
        value = node.get(key)
        if isinstance(value, dict):
            found.append(value)
        elif isinstance(value, list):
            found.extend(item for item in value if isinstance(item, dict))
        if not found:
            for child in node.values():
                found.extend(_find_entries(child, key))
    elif isinstance(node, list):
        for child in node:
            found.extend(_find_entries(child, key))
    return found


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


def _mb_to_bytes(value: str | None) -> int | None:
    number = _to_int(value)
    if number is None or number < 0:
        return None
    return number * 1024 * 1024


def _storage_rows(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    marker_keys = (
        "capacity",
        "free_space",
        "storage_type",
        "hdd_type",
        "health_state",
    )
    rows: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if len(rows) >= _MAX_STORAGE:
            return
        if isinstance(node, dict):
            if any(
                key in node and not isinstance(node[key], (dict, list))
                for key in marker_keys
            ) and any(
                key in node for key in ("status", "state", "id", "name", "path", "property")
            ):
                rows.append(node)
                return
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(parsed)
    return rows


def _is_problem(*values: str | None) -> bool:
    for value in values:
        if not value:
            continue
        normalized = value.strip().lower().replace("_", "").replace("-", "")
        if normalized and normalized not in _OK_STATES:
            return True
    return False


def _storage_from_row(row: dict[str, Any]) -> CameraStorageDevice:
    storage_type = _find_value(row, "storage_type", "hdd_type", "type")
    name = _find_value(row, "path", "name")
    total: int | None = None
    free: int | None = None
    used: int | None = None
    if _find_value(row, "total_bytes", "capacity_bytes") is not None:
        total = _to_int(_find_value(row, "total_bytes", "capacity_bytes"))
    elif _find_value(row, "capacity") is not None:
        total = _mb_to_bytes(_find_value(row, "capacity"))
    if _find_value(row, "free_bytes") is not None:
        free = _to_int(_find_value(row, "free_bytes"))
    elif _find_value(row, "free_space") is not None:
        free = _mb_to_bytes(_find_value(row, "free_space"))
    if _find_value(row, "used_bytes") is not None:
        used = _to_int(_find_value(row, "used_bytes"))
    elif total is not None and free is not None and 0 <= free <= total:
        used = total - free
    if name is None:
        prefix = (storage_type or "storage").lower()
        storage_id = _find_value(row, "id")
        name = f"{prefix} {storage_id}".strip() if storage_id else prefix
    return CameraStorageDevice(
        name=name,
        type=storage_type,
        status=_find_value(row, "status", "state"),
        health=_find_value(row, "health_state", "health"),
        total_bytes=total,
        used_bytes=used,
        free_bytes=free,
    )


class HikvisionIsapiDriver:
    platform = "isapi"
    vendor_name = "hikvision"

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
                "A Hikvision camera user name is required in the credential profile."
            )
        verify: bool | str
        if settings.hikvision_ca_bundle:
            verify = settings.hikvision_ca_bundle
        else:
            verify = settings.hikvision_verify_tls
        self._target = target
        self._client = httpx.AsyncClient(
            base_url=f"https://{target.host}:{target.port}",
            verify=verify,
            timeout=float(settings.hikvision_timeout_seconds),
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
            raise CommandTimeoutError(
                f"The Hikvision camera request timed out (GET {path})."
            ) from exc
        except httpx.HTTPError as exc:
            cause = exc.__cause__ or exc.__context__
            if isinstance(cause, ssl.SSLError) or "certificate verify failed" in str(exc).lower():
                raise DeviceUnreachableError(
                    "Hikvision camera TLS certificate verification failed. Supply a trusted CA "
                    "bundle (NETCOMPLY_HIKVISION_CA_BUNDLE) or use TOFU mode "
                    "(NETCOMPLY_HIKVISION_VERIFY_TLS=false)."
                ) from exc
            raise DeviceUnreachableError(
                "The Hikvision camera management interface could not be reached."
            ) from exc
        if response.status_code == 401:
            if self._target is not None:
                mark_auth_failure(self._target.host)
            raise AuthenticationFailedError(
                "Authentication failed for the Hikvision camera API. Check the credential "
                "profile and camera account permissions."
            )
        if response.status_code == 403:
            raise self._rejected(
                response, "The Hikvision camera account is not permitted to read this resource."
            )
        if response.status_code in (404, 405, 501):
            if optional:
                return None
            raise self._rejected(
                response, f"The Hikvision camera does not support or has disabled {path}."
            )
        if response.status_code >= 400:
            raise self._rejected(response, "The Hikvision camera request was rejected.")
        content = response.content
        if len(content) > _MAX_RESPONSE_BYTES:
            raise ParsingFailedError("Hikvision response exceeded the size limit.")
        if not content.strip():
            if allow_empty:
                return b""
            raise ParsingFailedError("Hikvision returned an empty response.")
        return content

    # --------------------------------------------------------------- reads

    async def get_facts(self) -> DeviceFacts:
        assert self._target is not None
        content = await self._get_bytes(_DEVICE_INFO)
        assert content is not None
        parsed = _parse_xml(content)
        model = _find_value(parsed, "model", "device_model")
        serial = _find_value(parsed, "serial_number", "serial")
        firmware = _find_value(parsed, "firmware_version", "software_version")
        released = _find_value(
            parsed, "firmware_released_date", "firmware_build_date", "build_date"
        )
        device_name = _find_value(parsed, "device_name")
        mac = _find_value(parsed, "mac_address", "mac")
        if not any((model, serial, firmware, device_name, mac)):
            raise ParsingFailedError("Hikvision deviceInfo response has no identifying fields.")
        os_version = None
        if firmware and released:
            os_version = f"{firmware} ({released})"
        elif firmware:
            os_version = firmware
        values = {
            "model": model,
            "serial_number": serial,
            "os_version": os_version,
            "device_name": device_name,
            "mac_address": mac,
        }
        self.last_unread = [name for name, value in values.items() if not value]
        return DeviceFacts(
            hostname=self._target.hostname,
            vendor=self.vendor_name,
            platform=self.platform,
            model=model,
            serial_number=serial,
            os_version=os_version,
            device_name=device_name,
            mac_address=mac,
        )

    async def _stream_rows(self) -> list[CameraStream]:
        content = await self._get_bytes(_STREAM_CHANNELS)
        assert content is not None
        parsed = _parse_xml(content)
        entries = _find_entries(parsed, "streaming_channel")
        out: list[CameraStream] = []
        for index, row in enumerate(entries[:_MAX_STREAMS]):
            channel_id = _find_value(row, "id", "channel_id", "streaming_channel_id") or str(
                index + 1
            )
            width = _to_int(_find_value(row, "video_resolution_width", "resolution_width", "width"))
            height = _to_int(
                _find_value(row, "video_resolution_height", "resolution_height", "height")
            )
            resolution = _find_value(row, "video_resolution", "resolution")
            if resolution is None and width and height:
                resolution = f"{width}x{height}"
            frame_rate = _to_float(_find_value(row, "max_frame_rate", "frame_rate", "fps"))
            if frame_rate is not None and frame_rate > 200:
                frame_rate = frame_rate / 100.0
            bitrate = _to_int(
                _find_value(row, "vbr_upper_cap", "bitrate", "video_bitrate", "constant_bit_rate")
            )
            out.append(
                CameraStream(
                    channel_id=channel_id,
                    name=_find_value(row, "channel_name", "name"),
                    enabled=_to_bool(_find_value(row, "enabled", "enable")),
                    resolution=resolution,
                    codec=_find_value(
                        row, "video_codec_type", "codec", "compression", "video_codec"
                    ),
                    frame_rate=frame_rate,
                    bitrate_kbps=bitrate,
                )
            )
        return out

    async def list_streams(self) -> list[CameraStream]:
        rows = await self._stream_rows()
        unread: list[str] = []
        if not rows:
            unread.append("streams")
        else:
            for field in ("enabled", "resolution", "codec", "frame_rate", "bitrate_kbps"):
                if all(getattr(row, field) is None for row in rows):
                    unread.append(f"stream.{field}")
        self.last_unread = unread
        return rows

    async def _storage_rows(self) -> list[dict[str, Any]]:
        content = await self._get_bytes(_STORAGE, allow_empty=True)
        if content is None or not content.strip():
            return []
        parsed = _parse_xml(content)
        return _storage_rows(parsed)

    async def list_storage(self) -> list[CameraStorageDevice]:
        rows = await self._storage_rows()
        out = [_storage_from_row(row) for row in rows[:_MAX_STORAGE]]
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
        content = await self._get_bytes(_RECORD_STATUS, optional=True)
        if not content:
            self.last_unread = ["recording"]
            return CameraRecording(
                available=False,
                supported=True,
                message="The recording status endpoint was not available.",
            )
        try:
            parsed = _parse_xml(content)
        except ParsingFailedError as exc:
            self.last_unread = ["recording"]
            return CameraRecording(available=False, supported=True, message=str(exc))
        tracks = _find_entries(parsed, "track") or _find_entries(parsed, "record_track")
        status_text = _find_value(
            parsed,
            "recording_status",
            "record_status",
            "status",
            "recording",
            "record_enable",
        )
        lowered = (status_text or "").strip().lower()
        recording: bool | None = None
        if lowered in _TRUE or lowered in {"recording", "active", "running"}:
            recording = True
        elif lowered in _FALSE or lowered in {"idle", "stopped", "inactive"}:
            recording = False
        elif status_text is None:
            recording = None
        tracks_total = len(tracks) if tracks else _to_int(
            _find_value(parsed, "track_number", "track_count", "max_track")
        )
        tracks_recording: int | None = None
        if tracks:
            count = 0
            for row in tracks:
                state = str(
                    _find_value(row, "status", "track_status", "recording_status", "enabled")
                    or ""
                ).lower()
                if state in _TRUE or state in {"recording", "active", "running"}:
                    count += 1
            tracks_recording = count
        last_recorded = _find_value(
            parsed, "last_record_time", "last_recorded_time", "last_record"
        )
        available = bool(status_text or tracks or last_recorded)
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
        """Read NVR input channel metadata. No live video is requested."""
        content = await self._get_bytes(_INPUT_CHANNELS, optional=True)
        if not content:
            self.last_unread = ["channels"]
            return []
        try:
            parsed = _parse_xml(content)
        except ParsingFailedError:
            self.last_unread = ["channels"]
            return []
        entries = _find_entries(parsed, "input_proxy_channel") or _find_entries(
            parsed, "ip_channel"
        )
        out: list[CameraChannel] = []
        for index, row in enumerate(entries[:_MAX_STREAMS]):
            channel_id = _find_value(row, "id", "channel_id") or str(index + 1)
            out.append(
                CameraChannel(
                    channel_id=channel_id,
                    name=_find_value(row, "name", "channel_name", "device_name"),
                    source_ip=_find_value(
                        row, "source_ip", "source_i_p", "ip_address", "i_p", "ip", "address"
                    ),
                    source_mac=_find_value(
                        row, "source_mac", "source_m_a_c", "mac_address", "m_a_c", "mac"
                    ),
                    enabled=_to_bool(_find_value(row, "enabled", "enable")),
                )
            )
        self.last_unread = [] if out else ["channels"]
        return out

    async def _detection_problems(self) -> int | None:
        try:
            content = await self._get_bytes(_STORAGE_DETECTION, optional=True)
        except NetcomplyError as exc:
            if exc.code == ErrorCode.COMMAND_REJECTED:
                return None
            raise
        if not content:
            return None
        try:
            parsed = _parse_xml(content)
        except ParsingFailedError:
            return None
        states: list[str | None] = []

        def walk(node: Any) -> None:
            if len(states) >= _MAX_STORAGE:
                return
            if isinstance(node, dict):
                for key in (
                    "health_state",
                    "sd_card_state",
                    "status",
                    "state",
                ):
                    value = node.get(key)
                    if isinstance(value, str):
                        states.append(value)
                        return
                for child in node.values():
                    walk(child)
            elif isinstance(node, list):
                for child in node:
                    walk(child)

        walk(parsed)
        if not states:
            return None
        return sum(1 for state in states if _is_problem(state))

    async def get_health(self) -> CameraHealth:
        content = await self._get_bytes(_SYSTEM_STATUS)
        assert content is not None
        parsed = _parse_xml(content)
        uptime = _to_int(
            _find_value(parsed, "device_up_time", "up_time", "uptime", "device_run_time")
        )
        current_time = _find_value(
            parsed, "current_device_time", "device_time", "local_time", "current_time"
        )
        cpu = _to_float(
            _find_value(parsed, "cpu_utilization", "cpu_usage", "cpu_usage_percent", "cpu_percent")
        )
        memory = _to_float(
            _find_value(
                parsed,
                "memory_utilization",
                "memory_usage",
                "memory_usage_percent",
                "memory_percent",
            )
        )
        if all(value is None for value in (uptime, current_time, cpu, memory)):
            raise ParsingFailedError("Hikvision status response has no health fields.")

        values = {
            "uptime_seconds": uptime,
            "current_time": current_time,
            "cpu_usage_percent": cpu,
            "memory_usage_percent": memory,
        }
        unread = [name for name, value in values.items() if value is None]
        rows = await self._storage_rows()
        if not rows:
            unread.append("storage")
        problems = sum(
            1
            for row in rows
            if _is_problem(
                _find_value(row, "status", "state"),
                _find_value(row, "health_state", "health"),
            )
        )
        detection = await self._detection_problems()
        if detection is not None:
            problems = max(problems, detection)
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


class HikvisionNvrDriver(HikvisionIsapiDriver):
    """Read-only Hikvision NVR monitoring over the same ISAPI resources."""

    platform = "nvr"
    vendor_name = "hikvision"
    SUPPORTED = set(HikvisionIsapiDriver.SUPPORTED) | {"camera.list_channels"}
