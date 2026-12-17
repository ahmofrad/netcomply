"""FortiWeb Web Application Firewall (WAF) REST API driver (DEVICE_DRIVERS.md §25e).

Communicates over HTTPS ``/api/v2.0/...`` using either:
- Bearer API token (credential profile username ``token`` / ``apikey``), OR
- FortiWeb token login ``POST /api/v2.0/user/login`` (with Basic auth fallback).

TLS verification defaults to ``false`` (with X.509 SHA-256 TOFU pinning via
``get_host_key``) and is configurable via ``NETCOMPLY_FORTIWEB_VERIFY_TLS`` and
``NETCOMPLY_FORTIWEB_CA_BUNDLE``.
"""

from __future__ import annotations

import base64
import contextlib
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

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
from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import (
    ClockStatus,
    DeviceFacts,
    HostKeyInfo,
    InterfaceState,
    InventoryItem,
    SystemResources,
)
from app.devices.base.tls import get_tls_host_key


def _to_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _parse_cert_expiry(raw_valid_to: Any) -> tuple[str | None, int | None, str]:
    """Compute ISO/date expiry, remaining days, and status from FortiWeb cert validity strings."""
    if not raw_valid_to:
        return None, None, "unknown"
    text = str(raw_valid_to).strip()
    dt: datetime | None = None
    for fmt in (
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
        "%b %d %H:%M:%S %Y GMT",
        "%b %d %H:%M:%S %Y",
    ):
        try:
            dt = datetime.strptime(text, fmt).replace(tzinfo=UTC)
            break
        except ValueError:
            continue
    if dt is None:
        return text, None, "unknown"
    days = int((dt - datetime.now(UTC)).total_seconds() // 86400)
    status = "expired" if days < 0 else ("expiring_soon" if days <= 30 else "valid")
    return dt.date().isoformat(), days, status


class FortiWebDriver:
    platform = "fortiweb"

    SUPPORTED = {
        "device.get_facts",
        "device.get_config",
        "config.backup",
        "interface.list",
        "interface.get",
        "system.get_resources",
        "system.get_inventory",
        "system.get_clock",
        "ha.status",
        "waf.virtual_server.list",
        "waf.server_pool.list",
        "waf.policy.list",
        "waf.cert.list",
        "waf.logs.attack",
        "waf.logs.traffic",
        "waf.ip_list.list",
        "waf.server_pool.set_member_status",
        "waf.ip_list.add",
        "waf.ip_list.remove",
        "waf.policy.set_status",
    }

    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        verify: bool | str | None = None,
    ) -> None:
        self._transport = transport
        self._verify_override = verify
        self._target: ConnectionTarget | None = None
        self._client: httpx.AsyncClient | None = None
        self._credentials: tuple[str, str] | None = None
        self._login_token: str | None = None

    def supported_capabilities(self) -> set[str]:
        return set(self.SUPPORTED)

    async def open(self, target: ConnectionTarget, secret: Any) -> None:
        self._target = target
        settings = get_settings()
        username = getattr(secret, "username", "")
        password = secret.password
        headers: dict[str, str] = {"Accept": "application/json"}
        if username.lower() in {"token", "apikey", "api_key"}:
            headers["Authorization"] = f"Bearer {password}"
        else:
            self._credentials = (username, password)
            headers["Authorization"] = (
                "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()
            )
        verify: bool | str
        if self._verify_override is not None:
            verify = self._verify_override
        elif settings.fortiweb_ca_bundle:
            verify = settings.fortiweb_ca_bundle
        else:
            verify = settings.fortiweb_verify_tls

        self._client = httpx.AsyncClient(
            base_url=f"https://{target.host}:{target.port}",
            verify=verify,
            headers=headers,
            timeout=float(settings.fortiweb_timeout_seconds),
            transport=self._transport,
        )
        try:
            try:
                await self._get("/api/v2.0/system/status")
            except AuthenticationFailedError:
                if username.lower() in {"token", "apikey", "api_key"}:
                    raise
                await self._token_login(username, password)
        except NetcomplyError:
            await self.close()
            raise

    async def _token_login(self, username: str, password: str) -> None:
        assert self._client is not None
        response = await self._client.post(
            "/api/v2.0/user/login",
            json={"username": username, "password": password},
        )
        if response.status_code >= 400:
            raise AuthenticationFailedError("Authentication failed for FortiWeb.")
        try:
            data = response.json()
        except ValueError as exc:
            raise AuthenticationFailedError("Authentication failed for FortiWeb.") from exc
        token = data.get("token") if isinstance(data, dict) else None
        if not token:
            raise AuthenticationFailedError("FortiWeb login did not return a session token.")
        self._login_token = str(token)
        self._client.headers["Authorization"] = f"Bearer {self._login_token}"
        await self._get("/api/v2.0/system/status")

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def get_host_key(self) -> HostKeyInfo | None:
        if self._target is None:
            return None
        return await get_tls_host_key(self._target.host, self._target.port)

    # ---------------------------------------------------------------- reads

    async def get_facts(self) -> DeviceFacts:
        raw = await self._get("/api/v2.0/system/status")
        st = raw if isinstance(raw, dict) else {}
        hostname = str(st.get("hostname") or st.get("host_name") or "")
        if not hostname:
            with contextlib.suppress(NetcomplyError):
                g = await self._get("/api/v2.0/cmdb/system/global")
                if isinstance(g, dict):
                    hostname = str(g.get("hostname") or "")
        version = str(st.get("version") or st.get("firmware_version") or "")
        build = st.get("build")
        os_ver = f"{version} build {build}" if build and version else (version or None)
        return DeviceFacts(
            hostname=hostname or (self._target.hostname if self._target else ""),
            vendor="fortinet",
            platform="fortiweb",
            model=st.get("model") or st.get("platform"),
            serial_number=st.get("serial") or st.get("serial_number"),
            os_version=os_ver,
            uptime_seconds=_to_int(st.get("uptime")),
        )

    async def get_resources(self) -> SystemResources:
        raw = await self._get("/api/v2.0/system/status.performance")
        perf = raw if isinstance(raw, dict) else {}
        cpu = _to_int(perf.get("cpu") or perf.get("cpu_usage"))
        mem_total = _to_int(perf.get("memory_total") or perf.get("mem_total"))
        mem_used = _to_int(perf.get("memory_used") or perf.get("mem_used"))
        mem_free = (
            max(0, mem_total - mem_used)
            if mem_total is not None and mem_used is not None
            else _to_int(perf.get("memory_free"))
        )
        return SystemResources(
            cpu_5_sec_pct=cpu,
            cpu_1_min_pct=_to_int(perf.get("cpu_1m")) or cpu,
            cpu_5_min_pct=_to_int(perf.get("cpu_5m")),
            memory_total_bytes=mem_total,
            memory_used_bytes=mem_used,
            memory_free_bytes=mem_free,
        )

    async def get_inventory(self) -> list[InventoryItem]:
        raw = await self._get("/api/v2.0/system/status")
        st = raw if isinstance(raw, dict) else {}
        return [
            InventoryItem(
                name="Chassis",
                description=str(st.get("platform") or st.get("model") or "FortiWeb Appliance"),
                pid=str(st.get("model") or "") or None,
                vid=str(st.get("version") or "") or None,
                serial_number=str(st.get("serial") or st.get("serial_number") or "") or None,
            )
        ]

    async def get_clock_status(self) -> ClockStatus:
        raw = await self._get("/api/v2.0/system/status")
        st = raw if isinstance(raw, dict) else {}
        ntp_synced: bool | None = None
        source: str | None = None
        with contextlib.suppress(NetcomplyError):
            ntp = await self._get("/api/v2.0/cmdb/system/time.ntp")
            if isinstance(ntp, dict):
                ntp_synced = str(ntp.get("ntpsync", "")).lower() in {"enable", "true", "1"}
                source = "NTP" if ntp_synced else "local"
        return ClockStatus(
            time=str(st.get("system_time") or st.get("time") or "") or None,
            timezone=str(st.get("timezone") or "") or None,
            time_source=source,
            ntp_synced=ntp_synced,
        )

    async def list_interfaces(self, filters: dict[str, Any] | None = None) -> list[InterfaceState]:
        rows = await self._get("/api/v2.0/cmdb/system/network.interface")
        if not isinstance(rows, list):
            return []
        out: list[InterfaceState] = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            name = str(r.get("name") or "")
            if not name:
                continue
            admin_up = str(r.get("status", "up")).lower() in {"up", "enable"}
            link_raw = r.get("link_status") or r.get("oper_status")
            oper_up = (
                str(link_raw).lower() in {"up", "true", "1"} if link_raw is not None else admin_up
            )
            out.append(
                InterfaceState(
                    name=name,
                    short_name=name,
                    description=(str(r.get("description") or "").strip()) or None,
                    admin_status="up" if admin_up else "down",
                    oper_status="up" if oper_up else "down",
                    mode="routed",
                    speed_mbps=_to_int(r.get("speed")),
                )
            )
        f = filters or {}
        if f.get("oper_status"):
            out = [i for i in out if i.oper_status == f["oper_status"]]
        if f.get("admin_status"):
            out = [i for i in out if i.admin_status == f["admin_status"]]
        if f.get("name_pattern"):
            pat = str(f["name_pattern"]).lower()
            out = [i for i in out if pat in i.name.lower()]
        return out

    async def get_interface(self, name: str) -> InterfaceState | None:
        for i in await self.list_interfaces():
            if i.name.lower() == name.lower():
                return i
        return None

    async def get_config(self, config_type: str = "running") -> str:
        assert self._client is not None
        for path in (
            "/api/v2.0/system/config/backup",
            "/api/v2.0/system/maintenance.backup_restore",
        ):
            response = await self._client.request("GET", path)
            if response.status_code == 401:
                raise AuthenticationFailedError("Authentication failed for FortiWeb.")
            if response.status_code == 404:
                continue
            if response.status_code >= 400:
                raise NetcomplyError(
                    f"FortiWeb config backup failed (HTTP {response.status_code}).",
                    code=ErrorCode.COMMAND_REJECTED,
                    http_status=502,
                )
            return response.text
        raise NetcomplyError(
            "FortiWeb config backup endpoint not available.",
            code=ErrorCode.COMMAND_REJECTED,
            http_status=502,
        )

    async def get_ha_status(self) -> dict[str, Any]:
        ha_cfg: dict[str, Any] = {}
        with contextlib.suppress(NetcomplyError):
            res = await self._get("/api/v2.0/cmdb/system/ha")
            if isinstance(res, dict):
                ha_cfg = res
        ha_state: dict[str, Any] = {}
        with contextlib.suppress(NetcomplyError):
            res = await self._get("/api/v2.0/system/status.ha")
            if isinstance(res, dict):
                ha_state = res

        mode = str(ha_cfg.get("mode") or ha_state.get("mode") or "standalone")
        group_name = str(ha_cfg.get("group-name") or ha_cfg.get("group_name") or "")
        members_raw = ha_state.get("members") or []
        members: list[dict[str, Any]] = []
        for idx, m in enumerate(members_raw):
            if not isinstance(m, dict):
                continue
            members.append(
                {
                    "hostname": str(m.get("hostname") or m.get("name") or f"waf-{idx + 1}"),
                    "serial": str(m.get("serial") or m.get("serial_no") or ""),
                    "role": str(m.get("role") or ("primary" if m.get("master") else "secondary")),
                    "state": str(m.get("state") or "healthy"),
                }
            )
        sync = str(
            ha_state.get("sync_status")
            or ("standalone" if mode == "standalone" and len(members) <= 1 else "in-sync")
        )
        return {"mode": mode, "group_name": group_name, "sync_status": sync, "members": members}

    # ---------------------------------------------------------------- WAF reads

    async def list_waf_virtual_servers(self) -> list[dict[str, Any]]:
        rows = await self._get("/api/v2.0/cmdb/server-policy/vserver")
        if not isinstance(rows, list):
            return []
        return [
            {
                "name": str(r.get("name") or ""),
                "ip": str(r.get("ip") or r.get("vip") or ""),
                "interface": str(r.get("interface") or ""),
                "status": str(r.get("status") or "enable"),
                "vserver_type": str(r.get("type") or "vip"),
                "ssl": str(r.get("ssl") or "disable"),
                "comment": str(r.get("comment") or ""),
            }
            for r in rows
            if isinstance(r, dict)
        ]

    async def list_waf_server_pools(self, *, pool_name: str | None = None) -> list[dict[str, Any]]:
        rows = await self._get("/api/v2.0/cmdb/server-policy/server-pool")
        if not isinstance(rows, list):
            return []
        pools: list[dict[str, Any]] = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            pname = str(r.get("name") or "")
            if pool_name and pname != pool_name:
                continue
            raw_members = r.get("sz_pserver_list") or r.get("pserver-list") or []
            if not raw_members and pname:
                with contextlib.suppress(NetcomplyError):
                    sub = await self._get(
                        "/api/v2.0/cmdb/server-policy/server-pool/pserver-list",
                        params={"mkey": pname},
                    )
                    if isinstance(sub, list):
                        raw_members = sub
            members: list[dict[str, Any]] = []
            for m in raw_members if isinstance(raw_members, list) else []:
                if not isinstance(m, dict):
                    continue
                status = str(m.get("status") or "enable").lower()
                health = str(
                    m.get("health")
                    or m.get("health-check-status")
                    or ("up" if status == "enable" else status)
                ).lower()
                members.append(
                    {
                        "id": str(m.get("id") or m.get("sub_mkey") or m.get("ip") or ""),
                        "ip": str(m.get("ip") or m.get("domain") or ""),
                        "port": _to_int(m.get("port")) or 80,
                        "status": status,
                        "health": health,
                        "weight": _to_int(m.get("weight")) or 1,
                    }
                )
            healthy = sum(
                1
                for m in members
                if m["status"] == "enable" and m["health"] in {"up", "healthy", "ok", "enable"}
            )
            pools.append(
                {
                    "name": pname,
                    "type": str(r.get("type") or "reverse-proxy"),
                    "lb_algo": str(r.get("lb-algo") or r.get("lb_algo") or "round-robin"),
                    "health_check": str(r.get("health") or ""),
                    "member_count": len(members),
                    "healthy_count": healthy,
                    "members": members,
                }
            )
        return pools

    async def get_waf_policies(self) -> list[dict[str, Any]]:
        rows = await self._get("/api/v2.0/cmdb/server-policy/policy")
        if not isinstance(rows, list):
            return []
        return [
            {
                "name": str(r.get("name") or ""),
                "deployment_mode": str(
                    r.get("deployment-mode") or r.get("deployment_mode") or "server-pool"
                ),
                "status": str(r.get("status") or "enable"),
                "protocol": str(r.get("protocol") or "HTTP"),
                "virtual_server": str(r.get("vserver") or ""),
                "server_pool": str(r.get("service-pool") or r.get("server-pool") or ""),
                "protection_profile": str(
                    r.get("web-protection-profile") or r.get("protection_profile") or ""
                ),
                "monitor_mode": str(r.get("monitor-mode") or "disable"),
                "https_service": str(r.get("https-service") or ""),
                "service": str(r.get("service") or ""),
                "comment": str(r.get("comment") or ""),
            }
            for r in rows
            if isinstance(r, dict)
        ]

    async def list_waf_certs(self) -> list[dict[str, Any]]:
        rows = await self._get("/api/v2.0/cmdb/system/certificate.local")
        if not isinstance(rows, list):
            return []
        certs: list[dict[str, Any]] = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            valid_to, days_left, status = _parse_cert_expiry(
                r.get("valid-to") or r.get("valid_to") or r.get("not_after")
            )
            certs.append(
                {
                    "name": str(r.get("name") or ""),
                    "subject": str(r.get("subject") or ""),
                    "issuer": str(r.get("issuer") or ""),
                    "valid_from": str(r.get("valid-from") or r.get("valid_from") or "") or None,
                    "valid_to": valid_to,
                    "days_remaining": days_left,
                    "status": status,
                    "serial_number": str(r.get("serial") or r.get("serial_number") or ""),
                    "comments": str(r.get("comments") or ""),
                }
            )
        return certs

    async def get_waf_attack_logs(
        self,
        *,
        count: int = 50,
        src_ip: str | None = None,
        policy: str | None = None,
        action: str | None = None,
    ) -> list[dict[str, Any]]:
        return await self._get_waf_logs(
            "/api/v2.0/log/attack",
            count=count,
            src_ip=src_ip,
            policy=policy,
            action=action,
            kind="attack",
        )

    async def get_waf_traffic_logs(
        self,
        *,
        count: int = 50,
        src_ip: str | None = None,
        policy: str | None = None,
        action: str | None = None,
    ) -> list[dict[str, Any]]:
        return await self._get_waf_logs(
            "/api/v2.0/log/traffic",
            count=count,
            src_ip=src_ip,
            policy=policy,
            action=action,
            kind="traffic",
        )

    async def _get_waf_logs(
        self,
        path: str,
        *,
        count: int,
        src_ip: str | None,
        policy: str | None,
        action: str | None,
        kind: str,
    ) -> list[dict[str, Any]]:
        raw = await self._get(path, params={"count": count})
        rows = raw if isinstance(raw, list) else []
        out: list[dict[str, Any]] = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            sip = str(r.get("src") or r.get("src_ip") or "")
            pol = str(r.get("policy") or r.get("service_policy") or "")
            act = str(r.get("action") or "")
            if src_ip and sip != src_ip:
                continue
            if policy and pol.lower() != policy.lower():
                continue
            if action and act.lower() != action.lower():
                continue
            item: dict[str, Any] = {
                "timestamp": f"{r.get('date', '')} {r.get('time', '')}".strip()
                or str(r.get("timestamp") or ""),
                "src_ip": sip,
                "dst_ip": str(r.get("dst") or r.get("dst_ip") or ""),
                "http_host": str(r.get("http_host") or r.get("host") or ""),
                "http_url": redact_text(str(r.get("http_url") or r.get("url") or ""))[:200],
                "policy": pol,
                "action": act,
                "log_type": kind,
            }
            if kind == "attack":
                item["signature_id"] = str(r.get("sig_id") or r.get("signature_id") or "")
                item["threat_level"] = str(r.get("severity") or r.get("threat_level") or "")
                item["attack_type"] = str(r.get("main_type") or r.get("sub_type") or "")
                item["message"] = redact_text(str(r.get("msg") or ""))[:300]
            else:
                item["http_method"] = str(r.get("http_method") or "")
                item["http_retcode"] = _to_int(r.get("http_retcode"))
                item["bytes"] = _to_int(r.get("http_reslen") or r.get("bytes"))
            out.append(item)
            if len(out) >= count:
                break
        return out

    async def get_waf_ip_list(self, list_name: str = "default") -> list[dict[str, Any]]:
        rows = await self._get("/api/v2.0/cmdb/waf/ip-list", params={"mkey": list_name})
        entries: list[dict[str, Any]] = []
        if isinstance(rows, dict):
            raw_list = rows.get("members") or rows.get("entries") or rows.get("sz_list") or []
            if isinstance(raw_list, list):
                rows = raw_list
            else:
                rows = []
        for r in rows if isinstance(rows, list) else []:
            if not isinstance(r, dict):
                continue
            # Support either a group wrapper {"name": ..., "entries": [...]} or direct member rows
            if "entries" in r and isinstance(r["entries"], list):
                if r.get("name") and str(r.get("name")) != list_name:
                    continue
                for sub in r["entries"]:
                    if isinstance(sub, dict):
                        entries.append(
                            {
                                "id": str(sub.get("id") or sub.get("ip") or ""),
                                "ip": str(sub.get("ip") or ""),
                                "type": str(sub.get("type") or "black-ip"),
                                "list_name": list_name,
                            }
                        )
            elif r.get("ip"):
                entries.append(
                    {
                        "id": str(r.get("id") or r.get("ip") or ""),
                        "ip": str(r.get("ip") or ""),
                        "type": str(r.get("type") or "black-ip"),
                        "list_name": str(r.get("list_name") or list_name),
                    }
                )
        return entries

    # ---------------------------------------------------------------- WAF writes

    async def set_waf_pool_member_status(self, pool_name: str, member_id: str, status: str) -> None:
        await self._request(
            "PUT",
            "/api/v2.0/cmdb/server-policy/server-pool/pserver-list",
            params={"mkey": pool_name, "sub_mkey": member_id},
            json={"status": status},
        )

    async def add_waf_ip_list_entry(
        self, list_name: str, ip: str, entry_type: str = "black-ip"
    ) -> None:
        await self._request(
            "POST",
            "/api/v2.0/cmdb/waf/ip-list",
            params={"mkey": list_name},
            json={"ip": ip, "type": entry_type},
        )

    async def remove_waf_ip_list_entry(self, list_name: str, entry_id: str) -> None:
        await self._request(
            "DELETE",
            "/api/v2.0/cmdb/waf/ip-list",
            params={"mkey": list_name, "sub_mkey": entry_id},
        )

    async def set_waf_policy_status(self, policy_name: str, enabled: bool) -> None:
        await self._request(
            "PUT",
            f"/api/v2.0/cmdb/server-policy/policy/{quote(policy_name, safe='')}",
            params={"mkey": policy_name},
            json={"status": "enable" if enabled else "disable"},
        )

    # ---------------------------------------------------------------- HTTP core

    async def _get(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        results, _ = await self._request_envelope("GET", path, params=params)
        return results

    async def _request(
        self,
        method: str,
        path: str,
        json: dict[str, Any] | None = None,
        *,
        params: dict[str, Any] | None = None,
    ) -> None:
        await self._request_envelope(method, path, json=json, params=params)

    async def _request_envelope(
        self,
        method: str,
        path: str,
        json: dict[str, Any] | None = None,
        *,
        params: dict[str, Any] | None = None,
        _retried: bool = False,
    ) -> tuple[Any, dict[str, Any]]:
        assert self._client is not None
        try:
            response = await self._client.request(method, path, json=json, params=params)
        except httpx.ConnectError as exc:
            raise DeviceUnreachableError("The device is unreachable.") from exc
        except httpx.TimeoutException as exc:
            raise CommandTimeoutError("The device did not respond in time.") from exc
        if response.status_code == 401:
            if self._credentials is not None and not _retried:
                await self._token_login(*self._credentials)
                return await self._request_envelope(
                    method, path, json=json, params=params, _retried=True
                )
            raise AuthenticationFailedError("Authentication failed for FortiWeb.")
        if response.status_code >= 400:
            raise NetcomplyError(
                f"FortiWeb API rejected the request (HTTP {response.status_code} for {path}).",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise ParsingFailedError("FortiWeb returned a non-JSON response.") from exc
        if not isinstance(payload, dict):
            return payload, {}
        return payload.get("results", payload), payload
