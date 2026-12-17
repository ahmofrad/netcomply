"""Cisco Secure Firewall Management Center (FMC) HTTPS REST driver."""

from __future__ import annotations

from typing import Any

import httpx

from app.core.config import get_settings
from app.core.errors import ValidationFailedError
from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import DeviceFacts, HostKeyInfo
from app.devices.base.tls import get_tls_host_key
from app.integrations.cisco_fmc import FmcRestClient

_SERVER_VERSION_PATH = "/api/fmc_platform/v1/info/serverversion"


class FmcDriver:
    """Driver for Cisco Firepower Management Center appliances over HTTPS REST."""

    platform = "fmc"

    SUPPORTED = {
        "device.get_facts",
        "fmc.device.list",
    }

    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        base_url: str | None = None,
    ) -> None:
        self._transport = transport
        self._base_url_override = base_url
        self._target: ConnectionTarget | None = None
        self._client: FmcRestClient | None = None

    def supported_capabilities(self) -> set[str]:
        return set(self.SUPPORTED)

    async def open(self, target: ConnectionTarget, secret: Any) -> None:
        self._target = target
        settings = get_settings()
        base = (
            self._base_url_override
            or settings.ftd_fmc_url.strip()
            or f"https://{target.host}:{target.port}"
        )
        if not base.lower().startswith("https://"):
            raise ValidationFailedError("FMC management connections must use https://.")
        username = getattr(secret, "username", "") or ""
        password = secret.password or ""
        self._client = FmcRestClient(
            base_url=base,
            verify_tls=settings.ftd_fmc_ca_bundle or settings.ftd_fmc_verify_tls,
            timeout=float(settings.ftd_fmc_timeout_seconds),
            transport=self._transport,
        )
        await self._client.open(username, password)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None

    async def get_host_key(self) -> HostKeyInfo | None:
        if self._target is None:
            return None
        return await get_tls_host_key(self._target.host, self._target.port)

    async def get_facts(self) -> DeviceFacts:
        assert self._client is not None
        assert self._target is not None
        data = await self._client.request_data("GET", _SERVER_VERSION_PATH)
        items = data.get("items") if isinstance(data, dict) else None
        info = items[0] if isinstance(items, list) and items and isinstance(items[0], dict) else (
            data if isinstance(data, dict) else {}
        )
        version = info.get("serverVersion") or info.get("version") or info.get("vdbVersion")
        model = (
            info.get("platform")
            or info.get("model")
            or "Cisco Secure Firewall Management Center"
        )
        serial = info.get("serialNumber") or info.get("serial")
        hostname = info.get("hostName") or info.get("name") or self._target.hostname
        return DeviceFacts(
            hostname=str(hostname),
            vendor="cisco",
            platform="fmc",
            model=str(model) if model else None,
            serial_number=str(serial) if serial else None,
            os_version=str(version) if version else None,
        )

    async def list_managed_devices(self) -> list[dict[str, Any]]:
        assert self._client is not None
        base = self._client.config_path("/devices/devicerecords")
        rows: list[dict[str, Any]] = []
        offset = 0
        for _ in range(10):
            data = await self._client.request_data(
                "GET",
                base,
                params={"expanded": "true", "limit": 1000, "offset": offset},
            )
            items = data.get("items") if isinstance(data, dict) else None
            batch = [row for row in (items or []) if isinstance(row, dict)]
            rows.extend(batch)
            if len(batch) < 1000:
                break
            offset += 1000
        return [
            {
                "id": row.get("id"),
                "name": row.get("name"),
                "hostname": row.get("hostName") or row.get("name"),
                "management_ip": row.get("managementIp") or row.get("hostName"),
                "model": row.get("model") or row.get("modelType"),
                "serial_number": row.get("serialNumber") or row.get("serial"),
                "os_version": row.get("sw_version") or row.get("softwareVersion"),
                "health_status": row.get("healthStatus"),
                "ftd_mode": row.get("ftdMode"),
            }
            for row in rows
        ]
