"""Optional read-only ONVIF camera driver (DEVICE_DRIVERS.md §25l).

Only fixed ONVIF read actions are sent over SOAP POST: GetDeviceInformation,
GetSystemDateAndTime, GetProfiles, and GetCapabilities is not needed. No
video, audio, snapshot, PTZ, configuration, or recording write is requested.
"""

from __future__ import annotations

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
    CameraHealth,
    CameraStorageDevice,
    CameraStream,
    DeviceFacts,
    HostKeyInfo,
)
from app.devices.base.tls import get_tls_host_key

_MAX_RESPONSE_BYTES = 2_000_000
_MAX_STREAMS = 64
_DEVICE_SERVICE = "/onvif/device_service"
_MEDIA_SERVICE = "/onvif/media_service"

_SOAP_NS = "http://www.w3.org/2003/05/soap-envelope"
_DEVICE_NS = "http://www.onvif.org/ver10/device/wsdl"
_MEDIA_NS = "http://www.onvif.org/ver10/media/wsdl"
_SCHEMA_NS = "http://www.onvif.org/ver10/schema"


def _soap_envelope(action_ns: str, body: str) -> bytes:
    xml = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<s:Envelope xmlns:s="{_SOAP_NS}" '
        f'xmlns:tds="{_DEVICE_NS}" xmlns:trt="{_MEDIA_NS}" '
        f'xmlns:tt="{_SCHEMA_NS}">'
        f"<s:Body><{body} xmlns=\"{action_ns}\"/></s:Body></s:Envelope>"
    )
    return xml.encode("utf-8")


def _text(element: Any, path: str) -> str | None:
    found = element.find(path, namespaces={"tt": _SCHEMA_NS, "tds": _DEVICE_NS})
    if found is None or found.text is None:
        return None
    value = found.text.strip()
    return value or None


def _text_any(element: Any, names: list[str], ns: str = _SCHEMA_NS) -> str | None:
    for name in names:
        found = element.find(f".//{{{ns}}}{name}")
        if found is not None and found.text and found.text.strip():
            return found.text.strip()
    return None


class OnvifDriver:
    platform = "onvif"
    vendor_name = "generic"

    SUPPORTED = {
        "device.get_facts",
        "camera.get_health",
        "camera.list_streams",
        "camera.list_storage",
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

    async def open(self, target: ConnectionTarget, secret: Any) -> None:
        settings = get_settings()
        username = getattr(secret, "username", "") or ""
        password = secret.password or ""
        if not username:
            raise AuthenticationFailedError(
                "An ONVIF user name is required in the credential profile."
            )
        verify: bool | str
        if settings.onvif_ca_bundle:
            verify = settings.onvif_ca_bundle
        else:
            verify = settings.onvif_verify_tls
        self._target = target
        self._client = httpx.AsyncClient(
            base_url=f"https://{target.host}:{target.port}",
            verify=verify,
            timeout=float(settings.onvif_timeout_seconds),
            auth=httpx.DigestAuth(username, password),
            transport=self._transport,
        )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def get_host_key(self) -> HostKeyInfo | None:
        if self._target is None:
            return None
        return await get_tls_host_key(self._target.host, self._target.port)

    async def _soap(self, action_ns: str, body: str, path: str) -> Any:
        assert self._client is not None
        envelope = _soap_envelope(action_ns, body)
        headers = {"Content-Type": "application/soap+xml; charset=utf-8"}
        try:
            host = self._target.host if self._target is not None else ""
            response = await self._guard.post(
                self._client, path, host=host, content=envelope, headers=headers
            )
        except httpx.TimeoutException as exc:
            raise CommandTimeoutError("The ONVIF camera request timed out.") from exc
        except httpx.HTTPError as exc:
            cause = exc.__cause__ or exc.__context__
            if isinstance(cause, ssl.SSLError) or "certificate verify failed" in str(exc).lower():
                raise DeviceUnreachableError(
                    "ONVIF camera TLS certificate verification failed. Supply a trusted CA "
                    "bundle (NETCOMPLY_ONVIF_CA_BUNDLE) or use TOFU mode."
                ) from exc
            raise DeviceUnreachableError("The ONVIF camera could not be reached.") from exc
        if response.status_code == 401:
            if self._target is not None:
                mark_auth_failure(self._target.host)
            raise AuthenticationFailedError(
                "Authentication failed for the ONVIF camera. Check the credential profile."
            )
        if response.status_code >= 400:
            detail = redact_text(response.text)[:300] or "no details"
            raise NetcomplyError(
                f"The ONVIF camera request was rejected (HTTP {response.status_code}): {detail}",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )
        content = response.content
        if len(content) > _MAX_RESPONSE_BYTES:
            raise ParsingFailedError("ONVIF response exceeded the size limit.")
        if not content.strip():
            raise ParsingFailedError("ONVIF returned an empty response.")
        try:
            root = ET.fromstring(content)
        except Exception as exc:
            raise ParsingFailedError("ONVIF returned a malformed XML response.") from exc
        body_node = root.find(f".//{{{_SOAP_NS}}}Body")
        if body_node is None or len(list(body_node)) == 0:
            raise ParsingFailedError("ONVIF returned an empty SOAP body.")
        return list(body_node)[0]

    async def get_facts(self) -> DeviceFacts:
        assert self._target is not None
        node = await self._soap(_DEVICE_NS, "tds:GetDeviceInformation", _DEVICE_SERVICE)
        manufacturer = _text_any(node, ["Manufacturer"], _DEVICE_NS)
        model = _text_any(node, ["Model"], _DEVICE_NS)
        firmware = _text_any(node, ["FirmwareVersion"], _DEVICE_NS)
        serial = _text_any(node, ["SerialNumber"], _DEVICE_NS)
        hardware = _text_any(node, ["HardwareId"], _DEVICE_NS)
        if not any((manufacturer, model, firmware, serial)):
            raise ParsingFailedError("ONVIF GetDeviceInformation has no identifying fields.")
        values = {
            "model": model,
            "serial_number": serial,
            "os_version": firmware,
            "mac_address": None,
            "hardware_version": hardware,
        }
        self.last_unread = [name for name, value in values.items() if not value]
        return DeviceFacts(
            hostname=self._target.hostname,
            vendor=self.vendor_name,
            platform=self.platform,
            model=model,
            serial_number=serial,
            os_version=firmware,
            hardware_version=hardware,
        )

    async def get_health(self) -> CameraHealth:
        node = await self._soap(
            _DEVICE_NS, "tds:GetSystemDateAndTime", _DEVICE_SERVICE
        )
        utc = node.find(f".//{{{_SCHEMA_NS}}}UTCDateTime")
        current_time: str | None = None
        if utc is not None:
            date = utc.find(f"{{{_SCHEMA_NS}}}Date")
            time = utc.find(f"{{{_SCHEMA_NS}}}Time")
            if date is not None and time is not None:
                year = _text(date, "tt:Year")
                month = _text(date, "tt:Month")
                day = _text(date, "tt:Day")
                hour = _text(time, "tt:Hour")
                minute = _text(time, "tt:Minute")
                second = _text(time, "tt:Second")
                if (
                    year is not None
                    and month is not None
                    and day is not None
                    and hour is not None
                    and minute is not None
                    and second is not None
                ):
                    current_time = (
                        f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
                        f"T{int(hour):02d}:{int(minute):02d}:{int(second):02d}Z"
                    )
        if current_time is None:
            raise ParsingFailedError("ONVIF GetSystemDateAndTime has no UTC time.")
        self.last_unread = []
        return CameraHealth(
            vendor=self.vendor_name,
            platform=self.platform,
            current_time=current_time,
            storage_total=0,
            storage_problems=0,
            health="ok",
        )

    async def list_streams(self) -> list[CameraStream]:
        node = await self._soap(_MEDIA_NS, "trt:GetProfiles", _MEDIA_SERVICE)
        out: list[CameraStream] = []
        profiles = node.findall(f".//{{{_MEDIA_NS}}}Profiles")
        if not profiles:
            profiles = node.findall(f".//{{{_SCHEMA_NS}}}Profiles")
        for profile in profiles[:_MAX_STREAMS]:
            token = profile.attrib.get("token")
            name = _text_any(profile, ["Name"], _SCHEMA_NS)
            encoder = profile.find(f".//{{{_SCHEMA_NS}}}VideoEncoderConfiguration")
            codec = None
            resolution = None
            frame_rate = None
            bitrate = None
            if encoder is not None:
                codec = _text(encoder, "tt:Encoding")
                res_node = encoder.find("tt:Resolution", namespaces={"tt": _SCHEMA_NS})
                if res_node is not None:
                    width = _text(res_node, "tt:Width")
                    height = _text(res_node, "tt:Height")
                    if width and height:
                        resolution = f"{width}x{height}"
                rate_node = encoder.find("tt:RateControl", namespaces={"tt": _SCHEMA_NS})
                if rate_node is not None:
                    raw_rate = _text(rate_node, "tt:FrameRateLimit")
                    raw_bitrate = _text(rate_node, "tt:BitrateLimit")
                    try:
                        frame_rate = float(raw_rate) if raw_rate else None
                    except ValueError:
                        frame_rate = None
                    try:
                        bitrate = int(raw_bitrate) if raw_bitrate else None
                    except ValueError:
                        bitrate = None
            out.append(
                CameraStream(
                    channel_id=token or str(len(out) + 1),
                    name=name,
                    enabled=True,
                    resolution=resolution,
                    codec=codec,
                    frame_rate=frame_rate,
                    bitrate_kbps=bitrate,
                )
            )
        self.last_unread = [] if out else ["streams"]
        return out

    async def list_storage(self) -> list[CameraStorageDevice]:
        # ONVIF core does not expose generic recording storage capacity.
        self.last_unread = ["storage"]
        return []
