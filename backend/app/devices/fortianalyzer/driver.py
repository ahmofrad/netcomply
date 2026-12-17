"""FortiAnalyzer JSON-RPC driver (DEVICE_DRIVERS.md §25d)."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.security import redact_text
from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import DeviceFacts, HostKeyInfo, LogEntry
from app.devices.base.tls import get_tls_host_key
from app.integrations.fortinet_manager import FortinetJsonRpcClient


class FortiAnalyzerDriver:
    platform = "fortianalyzer"

    SUPPORTED = {
        "device.get_facts",
        "system.get_logs",
        "fortianalyzer.device.list",
        "fortianalyzer.logs.search",
    }

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._target: ConnectionTarget | None = None
        self._client: FortinetJsonRpcClient | None = None

    def supported_capabilities(self) -> set[str]:
        return set(self.SUPPORTED)

    async def open(self, target: ConnectionTarget, secret: Any) -> None:
        self._target = target
        settings = get_settings()
        base_url = (
            settings.fortianalyzer_url.strip()
            if settings.fortianalyzer_url.strip()
            else f"https://{target.host}:{target.port}"
        )
        verify: bool | str = settings.fortianalyzer_ca_bundle or settings.fortianalyzer_verify_tls
        self._client = FortinetJsonRpcClient(
            base_url=base_url,
            verify_tls=verify,
            timeout=float(settings.fortianalyzer_timeout_seconds),
            transport=self._transport,
            product_name="FortiAnalyzer",
        )
        await self._client.open(getattr(secret, "username", ""), secret.password)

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
        data = await self._client.rpc("get", "/sys/status")
        status = data if isinstance(data, dict) else {}
        return DeviceFacts(
            hostname=str(
                status.get("Hostname") or (self._target.hostname if self._target else "") or ""
            ),
            vendor="fortinet",
            platform="fortianalyzer",
            model=status.get("Platform Full Name") or status.get("Platform Type"),
            serial_number=status.get("Serial Number"),
            os_version=status.get("Version"),
        )

    async def list_logging_devices(self, adom: str = "root") -> list[dict[str, Any]]:
        assert self._client is not None
        rows = await self._client.rpc("get", f"/dvmdb/adom/{adom}/device")
        if not isinstance(rows, list):
            return []
        return [
            {
                "name": str(r.get("name") or ""),
                "hostname": str(r.get("hostname") or r.get("name") or ""),
                "ip": str(r.get("ip") or ""),
                "serial_number": r.get("sn"),
                "os_version": r.get("os_ver"),
                "conn_status": r.get("conn_status"),
                "log_status": r.get("log_status"),
                "adom": adom,
            }
            for r in rows
            if isinstance(r, dict)
        ]

    async def search_logs(
        self,
        *,
        adom: str = "root",
        logtype: str = "traffic",
        filter_expr: str | None = None,
        time_range: dict[str, str] | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Start and fetch a FortiAnalyzer logview search task."""
        assert self._client is not None
        search_params: dict[str, Any] = {
            "apiver": 3,
            "logtype": logtype,
            "limit": limit,
        }
        if filter_expr:
            search_params["filter"] = filter_expr
        if time_range:
            search_params["time-range"] = time_range

        created = await self._client.rpc(
            "add",
            f"/logview/adom/{adom}/logsearch",
            extra=search_params,
        )
        tid = created.get("tid") if isinstance(created, dict) else None
        if tid is None:
            return []

        raw_rows: list[Any] = []
        for _ in range(10):
            page = await self._client.rpc(
                "get",
                f"/logview/adom/{adom}/logsearch/{tid}",
                extra={"apiver": 3, "limit": limit, "offset": 0},
            )
            if isinstance(page, dict):
                rows = page.get("data") or []
                pct = page.get("percentage", 100)
                if rows or pct == 100:
                    raw_rows = rows if isinstance(rows, list) else []
                    break
            elif isinstance(page, list):
                raw_rows = page
                break
            await asyncio.sleep(0.2)

        normalized: list[dict[str, Any]] = []
        for r in raw_rows[:limit]:
            if not isinstance(r, dict):
                continue
            normalized.append(
                {
                    "timestamp": f"{r.get('date', '')} {r.get('time', '')}".strip()
                    or str(r.get("itime") or ""),
                    "logtype": logtype,
                    "devname": r.get("devname") or r.get("devid") or "",
                    "srcip": r.get("srcip") or "",
                    "srcport": r.get("srcport"),
                    "dstip": r.get("dstip") or "",
                    "dstport": r.get("dstport"),
                    "service": r.get("service") or "",
                    "action": r.get("action") or r.get("utmaction") or "",
                    "policyid": r.get("policyid"),
                    "level": r.get("level") or "",
                    "message": redact_text(str(r.get("msg") or r.get("logdesc") or ""))[:400],
                }
            )
        return normalized

    async def get_logs(self, count: int = 50, severity: str | None = None) -> list[LogEntry]:
        rows = await self.search_logs(logtype="event", limit=count)
        entries: list[LogEntry] = []
        for r in rows:
            sev = str(r.get("level") or "")
            if severity and severity.lower() not in sev.lower():
                continue
            entries.append(
                LogEntry(
                    timestamp=str(r.get("timestamp") or ""),
                    facility=str(r.get("devname") or "fortianalyzer"),
                    severity=sev or None,
                    mnemonic=str(r.get("action") or None) if r.get("action") else None,
                    message=str(r.get("message") or ""),
                )
            )
        return entries[:count]
