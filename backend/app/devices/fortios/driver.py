"""FortiOS (FortiGate) driver over the REST API (DEVICE_DRIVERS.md §25).

Read-only in v0.2: facts, interfaces, VLANs, LLDP neighbors. The REST monitor
API returns structured JSON, so parsing is deterministic — no CLI scraping.

Transport/auth:
- HTTPS on the device's configured port (443 by default).
- Credential profile username "token" → Bearer API token in `password`;
  otherwise HTTP Basic auth with username/password.
- FortiGates commonly run self-signed certificates; TLS verification is off
  by default here and cert-pinning is a documented follow-up. SSH TOFU does
  not apply (no SSH host key — get_host_key returns None).
"""

from __future__ import annotations

from typing import Any

import httpx

from app.core.errors import (
    AuthenticationFailedError,
    CommandTimeoutError,
    DeviceUnreachableError,
    ErrorCode,
    NetcomplyError,
    ParsingFailedError,
)
from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import DeviceFacts, InterfaceState, Neighbor, Vlan


class FortiOSDriver:
    platform = "fortios"

    SUPPORTED = {
        "device.get_facts",
        "interface.list",
        "interface.get",
        "neighbor.list",
        "vlan.list",
    }

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None

    def supported_capabilities(self) -> set[str]:
        return set(self.SUPPORTED)

    async def open(self, target: ConnectionTarget, secret: Any) -> None:
        headers: dict[str, str] = {}
        auth: tuple[str, str] | None = None
        if getattr(secret, "username", "").lower() == "token":
            headers["Authorization"] = f"Bearer {secret.password}"
        else:
            auth = (secret.username, secret.password)
        self._client = httpx.AsyncClient(
            base_url=f"https://{target.host}:{target.port}",
            # Self-signed certs are the FortiGate norm; cert pinning is a
            # documented follow-up (DEVICE_DRIVERS.md §25).
            verify=False,  # noqa: S501  # nosec B501
            headers=headers,
            auth=auth,
            timeout=30.0,
        )
        try:
            await self._get("/api/v2/monitor/system/status")
        except NetcomplyError:
            await self.close()
            raise

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def get_host_key(self) -> None:
        return None  # REST transport: no SSH host key (TLS pinning is future work)

    # ---------------------------------------------------------------- reads

    async def get_facts(self) -> DeviceFacts:
        status = await self._get("/api/v2/monitor/system/status")
        hostname = status.get("hostname")
        if not hostname:
            global_cfg = await self._get("/api/v2/cmdb/system/global")
            hostname = global_cfg.get("hostname", "")
        version = status.get("version", "")
        build = status.get("build")
        os_version = f"{version} build {build}" if build else version or None
        return DeviceFacts(
            hostname=hostname or "",
            vendor="fortinet",
            platform="fortios",
            model=status.get("model") or status.get("platform"),
            serial_number=status.get("serial"),
            os_version=os_version,
        )

    async def list_interfaces(self, filters: dict[str, Any] | None = None) -> list[InterfaceState]:
        # CMDB carries admin state/description/VLAN binding; the monitor table
        # carries link state and speed. Merge by interface name.
        cmdb = await self._get("/api/v2/cmdb/system/interface")
        monitor_rows = await self._get_monitor_interfaces()
        out: list[InterfaceState] = []
        for row in cmdb:
            name = row.get("name", "")
            if not name:
                continue
            mon = monitor_rows.get(name, {})
            if_type = (row.get("type") or "").lower()
            is_vlan = if_type == "vlan" or if_type == "aggregate" and row.get("vlanid")
            vlan_id = row.get("vlanid") or None
            admin_up = row.get("status", "up") == "up"
            # Logical interfaces (VLANs) have no physical link row; their
            # operational state follows admin state.
            oper_up = bool(mon.get("link")) if name in monitor_rows else admin_up
            out.append(
                InterfaceState(
                    name=name,
                    short_name=name,
                    description=(row.get("description") or "").strip() or None,
                    admin_status="up" if admin_up else "down",
                    oper_status="up" if oper_up else "down",
                    mode="access" if is_vlan else "routed",
                    access_vlan=int(vlan_id) if is_vlan and vlan_id else None,
                    speed_mbps=int(mon["speed"]) if mon.get("speed") else None,
                    duplex=mon.get("duplex") or None,
                )
            )
        return self._filter(out, filters or {})

    async def get_interface(self, name: str) -> InterfaceState | None:
        for iface in await self.list_interfaces():
            if iface.name.lower() == name.lower():
                return iface
        return None

    async def list_vlans(self) -> list[Vlan]:
        cmdb = await self._get("/api/v2/cmdb/system/interface")
        vlans: list[Vlan] = []
        for row in cmdb:
            if (row.get("type") or "").lower() != "vlan":
                continue
            vlan_id = row.get("vlanid")
            if vlan_id is None:
                continue
            parent = row.get("interface") or ""
            vlans.append(
                Vlan(
                    vlan_id=int(vlan_id),
                    name=row.get("name", ""),
                    status="active",
                    interfaces=[parent] if parent else [],
                )
            )
        return vlans

    async def get_neighbors(self) -> list[Neighbor]:
        rows = await self._get("/api/v2/monitor/lldp/neighbors")
        neighbors: list[Neighbor] = []
        # FortiOS returns a dict keyed by local interface, each holding a list
        # of LLDP records.
        items = rows.items() if isinstance(rows, dict) else []
        for local_interface, records in items:
            for record in records or []:
                neighbors.append(
                    Neighbor(
                        local_interface=local_interface,
                        neighbor_hostname=record.get("system_name")
                        or record.get("chassis_id")
                        or "",
                        neighbor_interface=record.get("port_id")
                        or record.get("port_description")
                        or None,
                        neighbor_ip=record.get("management_ip") or None,
                        platform=record.get("system_description") or None,
                        capabilities=None,
                        protocol="lldp",
                    )
                )
        return neighbors

    # ---------------------------------------------------------------- http

    async def _get_monitor_interfaces(self) -> dict[str, dict[str, Any]]:
        try:
            rows = await self._get("/api/v2/monitor/system/interface")
        except NetcomplyError:
            return {}
        out: dict[str, dict[str, Any]] = {}
        if isinstance(rows, list):
            for row in rows:
                name = row.get("name") or row.get("id")
                if name:
                    out[name] = row
        return out

    async def _get(self, path: str) -> Any:
        assert self._client is not None
        try:
            response = await self._client.get(path)
        except httpx.ConnectError as exc:
            raise DeviceUnreachableError("The device is unreachable.") from exc
        except httpx.TimeoutException as exc:
            raise CommandTimeoutError("The device did not respond in time.") from exc
        if response.status_code == 401:
            raise AuthenticationFailedError(
                "Authentication failed for the selected device.",
                details={"hint": "FortiOS REST: username 'token' uses password as API token."},
            )
        if response.status_code >= 400:
            raise NetcomplyError(
                f"FortiOS API rejected the request (HTTP {response.status_code}).",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise ParsingFailedError("FortiOS returned a non-JSON response.") from exc
        if isinstance(payload, dict) and payload.get("status") not in (None, "success", 0, "0"):
            raise NetcomplyError(
                f"FortiOS API error: {payload.get('status')}.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )
        return payload.get("results", payload) if isinstance(payload, dict) else payload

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
            pattern = filters["name_pattern"].lower()
            out = [i for i in out if pattern in i.name.lower()]
        return out
