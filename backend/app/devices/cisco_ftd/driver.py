"""Cisco Secure Firewall Threat Defense (FTD) driver over the FMC REST API.

DEVICE_DRIVERS.md §25c. Reads facts and physical interfaces from a Firewall
Management Center (FMC), and applies interface writes through FMC followed by
a deployment request and task poll.

The device row holds the FTD's hostname and management IP. When connected over
FMC REST (`transport="https"`), the FMC base URL comes from `base_url` or
`NETCOMPLY_FTD_FMC_URL` and the credential profile holds an FMC API user.
Direct on-box management on FTDs uses SSH (`FtdSshDriver`, port 22).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.errors import (
    ErrorCode,
    NetcomplyError,
    ParsingFailedError,
    ValidationFailedError,
)
from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import DeviceFacts, HostKeyInfo, InterfaceState
from app.integrations.cisco_fmc import FmcRestClient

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
        self._client: FmcRestClient | None = None
        self._transport = transport
        self._base_url_override = base_url
        self._sleep = sleep or asyncio.sleep
        self._target: ConnectionTarget | None = None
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
        username = getattr(secret, "username", "") or ""
        password = secret.password or ""
        self._client = FmcRestClient(
            base_url=base,
            verify_tls=settings.ftd_fmc_ca_bundle or settings.ftd_fmc_verify_tls,
            timeout=float(settings.ftd_fmc_timeout_seconds),
            transport=self._transport,
            sleep=self._sleep,
        )
        await self._client.open(username, password)
        try:
            await self._resolve_device()
        except Exception:
            await self.close()
            raise

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None

    async def get_host_key(self) -> HostKeyInfo | None:
        """FMC TLS is verified by the HTTP client, not pinned per device."""
        return None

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
        assert self._client is not None
        base = self._client.config_path("/devices/devicerecords")
        for key in ("hostName", "name"):
            try:
                data = await self._client.request_data(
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
            data = await self._client.request_data(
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
        assert self._client is not None
        path = self._client.config_path(
            f"/devices/devicerecords/{self._device_id}/physicalinterfaces"
        )
        rows: list[dict[str, Any]] = []
        offset = 0
        for _ in range(20):
            data = await self._client.request_data(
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
        assert self._client is not None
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
        response = await self._client.api(
            "PUT",
            self._client.config_path(
                f"/devices/devicerecords/{self._device_id}/physicalinterfaces/{interface_id}"
            ),
            json=body,
        )
        if response.status_code >= 400:
            self._client.raise_for_status(response, "The FMC interface update")
        await self._deploy()

    async def _deploy(self) -> None:
        assert self._client is not None
        settings = get_settings()
        data = await self._client.request_data(
            "GET",
            self._client.config_path("/deployment/deployabledevices"),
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
        response = await self._client.api(
            "POST",
            self._client.config_path("/deployment/deploymentrequests"),
            json=payload,
        )
        if response.status_code >= 400:
            self._client.raise_for_status(response, "The FMC deployment request")
        try:
            body = response.json()
        except ValueError as exc:
            raise ParsingFailedError("FMC returned a non-JSON deployment response.") from exc
        metadata = body.get("metadata") if isinstance(body, dict) else None
        task = metadata.get("task") if isinstance(metadata, dict) else None
        task_id = task.get("id") if isinstance(task, dict) else None
        if not task_id:
            raise ParsingFailedError("FMC deployment response did not include a task id.")
        await self._client.poll_task(
            str(task_id),
            timeout_seconds=float(settings.ftd_fmc_deploy_timeout_seconds),
            poll_seconds=float(settings.ftd_fmc_deploy_poll_seconds),
            ok_states=_DEPLOY_OK,
            fail_states=_DEPLOY_FAIL,
        )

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
