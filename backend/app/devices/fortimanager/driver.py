"""FortiManager JSON-RPC driver (DEVICE_DRIVERS.md §25d)."""

from __future__ import annotations

from typing import Any

import httpx

from app.core.config import get_settings
from app.core.security import redact_text
from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import DeviceFacts, HostKeyInfo
from app.devices.base.tls import get_tls_host_key
from app.integrations.fortinet_manager import FortinetJsonRpcClient


class FortiManagerDriver:
    platform = "fortimanager"

    SUPPORTED = {
        "device.get_facts",
        "fortimanager.adom.list",
        "fortimanager.device.list",
        "fortimanager.package.list",
        "fortimanager.install.preview",
        "firewall.policy.list",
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
            settings.fortimanager_url.strip()
            if settings.fortimanager_url.strip()
            else f"https://{target.host}:{target.port}"
        )
        verify: bool | str = settings.fortimanager_ca_bundle or settings.fortimanager_verify_tls
        self._client = FortinetJsonRpcClient(
            base_url=base_url,
            verify_tls=verify,
            timeout=float(settings.fortimanager_timeout_seconds),
            transport=self._transport,
            product_name="FortiManager",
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
            platform="fortimanager",
            model=status.get("Platform Full Name") or status.get("Platform Type"),
            serial_number=status.get("Serial Number"),
            os_version=status.get("Version"),
        )

    async def list_adoms(self) -> list[dict[str, Any]]:
        assert self._client is not None
        rows = await self._client.rpc("get", "/dvmdb/adom")
        if not isinstance(rows, list):
            return []
        return [
            {
                "name": str(r.get("name") or ""),
                "os_ver": r.get("os_ver"),
                "mr": r.get("mr"),
                "state": r.get("state"),
                "desc": r.get("desc") or "",
            }
            for r in rows
            if isinstance(r, dict)
        ]

    async def list_managed_devices(self, adom: str = "root") -> list[dict[str, Any]]:
        assert self._client is not None
        rows = await self._client.rpc("get", f"/dvmdb/adom/{adom}/device")
        if not isinstance(rows, list):
            return []
        devices: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            vdoms = [
                str(v.get("name"))
                for v in (row.get("vdom") or [])
                if isinstance(v, dict) and v.get("name")
            ]
            devices.append(
                {
                    "name": str(row.get("name") or ""),
                    "hostname": str(row.get("hostname") or row.get("name") or ""),
                    "ip": str(row.get("ip") or ""),
                    "serial_number": row.get("sn"),
                    "platform": row.get("platform_str"),
                    "os_version": row.get("os_ver"),
                    "conn_status": row.get("conn_status"),
                    "conf_status": row.get("conf_status"),
                    "vdoms": vdoms,
                    "adom": adom,
                }
            )
        return devices

    async def list_packages(self, adom: str = "root") -> list[dict[str, Any]]:
        assert self._client is not None
        rows = await self._client.rpc("get", f"/pm/pkg/adom/{adom}")
        if not isinstance(rows, list):
            return []
        packages: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            scopes = [
                f"{s.get('name')}:{s.get('vdom')}" if s.get("vdom") else str(s.get("name") or "")
                for s in (row.get("scope member") or [])
                if isinstance(s, dict)
            ]
            packages.append(
                {
                    "name": str(row.get("name") or ""),
                    "type": row.get("type") or "pkg",
                    "scope_targets": scopes,
                    "adom": adom,
                }
            )
        return packages

    async def get_firewall_policies(
        self,
        *,
        adom: str = "root",
        package: str | None = None,
        vdom: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return normalized firewall policy rows from a FortiManager policy package."""
        assert self._client is not None
        pkg = package
        if not pkg:
            packages = await self.list_packages(adom=adom)
            if not packages:
                return []
            pkg = packages[0]["name"]
        rows = await self._client.rpc("get", f"/pm/config/adom/{adom}/pkg/{pkg}/firewall/policy")
        if not isinstance(rows, list):
            return []

        def _names(val: Any) -> list[str]:
            if isinstance(val, list):
                return [
                    str(e.get("name") if isinstance(e, dict) else e)
                    for e in val
                    if (e.get("name") if isinstance(e, dict) else e)
                ]
            if isinstance(val, str) and val:
                return [val]
            return []

        policies: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            policies.append(
                {
                    "policy_id": row.get("policyid"),
                    "name": row.get("name") or "",
                    "status": row.get("status") or "",
                    "action": row.get("action") or "",
                    "src_interfaces": _names(row.get("srcintf")),
                    "dst_interfaces": _names(row.get("dstintf")),
                    "src_addresses": _names(row.get("srcaddr")),
                    "dst_addresses": _names(row.get("dstaddr")),
                    "services": _names(row.get("service")),
                    "schedule": _names(row.get("schedule"))[0]
                    if isinstance(row.get("schedule"), list) and row.get("schedule")
                    else (row.get("schedule") or ""),
                    "nat": row.get("nat") or "",
                    "log_traffic": row.get("logtraffic") or "",
                    "utm_status": row.get("utm-status") or "",
                    "av_profile": _names(row.get("av-profile"))[0]
                    if isinstance(row.get("av-profile"), list) and row.get("av-profile")
                    else (row.get("av-profile") or ""),
                    "ips_sensor": _names(row.get("ips-sensor"))[0]
                    if isinstance(row.get("ips-sensor"), list) and row.get("ips-sensor")
                    else (row.get("ips-sensor") or ""),
                    "adom": adom,
                    "package": pkg,
                }
            )
        return policies

    async def install_preview(
        self,
        *,
        adom: str = "root",
        device: str,
        vdom: str = "root",
        flags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Run FortiManager install preview (dry-run CLI diff) without applying changes."""
        assert self._client is not None
        data = await self._client.rpc(
            "exec",
            "/securityconsole/install/preview",
            data={
                "adom": adom,
                "device": device,
                "vdom": vdom,
                "flags": flags or ["none"],
            },
        )
        preview = data if isinstance(data, dict) else {"output": data}
        raw_text = str(preview.get("cli_preview") or preview.get("output") or "")
        return {
            "adom": adom,
            "device": device,
            "vdom": vdom,
            "preview_text": redact_text(raw_text)[:16384],
            "status": preview.get("status") or "ok",
        }
