"""HPE MSA storage driver over the HTTPS XML API (DEVICE_DRIVERS.md §25j).

Read-only inventory and monitoring for HPE MSA 2040/2050/2060 arrays. The
driver logs in over HTTPS with the MSA XML API and sends only a fixed
allow-list of ``show`` commands. It never sends any write command.
"""

from __future__ import annotations

import base64
import hashlib
import ssl
from contextlib import suppress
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
from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import (
    DeviceFacts,
    HostKeyInfo,
    StorageDisk,
    StorageHealth,
    StoragePool,
    StorageVolume,
)
from app.devices.base.tls import get_tls_host_key

# Fixed read-only allow-list. No write command can reach the array.
_ALLOWED_SHOW: frozenset[str] = frozenset(
    {"system", "controllers", "enclosures", "pools", "volumes", "disks"}
)

_MAX_RESPONSE_BYTES = 2_000_000
_MAX_POOLS = 256
_MAX_VOLUMES = 1000
_MAX_DISKS = 1000


def _norm_key(key: str) -> str:
    return key.strip().lower().replace("-", "_").replace(" ", "_")


def _element_to_dict(element: Any) -> dict[str, Any]:
    props: dict[str, Any] = {}
    objects: list[dict[str, Any]] = []
    for child in element:
        tag = child.tag.rsplit("}", 1)[-1].lower()
        if tag == "property":
            name = _norm_key(str(child.attrib.get("name") or ""))
            if name:
                props[name] = (child.text or "").strip()
        elif tag == "object":
            objects.append(_element_to_dict(child))
    if objects:
        props["objects"] = objects
    if not props and (element.text or "").strip():
        props["value"] = (element.text or "").strip()
    return props


def _parse_xml(content: bytes) -> dict[str, Any]:
    if not content:
        raise ParsingFailedError("MSA returned an empty XML response.")
    if len(content) > _MAX_RESPONSE_BYTES:
        raise ParsingFailedError("MSA response exceeded the size limit.")
    try:
        root = ET.fromstring(content)
    except Exception as exc:  # defusedxml raises ParseError or forbidden-entity errors
        raise ParsingFailedError("MSA returned a malformed XML response.") from exc
    parsed = _element_to_dict(root)
    if not parsed:
        raise ParsingFailedError("MSA returned an empty XML response.")
    return parsed


def _response_meta_and_rows(parsed: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    meta = {key: value for key, value in parsed.items() if key != "objects"}
    objects = parsed.get("objects")
    if not isinstance(objects, list) or not objects:
        return meta, []
    if len(objects) == 1:
        only = objects[0]
        meta = {
            **meta,
            **{key: value for key, value in only.items() if key != "objects"},
        }
        inner = only.get("objects")
        if isinstance(inner, list) and inner:
            return meta, [row for row in inner if isinstance(row, dict)]
        return meta, [only]
    return meta, [row for row in objects if isinstance(row, dict)]


def _response_ok(meta: dict[str, Any]) -> bool:
    response_type = str(meta.get("response_type", "")).strip().lower()
    if response_type and response_type not in {"success", "ok"}:
        return False
    for key in ("response_type_numeric", "return_code"):
        value = str(meta.get(key, "")).strip()
        if value and value != "0":
            return False
    return True


def _session_rejected(meta: dict[str, Any]) -> bool:
    text = " ".join(str(value) for value in meta.values() if isinstance(value, str)).lower()
    return "session" in text and any(
        word in text for word in ("invalid", "expired", "not valid", "timeout", "no session")
    )


def _field(row: dict[str, Any], *keys: str) -> str | None:
    normalized = {_norm_key(str(key)): value for key, value in row.items()}
    for key in keys:
        value = normalized.get(_norm_key(key))
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return str(value)
    return None


def _int_or_none(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(round(float(value.replace(",", ""))))
    except (TypeError, ValueError):
        return None


def _extract_session_key(
    meta: dict[str, Any], rows: list[dict[str, Any]], response: httpx.Response
) -> str | None:
    for key in ("sessionkey", "session_key", "sessionkeyvalue"):
        value = meta.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    for row in rows:
        for key in ("sessionkey", "session_key"):
            value = row.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    for header in ("sessionKey", "session-key", "sessionkey"):
        value = response.headers.get(header)
        if value and value.strip():
            return value.strip()
    return None


def _health_text(row: dict[str, Any]) -> str:
    parts = [
        _field(row, "health") or "",
        _field(row, "status", "state") or "",
        _field(row, "usage") or "",
    ]
    return " ".join(parts).lower()


class HpeMsaDriver:
    platform = "msa"

    SUPPORTED = {
        "device.get_facts",
        "storage.get_health",
        "storage.list_pools",
        "storage.list_volumes",
        "storage.list_disks",
    }

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._client: httpx.AsyncClient | None = None
        self._transport = transport
        self._target: ConnectionTarget | None = None
        self._username = ""
        self._password = ""
        self._session_key: str | None = None

    def supported_capabilities(self) -> set[str]:
        return set(self.SUPPORTED)

    # ------------------------------------------------------------- lifecycle

    async def open(self, target: ConnectionTarget, secret: Any) -> None:
        settings = get_settings()
        username = getattr(secret, "username", "") or ""
        password = secret.password or ""
        if not username:
            raise AuthenticationFailedError(
                "An MSA user name is required in the credential profile."
            )
        verify: bool | str
        if settings.msa_ca_bundle:
            verify = settings.msa_ca_bundle
        else:
            verify = settings.msa_verify_tls
        self._target = target
        self._username = username
        self._password = password
        self._session_key = None
        self._client = httpx.AsyncClient(
            base_url=f"https://{target.host}:{target.port}",
            verify=verify,
            timeout=float(settings.msa_timeout_seconds),
            transport=self._transport,
        )
        try:
            await self._login()
        except Exception:
            await self.close()
            raise

    async def close(self) -> None:
        client = self._client
        key = self._session_key
        self._client = None
        self._session_key = None
        self._password = ""
        if client is None:
            return
        with suppress(Exception):
            # Best-effort session close; never mask the original outcome.
            if key:
                await client.get(
                    "/api/login/exit", headers={"sessionKey": key, "dataType": "ipa"}
                )
        await client.aclose()

    async def get_host_key(self) -> HostKeyInfo | None:
        """TLS pinning via TOFU policy (SECURITY.md §10.1)."""
        if self._target is None:
            return None
        return await get_tls_host_key(self._target.host, self._target.port)

    # ------------------------------------------------------------- transport

    async def _send(
        self, method: str, path: str, *, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        assert self._client is not None
        try:
            return await self._client.request(method, path, headers=headers)
        except httpx.TimeoutException as exc:
            raise CommandTimeoutError(f"The MSA request timed out ({method} {path}).") from exc
        except httpx.HTTPError as exc:
            cause = exc.__cause__ or exc.__context__
            if isinstance(cause, ssl.SSLError) or "certificate verify failed" in str(exc).lower():
                raise DeviceUnreachableError(
                    "MSA TLS certificate verification failed. Supply a trusted CA bundle "
                    "(NETCOMPLY_MSA_CA_BUNDLE) or use TOFU mode (NETCOMPLY_MSA_VERIFY_TLS=false)."
                ) from exc
            raise DeviceUnreachableError(
                "The MSA management interface could not be reached."
            ) from exc

    def _raise_rejected(self, status_code: int, text: str, action: str) -> None:
        message = redact_text(text)[:300] or "no details"
        raise NetcomplyError(
            f"{action} was rejected by MSA (HTTP {status_code}): {message}",
            code=ErrorCode.COMMAND_REJECTED,
            http_status=502,
        )

    def _parse_response(
        self, response: httpx.Response, action: str
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        parsed = _parse_xml(response.content)
        return _response_meta_and_rows(parsed)

    async def _login(self) -> None:
        credentials = f"{self._username}_{self._password}".encode()
        basic = base64.b64encode(f"{self._username}:{self._password}".encode()).decode()
        sha256_digest = hashlib.sha256(credentials).hexdigest()
        # Legacy MSA 2040 firmware fallback only; the hash is a login path, not storage.
        md5_digest = hashlib.md5(credentials).hexdigest()  # noqa: S324
        attempts: list[tuple[str, dict[str, str]]] = [
            ("/api/login", {"Authorization": f"Basic {basic}"}),
            (f"/api/login/{sha256_digest}", {}),
            (f"/api/login/{md5_digest}", {}),
        ]
        accepted_without_key = False
        for path, extra_headers in attempts:
            headers = {"dataType": "ipa", "Accept": "application/xml", **extra_headers}
            response = await self._send("GET", path, headers=headers)
            if response.status_code in (401, 403):
                continue
            if response.status_code >= 400:
                self._raise_rejected(response.status_code, response.text, "MSA login")
            meta, rows = self._parse_response(response, "login")
            key = _extract_session_key(meta, rows, response)
            if _response_ok(meta):
                if key:
                    self._session_key = key
                    return
                accepted_without_key = True
        if accepted_without_key:
            raise ParsingFailedError("MSA login response did not include a session key.")
        raise AuthenticationFailedError(
            "Authentication failed for the HPE MSA XML API. Check the credential "
            "profile and the MSA user role."
        )

    def _show_headers(self) -> dict[str, str]:
        return {
            "sessionKey": self._session_key or "",
            "dataType": "ipa",
            "Accept": "application/xml",
        }

    async def _show(self, command: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if command not in _ALLOWED_SHOW:
            raise NetcomplyError(
                f"MSA show command '{command}' is not allowed. Storage access is read-only.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )
        last_meta: dict[str, Any] = {}
        for attempt in range(2):
            if self._session_key is None:
                await self._login()
            response = await self._send("GET", f"/api/show/{command}", headers=self._show_headers())
            if response.status_code in (401, 403):
                if attempt == 0:
                    self._session_key = None
                    continue
                raise AuthenticationFailedError(
                    "The MSA session was rejected. Check the credential profile and user role."
                )
            if response.status_code >= 400:
                self._raise_rejected(
                    response.status_code, response.text, f"The MSA show {command} request"
                )
            meta, rows = self._parse_response(response, f"show {command}")
            last_meta = meta
            if not _response_ok(meta):
                if attempt == 0 and _session_rejected(meta):
                    self._session_key = None
                    continue
                detail = redact_text(
                    str(meta.get("response") or meta.get("response_message") or "no details")
                )[:300]
                raise NetcomplyError(
                    f"MSA rejected the show {command} command: {detail}",
                    code=ErrorCode.COMMAND_REJECTED,
                    http_status=502,
                )
            return meta, rows
        raise NetcomplyError(
            f"MSA rejected the show {command} command: {redact_text(str(last_meta))[:200]}",
            code=ErrorCode.COMMAND_REJECTED,
            http_status=502,
        )

    # --------------------------------------------------------------- parsing

    @staticmethod
    def _system_row(meta: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
        if rows:
            return {**meta, **rows[0]}
        return meta

    async def _system(self) -> dict[str, Any]:
        meta, rows = await self._show("system")
        return self._system_row(meta, rows)

    async def _controllers(self) -> list[dict[str, Any]]:
        meta, rows = await self._show("controllers")
        if rows:
            return rows
        if any(_field(meta, key) for key in ("controller_id", "fw_version", "status")):
            return [meta]
        return []

    async def _enclosure_rows(self) -> list[dict[str, Any]]:
        meta, rows = await self._show("enclosures")
        if rows:
            return rows
        if any(_field(meta, key) for key in ("enclosure_id", "model", "status")):
            return [meta]
        return []

    async def _pool_rows(self) -> list[dict[str, Any]]:
        meta, rows = await self._show("pools")
        if rows:
            return rows
        return [meta] if _field(meta, "name", "pool_name") else []

    async def _volume_rows(self) -> list[dict[str, Any]]:
        meta, rows = await self._show("volumes")
        if rows:
            return rows
        return [meta] if _field(meta, "name", "volume_name") else []

    async def _disk_rows(self) -> list[dict[str, Any]]:
        meta, rows = await self._show("disks")
        if rows:
            return rows
        return [meta] if _field(meta, "id", "disk_id", "serial_number") else []

    @staticmethod
    def _controller_dict(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "controller_id": _field(
                row, "controller_id", "controllerid", "id", "controller", "name"
            ),
            "status": _field(row, "status", "health", "state"),
            "serial_number": _field(row, "serial_number", "serialnumber", "serial"),
            "firmware_version": _field(
                row, "fw_version", "fwversion", "firmware_version", "firmwareversion"
            ),
            "hardware_version": _field(row, "hw_version", "hwversion", "hardware_version"),
        }

    @staticmethod
    def _enclosure_dict(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "enclosure_id": _field(row, "enclosure_id", "enclosureid", "id", "name", "enclosure"),
            "model": _field(row, "model", "product_id", "productid", "product"),
            "serial_number": _field(row, "serial_number", "serialnumber", "serial"),
            "health": _field(row, "health", "system_health"),
            "status": _field(row, "status", "state"),
        }

    @staticmethod
    def _pool_dict(row: dict[str, Any]) -> StoragePool:
        return StoragePool(
            name=_field(row, "name", "pool_name", "poolname") or "unnamed",
            serial_number=_field(row, "serial_number", "serialnumber", "serial"),
            total_capacity=_field(
                row, "total_size", "total_capacity", "sizeof", "size", "total"
            ),
            available_capacity=_field(
                row, "available_size", "available_capacity", "available", "free"
            ),
            health=_field(row, "health", "system_health"),
            status=_field(row, "status", "state"),
            disk_count=_int_or_none(
                _field(row, "disks", "disk_count", "num_disks", "diskcount")
            ),
            volume_count=_int_or_none(
                _field(row, "volumes", "volume_count", "num_volumes", "volumecount")
            ),
        )

    @staticmethod
    def _volume_dict(row: dict[str, Any]) -> StorageVolume:
        return StorageVolume(
            name=_field(row, "name", "volume_name", "volumename") or "unnamed",
            pool=_field(row, "pool", "pool_name", "poolname"),
            size=_field(row, "size", "total_size", "capacity"),
            health=_field(row, "health", "system_health"),
            status=_field(row, "status", "state"),
        )

    @staticmethod
    def _disk_dict(row: dict[str, Any]) -> StorageDisk:
        return StorageDisk(
            id=_field(row, "id", "disk_id", "diskid", "location", "disk") or "unknown",
            enclosure=_field(row, "enclosure", "enclosure_id", "enclosureid", "enclosure_index"),
            slot=_field(row, "slot", "slot_id", "slotid", "disk_slot", "position"),
            model=_field(row, "model", "product_id", "productid", "product"),
            serial_number=_field(row, "serial_number", "serialnumber", "serial"),
            size=_field(row, "size", "capacity"),
            usage=_field(row, "usage", "usage_percent", "used"),
            health=_field(row, "health", "system_health"),
            status=_field(row, "status", "state"),
        )

    # --------------------------------------------------------------- reads

    async def get_facts(self) -> DeviceFacts:
        assert self._target is not None
        system = await self._system()
        name = _field(system, "name", "system_name", "systemname", "hostname")
        model = _field(
            system, "product_id", "productid", "model", "product", "product_name"
        )
        serial = _field(
            system,
            "midplane_serial_number",
            "midplaneserialnumber",
            "serial_number",
            "serialnumber",
        )
        if name is None and model is None and serial is None:
            raise ParsingFailedError("MSA system response has no identifying fields.")
        firmware: str | None = None
        for controller in await self._controllers():
            firmware = _field(
                controller, "fw_version", "fwversion", "firmware_version", "firmwareversion"
            )
            if firmware:
                break
        return DeviceFacts(
            hostname=self._target.hostname,
            vendor="hpe",
            platform="msa",
            model=model,
            serial_number=serial,
            os_version=firmware,
        )

    async def list_pools(self) -> list[StoragePool]:
        rows = await self._pool_rows()
        return [self._pool_dict(row) for row in rows[:_MAX_POOLS]]

    async def list_volumes(self) -> list[StorageVolume]:
        rows = await self._volume_rows()
        return [self._volume_dict(row) for row in rows[:_MAX_VOLUMES]]

    async def list_disks(self) -> list[StorageDisk]:
        rows = await self._disk_rows()
        return [self._disk_dict(row) for row in rows[:_MAX_DISKS]]

    async def get_health(self) -> StorageHealth:
        system = await self._system()
        health = _field(system, "health", "system_health", "status")
        health_reason = _field(system, "health_reason", "healthreason", "health_details")
        system_name = _field(system, "name", "system_name", "systemname", "hostname")
        model = _field(system, "product_id", "productid", "model", "product")
        serial = _field(
            system,
            "midplane_serial_number",
            "midplaneserialnumber",
            "serial_number",
            "serialnumber",
        )
        enclosure_count = _int_or_none(
            _field(system, "enclosures", "enclosure_count", "enclosurecount")
        )
        if health is None and system_name is None and model is None:
            raise ParsingFailedError("MSA system response has no health fields.")

        controllers = [self._controller_dict(row) for row in await self._controllers()]
        enclosures = [self._enclosure_dict(row) for row in await self._enclosure_rows()]
        pool_rows = (await self._pool_rows())[:_MAX_POOLS]
        volume_rows = (await self._volume_rows())[:_MAX_VOLUMES]
        disk_rows = (await self._disk_rows())[:_MAX_DISKS]

        pools = [
            {
                "name": _field(row, "name", "pool_name", "poolname") or "unnamed",
                "health": _field(row, "health"),
                "status": _field(row, "status", "state"),
                "total_capacity": _field(
                    row, "total_size", "total_capacity", "sizeof", "size", "total"
                ),
                "available_capacity": _field(
                    row, "available_size", "available_capacity", "available", "free"
                ),
            }
            for row in pool_rows
        ]

        def degraded_count(rows: list[dict[str, Any]]) -> int:
            count = 0
            for row in rows:
                text = _health_text(row)
                if any(
                    word in text
                    for word in ("degraded", "offline", "fault", "failed", "warning")
                ):
                    count += 1
            return count

        disks_failed = sum(
            1
            for row in disk_rows
            if any(word in _health_text(row) for word in ("failed", "fault", "missing", "leftover"))
        )
        disks_degraded = sum(
            1
            for row in disk_rows
            if any(word in _health_text(row) for word in ("degraded", "warning", "predictive"))
        )
        return StorageHealth(
            system_name=system_name,
            vendor=_field(system, "vendor_name", "vendor") or "hpe",
            platform="msa",
            model=model,
            serial_number=serial,
            health=health,
            health_reason=health_reason,
            enclosure_count=enclosure_count,
            controllers=controllers,
            enclosures=enclosures,
            pools=pools,
            pools_total=len(pool_rows),
            pools_degraded=degraded_count(pool_rows),
            volumes_total=len(volume_rows),
            volumes_degraded=degraded_count(volume_rows),
            disks_total=len(disk_rows),
            disks_failed=disks_failed,
            disks_degraded=disks_degraded,
        )
