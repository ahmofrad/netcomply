"""Cisco Secure Firewall Threat Defense (FTD) driver over the FMC REST API.

DEVICE_DRIVERS.md §25c. Reads facts and physical interfaces from a Firewall
Management Center (FMC), and applies interface writes through FMC followed by
a deployment request and task poll.

The device row holds the FTD's hostname and management IP. The FMC base URL
is a deployment setting (`NETCOMPLY_FTD_FMC_URL`); the credential profile
holds an FMC API user. The driver finds the managed device record in FMC by
hostname or management IP.

Docs used for response shapes: Cisco FMC REST API Quick Start Guide
(devicerecords, physicalinterfaces, deploymentrequests, job/taskstatuses) and
the token authentication guide. Not yet validated against a live FMC/FTD.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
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
    ValidationFailedError,
)
from app.core.security import redact_text
from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import DeviceFacts, HostKeyInfo, InterfaceState

_AUTH_PATH = "/api/fmc_platform/v1/auth/generatetoken"
_REFRESH_PATH = "/api/fmc_platform/v1/auth/refreshtoken"

_DEPLOY_OK = frozenset({"COMPLETED", "SUCCESS", "SUCCEEDED", "DEPLOYED"})
_DEPLOY_FAIL = frozenset({"FAILED", "FAILURE", "ABORTED", "CANCELLED", "COMPLETED_WITH_ERRORS"})
_MODE_MAP = {
    "ROUTED": "routed",
    "NONE": "routed",
    "ACCESS": "access",
    "SWITCHPORT": "access",
    "TRUNK": "trunk",
}


class FtdFmcDriver:
    platform = "ftd"

    SUPPORTED = {
        "device.get_facts",
        "interface.list",
        "interface.get",
        "interface.shutdown",
        "interface.no_shutdown",
        "interface.set_description",
    }

    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        base_url: str | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._client: httpx.AsyncClient | None = None
        self._transport = transport
        self._base_url_override = base_url
        self._sleep = sleep or asyncio.sleep
        self._target: ConnectionTarget | None = None
        self._username: str = ""
        self._password: str = ""
        self._access_token: str = ""
        self._refresh_token: str = ""
        self._domain = ""
        self._device_id = ""
        self._device_record: dict[str, Any] = {}

    def supported_capabilities(self) -> set[str]:
        return set(self.SUPPORTED)

    # ------------------------------------------------------------- lifecycle

    async def open(self, target: ConnectionTarget, secret: Any) -> None:
        settings = get_settings()
        base = (self._base_url_override or settings.ftd_fmc_url).strip()
        if not base:
            raise ValidationFailedError(
                "FMC URL is not configured. Set NETCOMPLY_FTD_FMC_URL before connecting "
                "to FTD devices."
            )
        if not base.lower().startswith("https://"):
            raise ValidationFailedError("NETCOMPLY_FTD_FMC_URL must use https://.")
        self._target = target
        self._username = getattr(secret, "username", "") or ""
        self._password = secret.password or ""
        if not self._username:
            raise AuthenticationFailedError(
                "An FMC API user name is required in the credential profile."
            )
        self._client = httpx.AsyncClient(
            base_url=base.rstrip("/"),
            verify=settings.ftd_fmc_verify_tls,
            timeout=float(settings.ftd_fmc_timeout_seconds),
            transport=self._transport,
        )
        try:
            await self._authenticate()
            await self._resolve_device()
        except Exception:
            await self.close()
            raise

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def get_host_key(self) -> HostKeyInfo | None:
        """FMC TLS is verified by the HTTP client, not pinned per device."""
        return None

    # --------------------------------------------------------------- auth

    async def _authenticate(self) -> None:
        assert self._client is not None
        response = await self._send("POST", _AUTH_PATH, auth=(self._username, self._password))
        if response.status_code in (401, 403):
            raise AuthenticationFailedError(
                "Authentication failed for the FMC API. Check the credential profile and "
                "FMC user permissions."
            )
        if response.status_code >= 400:
            self._raise_for_status(response, "FMC token request")
        self._take_tokens(response)

    def _take_tokens(self, response: httpx.Response) -> None:
        assert self._client is not None
        access = response.headers.get("X-auth-access-token")
        refresh = response.headers.get("X-auth-refresh-token")
        domain = response.headers.get("DOMAIN_UUID")
        if not access or not refresh or not domain:
            raise ParsingFailedError(
                "FMC token response did not include the expected token headers."
            )
        self._access_token = access
        self._refresh_token = refresh
        self._domain = domain
        self._client.headers["X-auth-access-token"] = access

    async def _refresh_or_login(self) -> None:
        assert self._client is not None
        response = await self._send(
            "POST",
            _REFRESH_PATH,
            headers={
                "X-auth-access-token": self._access_token,
                "X-auth-refresh-token": self._refresh_token,
            },
        )
        if response.status_code == 204 or (
            200 <= response.status_code < 300 and response.headers.get("X-auth-access-token")
        ):
            try:
                self._take_tokens(response)
                return
            except ParsingFailedError:
                pass
        # Refresh tokens expire after a few uses; fall back to a full login.
        await self._authenticate()

    # ----------------------------------------------------------- transport

    async def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        assert self._client is not None
        try:
            return await self._client.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise CommandTimeoutError(f"The FMC request timed out ({method} {path}).") from exc
        except httpx.HTTPError as exc:
            raise DeviceUnreachableError("The FMC server could not be reached.") from exc

    async def _api(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        response = await self._send(method, path, **kwargs)
        if response.status_code == 401:
            await self._refresh_or_login()
            response = await self._send(method, path, **kwargs)
        return response

    @staticmethod
    def _error_text(response: httpx.Response) -> str:
        try:
            payload = response.json()
        except ValueError:
            return "no details"
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                messages = error.get("messages")
                if isinstance(messages, list) and messages:
                    first = messages[0]
                    if isinstance(first, dict) and first.get("description"):
                        return str(first["description"])
                if error.get("message"):
                    return str(error["message"])
        return "no details"

    def _raise_for_status(self, response: httpx.Response, action: str) -> None:
        message = redact_text(self._error_text(response))[:300]
        raise NetcomplyError(
            f"{action} was rejected by FMC (HTTP {response.status_code}): {message}",
            code=ErrorCode.COMMAND_REJECTED,
            http_status=502,
        )

    async def _request_data(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        response = await self._api(method, path, json=json, params=params)
        if response.status_code >= 400:
            self._raise_for_status(response, "The FMC API request")
        if response.status_code == 204 or not response.content:
            return {}
        try:
            return response.json()
        except ValueError as exc:
            raise ParsingFailedError("FMC returned a non-JSON response.") from exc

    def _config_path(self, suffix: str) -> str:
        return f"/api/fmc_config/v1/domain/{self._domain}{suffix}"

    # ------------------------------------------------------------- devices

    @staticmethod
    def _record_matches(record: dict[str, Any], target: ConnectionTarget) -> bool:
        hostname = target.hostname.casefold()
        for key in ("hostName", "name"):
            value = record.get(key)
            if isinstance(value, str) and value.strip().casefold() == hostname:
                return True
        mgmt = record.get("managementIp")
        if isinstance(mgmt, str) and mgmt.split("/")[0].strip() == target.host.strip():
            return True
        return False

    async def _resolve_device(self) -> None:
        assert self._target is not None
        base = self._config_path("/devices/devicerecords")
        for key in ("hostName", "name"):
            try:
                data = await self._request_data(
                    "GET",
                    base,
                    params={
                        "expanded": "true",
                        "limit": 1000,
                        "filter": f"{key}:{self._target.hostname}",
                    },
                )
            except NetcomplyError:
                # FMC versions differ in supported filter keys. A rejected filter
                # must not hide the device from the full scan below.
                continue
            items = data.get("items") if isinstance(data, dict) else None
            matches = [
                row
                for row in (items or [])
                if isinstance(row, dict) and self._record_matches(row, self._target)
            ]
            if len(matches) > 1:
                raise ParsingFailedError(
                    "More than one FMC device record matches this device; refusing to guess."
                )
            if matches:
                self._use_device_record(matches[0])
                return
        # Fallback: scan all device records for a host name or management IP match.
        offset = 0
        while offset < 5000:
            data = await self._request_data(
                "GET",
                base,
                params={"expanded": "true", "limit": 1000, "offset": offset},
            )
            items = data.get("items") if isinstance(data, dict) else None
            rows = [row for row in (items or []) if isinstance(row, dict)]
            matches = [row for row in rows if self._record_matches(row, self._target)]
            if len(matches) > 1:
                raise ParsingFailedError(
                    "More than one FMC device record matches this device; refusing to guess."
                )
            if matches:
                self._use_device_record(matches[0])
                return
            if len(rows) < 1000:
                break
            offset += 1000
        raise ValidationFailedError(
            "This FTD device was not found in FMC. Check the hostname or management IP "
            "and the FMC inventory."
        )

    def _use_device_record(self, record: dict[str, Any]) -> None:
        device_id = record.get("id")
        if not isinstance(device_id, str) or not device_id:
            raise ParsingFailedError("FMC device record has no id.")
        self._device_id = device_id
        self._device_record = record

    # --------------------------------------------------------------- reads

    async def get_facts(self) -> DeviceFacts:
        record = self._device_record
        assert self._target is not None
        hostname = record.get("hostName") or record.get("name") or self._target.hostname
        model = record.get("model") or record.get("modelType")
        serial = record.get("serialNumber") or record.get("serial")
        version = record.get("softwareVersion") or record.get("swVersion") or record.get("version")
        return DeviceFacts(
            hostname=str(hostname),
            vendor="cisco",
            platform="ftd",
            model=str(model) if model else None,
            serial_number=str(serial) if serial else None,
            os_version=str(version) if version else None,
        )

    async def _raw_interfaces(self) -> list[dict[str, Any]]:
        path = self._config_path(f"/devices/devicerecords/{self._device_id}/physicalinterfaces")
        rows: list[dict[str, Any]] = []
        offset = 0
        for _ in range(20):
            data = await self._request_data(
                "GET",
                path,
                params={"expanded": "true", "limit": 1000, "offset": offset},
            )
            items = data.get("items") if isinstance(data, dict) else None
            batch = [row for row in (items or []) if isinstance(row, dict)]
            rows.extend(batch)
            if len(batch) < 1000:
                break
            offset += 1000
        return rows

    @staticmethod
    def _interface_name(row: dict[str, Any]) -> str:
        return str(row.get("name") or row.get("ifname") or "").strip()

    @staticmethod
    def _map_interface(row: dict[str, Any]) -> InterfaceState | None:
        name = FtdFmcDriver._interface_name(row)
        if not name:
            return None
        enabled = row.get("enabled", True)
        if isinstance(enabled, str):
            enabled = enabled.strip().lower() == "true"
        raw_mode = str(row.get("mode") or "").upper()
        description = row.get("description")
        desc_text = description.strip() if isinstance(description, str) else ""
        return InterfaceState(
            name=name,
            short_name=name,
            description=desc_text or None,
            admin_status="up" if enabled else "down",
            # FMC config records do not carry live link state.
            oper_status="unknown",
            mode=_MODE_MAP.get(raw_mode),
            # FMC management-only interfaces are protected like uplinks.
            is_uplink=bool(row.get("managementOnly")),
        )

    async def list_interfaces(self, filters: dict[str, Any] | None = None) -> list[InterfaceState]:
        rows = await self._raw_interfaces()
        out: list[InterfaceState] = []
        for row in rows:
            mapped = self._map_interface(row)
            if mapped is not None:
                out.append(mapped)
        return self._filter(out, filters or {})

    async def get_interface(self, name: str) -> InterfaceState | None:
        row = await self._find_raw_interface(name)
        if row is None:
            return None
        return self._map_interface(row)

    async def _find_raw_interface(self, name: str) -> dict[str, Any] | None:
        wanted = name.strip().casefold()
        rows = await self._raw_interfaces()
        exact = [row for row in rows if str(row.get("name") or "").strip().casefold() == wanted]
        if len(exact) > 1:
            raise ParsingFailedError(
                f"FMC returned more than one physical interface named '{name}'."
            )
        if exact:
            return exact[0]
        by_logical = [
            row for row in rows if str(row.get("ifname") or "").strip().casefold() == wanted
        ]
        if len(by_logical) > 1:
            raise ParsingFailedError(
                f"More than one FMC interface has the logical name '{name}'; use the physical name."
            )
        return by_logical[0] if by_logical else None

    # -------------------------------------------------------------- writes

    async def shutdown_interface(self, name: str) -> None:
        await self._set_interface_fields(name, {"enabled": False})

    async def no_shutdown_interface(self, name: str) -> None:
        await self._set_interface_fields(name, {"enabled": True})

    async def set_interface_description(self, name: str, description: str) -> None:
        await self._set_interface_fields(name, {"description": description})

    async def _set_interface_fields(self, name: str, fields: dict[str, Any]) -> None:
        raw = await self._find_raw_interface(name)
        if raw is None:
            raise NetcomplyError(
                f"Interface '{name}' was not found on the device in FMC.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )
        interface_id = raw.get("id")
        if not isinstance(interface_id, str) or not interface_id:
            raise ParsingFailedError("FMC interface record has no id.")
        body = {key: value for key, value in raw.items() if key not in {"links", "metadata"}}
        body.update(fields)
        response = await self._api(
            "PUT",
            self._config_path(
                f"/devices/devicerecords/{self._device_id}/physicalinterfaces/{interface_id}"
            ),
            json=body,
        )
        if response.status_code >= 400:
            self._raise_for_status(response, "The FMC interface update")
        await self._deploy()

    async def _deploy(self) -> None:
        settings = get_settings()
        data = await self._request_data(
            "GET",
            self._config_path("/deployment/deployabledevices"),
            params={"expanded": "true", "limit": 1000},
        )
        items = data.get("items") if isinstance(data, dict) else None
        entry = None
        for row in items or []:
            if not isinstance(row, dict):
                continue
            raw_device = row.get("device")
            device = raw_device if isinstance(raw_device, dict) else {}
            if device.get("id") == self._device_id or row.get("id") == self._device_id:
                entry = row
                break
        if entry is None:
            raise NetcomplyError(
                "FMC reports no pending deployment for this device; the change was not applied.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )
        version = str(entry.get("version") or "")
        if not version:
            raise ParsingFailedError("FMC deployable device record has no version.")
        payload = {
            "type": "DeploymentRequest",
            "version": version,
            "deviceList": [self._device_id],
            "forceDeploy": False,
            "ignoreWarning": False,
            "deploymentNote": "Netcomply interface change",
        }
        response = await self._api(
            "POST",
            self._config_path("/deployment/deploymentrequests"),
            json=payload,
        )
        if response.status_code >= 400:
            self._raise_for_status(response, "The FMC deployment request")
        try:
            body = response.json()
        except ValueError as exc:
            raise ParsingFailedError("FMC returned a non-JSON deployment response.") from exc
        metadata = body.get("metadata") if isinstance(body, dict) else None
        task = metadata.get("task") if isinstance(metadata, dict) else None
        task_id = task.get("id") if isinstance(task, dict) else None
        if not task_id:
            raise ParsingFailedError("FMC deployment response did not include a task id.")
        timeout = float(settings.ftd_fmc_deploy_timeout_seconds)
        poll = max(1.0, float(settings.ftd_fmc_deploy_poll_seconds))
        deadline = time.monotonic() + timeout
        while True:
            status_data = await self._request_data(
                "GET",
                self._config_path(f"/job/taskstatuses/{task_id}"),
            )
            state = str(status_data.get("status") or status_data.get("taskStatus") or "").upper()
            if state in _DEPLOY_OK:
                return
            if state in _DEPLOY_FAIL:
                message = redact_text(str(status_data.get("message") or state))[:300]
                raise NetcomplyError(
                    f"FMC deployment failed: {message}",
                    code=ErrorCode.COMMAND_REJECTED,
                    http_status=502,
                )
            if time.monotonic() >= deadline:
                raise CommandTimeoutError(
                    f"FMC deployment task {task_id} did not finish within {int(timeout)} seconds."
                )
            await self._sleep(poll)

    @staticmethod
    def _filter(interfaces: list[InterfaceState], filters: dict[str, Any]) -> list[InterfaceState]:
        out = interfaces
        if filters.get("oper_status"):
            out = [i for i in out if i.oper_status == filters["oper_status"]]
        if filters.get("admin_status"):
            out = [i for i in out if i.admin_status == filters["admin_status"]]
        if filters.get("mode"):
            out = [i for i in out if i.mode == filters["mode"]]
        if filters.get("vlan"):
            out = [i for i in out if i.access_vlan == filters["vlan"]]
        if filters.get("name_pattern"):
            pattern = str(filters["name_pattern"]).lower()
            out = [i for i in out if pattern in i.name.lower()]
        return out
