"""FortiOS (FortiGate) driver over the REST API (DEVICE_DRIVERS.md §25).

The REST monitor & CMDB APIs return structured JSON, so parsing is deterministic
— no CLI scraping. Supports single-VDOM, explicit VDOM (`target.vdom` or
per-capability `vdom`), and wildcard `vdom="*"` fan-out on read endpoints.

Transport/auth:
- HTTPS on the device's configured port (443 by default).
- Credential profile username "token" -> Bearer API token in `password`.
- Otherwise HTTP Basic is tried first, then GUI session login
  (POST /logincheck + session cookie + X-CSRFTOKEN) — FortiOS disables REST
  basic auth for many local admin accounts, while GUI login still works.
- TLS verification is controlled by `fortios_verify_tls` / `fortios_ca_bundle`
  (defaults to verify=False with X.509 SHA-256 TOFU pinning via `get_host_key`).

Response-shape notes, validated against a FortiGate-1800F on FortiOS 7.2:
- Every response envelope (even errors) carries serial/version/build.
- /api/v2/monitor/system/interface returns a dict keyed by interface name (or list).
- LLDP neighbors live at /api/v2/monitor/network/lldp/neighbors (7.2) —
  /api/v2/monitor/lldp/neighbors is 7.4+; both are tried.
"""

from __future__ import annotations

import contextlib
import ipaddress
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
    ValidationFailedError,
)
from app.core.security import redact_text
from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import (
    ArpEntry,
    ClockStatus,
    DeviceFacts,
    HostKeyInfo,
    InterfaceState,
    InventoryItem,
    LogEntry,
    Neighbor,
    Route,
    RoutingNeighbor,
    SystemResources,
    Vlan,
)
from app.devices.base.tls import get_tls_host_key

_DUPLEX = {0: "half", 1: "full"}
_PROTO_NAMES = {1: "icmp", 6: "tcp", 17: "udp", 47: "gre", 50: "esp", 58: "icmpv6"}
_PROTO_NUMS = {"icmp": 1, "tcp": 6, "udp": 17, "gre": 47, "esp": 50, "icmpv6": 58}


def _to_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _split_cidr(
    ip_mask: Any, fallback_ip: Any = None, fallback_mask: Any = None
) -> tuple[str, int | None]:
    raw = str(ip_mask or "").strip()
    if "/" in raw:
        try:
            net = ipaddress.ip_network(raw, strict=False)
            return str(net.network_address), int(net.prefixlen)
        except ValueError:
            parts = raw.split("/", 1)
            return parts[0], _to_int(parts[1])
    if fallback_ip and fallback_mask:
        try:
            net = ipaddress.ip_network(f"{fallback_ip}/{fallback_mask}", strict=False)
            return str(net.network_address), int(net.prefixlen)
        except ValueError:
            pass
    return (raw or str(fallback_ip or "")), None


class FortiOSDriver:
    platform = "fortios"

    SUPPORTED = {
        "device.get_facts",
        "interface.list",
        "interface.get",
        "neighbor.list",
        "vlan.list",
        "arp.list",
        "system.get_resources",
        "system.get_logs",
        "system.get_inventory",
        "system.get_clock",
        "routing.get_routes",
        "routing.get_neighbors",
        "vdom.list",
        "ha.status",
        "firewall.policy.list",
        "firewall.policy.lookup",
        "firewall.session.list",
        "vpn.ipsec.list",
        "firewall.vip.list",
        "firewall.service.list",
        "config.backup",
        "device.get_config",
        "firewall.policy.create",
        "firewall.policy.delete",
        "firewall.policy.set_status",
        "interface.shutdown",
        "interface.no_shutdown",
        "interface.set_description",
        "address.create",
        "address.delete",
        "address_group.create",
        "address_group.delete",
    }

    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        verify: bool | str | None = None,
    ) -> None:
        self._client: httpx.AsyncClient | None = None
        self._session_auth = False
        self._credentials: tuple[str, str] | None = None
        self._transport = transport  # tests inject httpx.MockTransport here
        self._verify_override = verify
        self._target: ConnectionTarget | None = None

    def supported_capabilities(self) -> set[str]:
        return set(self.SUPPORTED)

    def _effective_vdom(self, vdom: str | None = None) -> str | None:
        if vdom is not None and vdom.strip():
            return vdom.strip()
        if self._target is not None and getattr(self._target, "vdom", None):
            return str(self._target.vdom).strip() or None
        return None

    def _vdom_params(
        self,
        vdom: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        params: dict[str, Any] = dict(extra) if extra else {}
        effective = self._effective_vdom(vdom)
        if effective and effective != "*":
            params["vdom"] = effective
        return params or None

    def _write_vdom_params(self) -> dict[str, Any] | None:
        effective = self._effective_vdom()
        if effective == "*":
            raise ValidationFailedError(
                "Wildcard VDOM '*' is only valid for reads; set a specific VDOM for writes."
            )
        return {"vdom": effective} if effective else None

    async def _resolve_vdoms(self, vdom: str | None = None) -> list[str | None]:
        effective = self._effective_vdom(vdom)
        if effective == "*":
            vdom_rows = await self.list_vdoms()
            names: list[str | None] = [str(r["name"]) for r in vdom_rows if r.get("name")]
            return names or [None]
        if effective:
            return [effective]
        return [None]

    async def open(self, target: ConnectionTarget, secret: Any) -> None:
        self._target = target
        settings = get_settings()
        username = getattr(secret, "username", "")
        password = secret.password
        headers: dict[str, str] = {}
        if username.lower() == "token":
            headers["Authorization"] = f"Bearer {password}"
        else:
            # Header form (not httpx auth=) so the session fallback can drop it.
            import base64

            headers["Authorization"] = (
                "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()
            )
        verify: bool | str
        if self._verify_override is not None:
            verify = self._verify_override
        elif settings.fortios_ca_bundle:
            verify = settings.fortios_ca_bundle
        else:
            verify = settings.fortios_verify_tls

        self._client = httpx.AsyncClient(
            base_url=f"https://{target.host}:{target.port}",
            verify=verify,
            headers=headers,
            timeout=float(settings.fortios_timeout_seconds),
            transport=self._transport,
        )
        try:
            try:
                await self._get("/api/v2/monitor/system/status")
            except AuthenticationFailedError:
                if username.lower() == "token":
                    raise
                # GUI session login (FortiOS commonly rejects REST basic auth).
                await self._session_login(username, password)
        except NetcomplyError:
            await self.close()
            raise

    async def _session_login(self, username: str, password: str) -> None:
        assert self._client is not None
        # The logincheck form accepts body credentials regardless of any
        # basic-auth header; the session cookie replaces it afterwards.
        await self._client.post("/logincheck", data={"username": username, "secretkey": password})
        csrf = next(
            (v for k, v in self._client.cookies.items() if k.startswith("ccsrftoken")), ""
        ).strip('"')
        if not csrf:
            raise AuthenticationFailedError(
                "Authentication failed for the selected device.",
                details={"hint": "FortiOS GUI session login did not issue a session cookie."},
            )
        # Session cookie + CSRF authenticate now; drop the Authorization
        # header so FortiOS does not evaluate the rejected basic credentials.
        self._client.headers.pop("Authorization", None)
        self._client.headers["X-CSRFTOKEN"] = csrf
        self._session_auth = True
        self._credentials = (username, password)
        # Confirm the session actually works.
        await self._get("/api/v2/monitor/system/status")

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def get_host_key(self) -> HostKeyInfo | None:
        """TLS pinning via TOFU policy (SECURITY.md §10.1)."""
        if self._target is None:
            return None
        return await get_tls_host_key(self._target.host, self._target.port)

    # ---------------------------------------------------------------- reads

    async def get_facts(self) -> DeviceFacts:
        status, envelope = await self._request_envelope("GET", "/api/v2/monitor/system/status")
        hostname = status.get("hostname") if isinstance(status, dict) else None
        if not hostname:
            global_cfg, _ = await self._request_envelope("GET", "/api/v2/cmdb/system/global")
            hostname = global_cfg.get("hostname", "") if isinstance(global_cfg, dict) else ""
        version = envelope.get("version") or ""
        build = envelope.get("build")
        os_version = f"{version} build {build}" if build else version or None
        model = (
            status.get("model") or status.get("model_name") if isinstance(status, dict) else None
        )
        return DeviceFacts(
            hostname=hostname or "",
            vendor="fortinet",
            platform="fortios",
            model=model,
            serial_number=envelope.get("serial"),
            os_version=os_version,
        )

    async def list_vdoms(self) -> list[dict[str, Any]]:
        try:
            rows = await self._get("/api/v2/cmdb/system/vdom")
        except NetcomplyError as exc:
            if exc.http_status == 502 and ("404" in exc.message or "error" in exc.message.lower()):
                return [
                    {
                        "name": self._effective_vdom() or "root",
                        "short_name": self._effective_vdom() or "root",
                        "opmode": "nat",
                        "comments": "Single-VDOM mode",
                    }
                ]
            raise
        if not isinstance(rows, list) or not rows:
            return [
                {
                    "name": self._effective_vdom() or "root",
                    "short_name": self._effective_vdom() or "root",
                    "opmode": "nat",
                    "comments": "",
                }
            ]
        return [
            {
                "name": str(r.get("name") or ""),
                "short_name": str(r.get("short-name") or r.get("name") or ""),
                "opmode": str(r.get("opmode") or "nat"),
                "comments": str(r.get("comments") or ""),
            }
            for r in rows
            if isinstance(r, dict) and r.get("name")
        ]

    async def list_interfaces(
        self, filters: dict[str, Any] | None = None, *, vdom: str | None = None
    ) -> list[InterfaceState]:
        # CMDB carries admin state/description/VLAN binding; the monitor table
        # (dict keyed by name) carries link state and speed.
        out: list[InterfaceState] = []
        seen_names: set[str] = set()
        for v in await self._resolve_vdoms(vdom):
            params = self._vdom_params(v)
            cmdb = await self._get("/api/v2/cmdb/system/interface", params=params)
            monitor_rows = await self._get_monitor_interfaces(vdom=v)
            for row in cmdb or []:
                name = row.get("name", "")
                if not name or name in seen_names:
                    continue
                seen_names.add(name)
                mon = monitor_rows.get(name, {})
                if_type = (row.get("type") or "").lower()
                raw_vlan = row.get("vlanid")
                is_vlan = if_type == "vlan" and raw_vlan
                admin_up = row.get("status", "up") == "up"
                # Logical interfaces (VLANs, tunnels, vdom-links) have no physical
                # link row; their operational state follows admin state.
                oper_up = bool(mon.get("link")) if name in monitor_rows else admin_up
                duplex_raw = mon.get("duplex")
                out.append(
                    InterfaceState(
                        name=name,
                        short_name=name,
                        description=(row.get("description") or "").strip() or None,
                        admin_status="up" if admin_up else "down",
                        oper_status="up" if oper_up else "down",
                        mode="access" if is_vlan else "routed",
                        access_vlan=int(raw_vlan) if is_vlan else None,
                        speed_mbps=int(mon["speed"]) if mon.get("speed") else None,
                        duplex=_DUPLEX.get(duplex_raw) if isinstance(duplex_raw, int) else None,
                    )
                )
        return self._filter(out, filters or {})

    async def get_interface(self, name: str) -> InterfaceState | None:
        for iface in await self.list_interfaces():
            if iface.name.lower() == name.lower():
                return iface
        return None

    async def list_vlans(self, *, vdom: str | None = None) -> list[Vlan]:
        vlans: list[Vlan] = []
        seen: set[tuple[int, str]] = set()
        for v in await self._resolve_vdoms(vdom):
            cmdb = await self._get("/api/v2/cmdb/system/interface", params=self._vdom_params(v))
            for row in cmdb or []:
                if (row.get("type") or "").lower() != "vlan":
                    continue
                vlan_id = row.get("vlanid")
                if vlan_id is None:
                    continue
                vid = int(vlan_id)
                vname = row.get("name", "")
                if (vid, vname) in seen:
                    continue
                seen.add((vid, vname))
                parent = row.get("interface") or ""
                vlans.append(
                    Vlan(
                        vlan_id=vid,
                        name=vname,
                        status="active",
                        interfaces=[parent] if parent else [],
                    )
                )
        return vlans

    async def get_neighbors(self) -> list[Neighbor]:
        rows: Any = None
        for path in (
            "/api/v2/monitor/network/lldp/neighbors",  # FortiOS 7.2
            "/api/v2/monitor/lldp/neighbors",  # FortiOS 7.4+
        ):
            try:
                rows = await self._get(path)
                break
            except NetcomplyError:
                continue
        if not isinstance(rows, list):
            return []
        neighbors: list[Neighbor] = []
        for record in rows:
            addresses = record.get("addresses") or []
            ip = next(
                (a.get("address") for a in addresses if a.get("type") == "ipv4"),
                None,
            )
            # `port` is the local port index; physical ports map to portN.
            port = record.get("port")
            # system_desc is a multi-line banner on Cisco neighbors; keep the
            # first line (model/version info) so tables stay readable.
            system_desc = (record.get("system_desc") or "").split("\n")[0].strip() or None
            neighbors.append(
                Neighbor(
                    local_interface=f"port{port}" if isinstance(port, int) else str(port or ""),
                    neighbor_hostname=record.get("system_name") or record.get("chassis_id") or "",
                    neighbor_interface=record.get("port_id") or record.get("port_desc") or None,
                    neighbor_ip=ip,
                    platform=system_desc,
                    capabilities=None,
                    protocol="lldp",
                )
            )
        return neighbors

    async def get_resources(self) -> SystemResources:
        """Read CPU & memory utilization from FortiOS monitor resource/usage."""
        results = await self._get("/api/v2/monitor/system/resource/usage")
        cpu_cur: int | None = None
        cpu_1m: int | None = None
        cpu_5m: int | None = None
        mem_total: int | None = None
        mem_used: int | None = None
        mem_free: int | None = None

        if isinstance(results, dict):
            cpu_raw = results.get("cpu")
            if isinstance(cpu_raw, list) and cpu_raw:
                entry = cpu_raw[0] if isinstance(cpu_raw[0], dict) else {}
                cpu_cur = _to_int(entry.get("current") or entry.get("cpu"))
                hist = entry.get("historical") if isinstance(entry.get("historical"), dict) else {}
                one = hist.get("1-min") if isinstance(hist, dict) else None
                five = hist.get("5-min") if isinstance(hist, dict) else None
                cpu_1m = _to_int(
                    one.get("average") if isinstance(one, dict) else entry.get("1-min") or cpu_cur
                )
                cpu_5m = _to_int(
                    five.get("average") if isinstance(five, dict) else entry.get("5-min")
                )
            elif isinstance(cpu_raw, dict):
                cpu_cur = _to_int(cpu_raw.get("current"))
                cpu_1m = _to_int(cpu_raw.get("1-min") or cpu_cur)
                cpu_5m = _to_int(cpu_raw.get("5-min"))
            elif isinstance(cpu_raw, int | float):
                cpu_cur = _to_int(cpu_raw)
                cpu_1m = cpu_cur

            mem_raw = results.get("mem")
            mem_entry: dict[str, Any] = {}
            if isinstance(mem_raw, list) and mem_raw and isinstance(mem_raw[0], dict):
                mem_entry = mem_raw[0]
            elif isinstance(mem_raw, dict):
                mem_entry = mem_raw
            total = _to_int(mem_entry.get("total") or results.get("mem_total"))
            used = _to_int(mem_entry.get("used") or results.get("mem_used"))
            free = _to_int(mem_entry.get("free") or results.get("mem_free"))
            if total is not None and used is not None:
                mem_total = total
                mem_used = used
                mem_free = free if free is not None else max(0, total - used)

        return SystemResources(
            cpu_5_sec_pct=cpu_cur,
            cpu_1_min_pct=cpu_1m if cpu_1m is not None else cpu_cur,
            cpu_5_min_pct=cpu_5m,
            memory_total_bytes=mem_total,
            memory_used_bytes=mem_used,
            memory_free_bytes=mem_free,
        )

    async def get_inventory(self) -> list[InventoryItem]:
        status, env = await self._request_envelope("GET", "/api/v2/monitor/system/status")
        st = status if isinstance(status, dict) else {}
        model = st.get("model") or st.get("model_name") or "FortiGate"
        model_num = st.get("model_number")
        desc = f"{st.get('model_name', 'FortiGate')} {model_num or ''}".strip()
        return [
            InventoryItem(
                name="Chassis",
                description=desc or None,
                pid=str(model) if model else None,
                vid=str(env.get("version") or "") or None,
                serial_number=str(env.get("serial") or "") or None,
            )
        ]

    async def get_clock_status(self) -> ClockStatus:
        time_data = await self._get("/api/v2/monitor/system/time")
        td = time_data if isinstance(time_data, dict) else {}
        ntp_synced: bool | None = None
        source: str | None = None
        if "ntpsync" in td:
            ntp_synced = bool(td.get("ntpsync"))
            source = "NTP" if ntp_synced else "local"
        else:
            with contextlib.suppress(NetcomplyError):
                ntp_cfg = await self._get("/api/v2/cmdb/system/ntp")
                if isinstance(ntp_cfg, dict) and "ntpsync" in ntp_cfg:
                    ntp_synced = str(ntp_cfg.get("ntpsync")).lower() in {"enable", "true", "1"}
                    source = "NTP" if ntp_synced else "local"
        raw_time = td.get("time") or td.get("datetime") or td.get("utc_time")
        return ClockStatus(
            time=str(raw_time) if raw_time is not None else None,
            timezone=str(td.get("timezone") or td.get("tz") or "") or None,
            utc_offset=str(td.get("utc_offset") or "") or None,
            time_source=source,
            ntp_synced=ntp_synced,
        )

    async def get_routes(self, *, vdom: str | None = None) -> list[Route]:
        routes: list[Route] = []
        for v in await self._resolve_vdoms(vdom):
            rows = await self._get("/api/v2/monitor/router/ipv4", params=self._vdom_params(v))
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                network, prefix_len = _split_cidr(
                    row.get("ip_mask"), row.get("ip"), row.get("mask")
                )
                gw = str(row.get("gateway") or "").strip()
                routes.append(
                    Route(
                        network=network,
                        prefix_length=prefix_len,
                        protocol=str(row.get("type") or "") or None,
                        distance=_to_int(row.get("distance")),
                        metric=_to_int(row.get("metric")),
                        nexthop_ip=gw if gw and gw != "0.0.0.0" else None,  # noqa: S104  # nosec B104
                        nexthop_if=str(row.get("interface") or "") or None,
                        uptime=str(row.get("uptime")) if row.get("uptime") is not None else None,
                    )
                )
        return routes

    async def get_routing_neighbors(
        self, protocol: str = "ospf", *, vdom: str | None = None
    ) -> list[RoutingNeighbor]:
        proto = protocol.lower()
        if proto == "eigrp":
            return []
        path = (
            "/api/v2/monitor/router/bgp/neighbors"
            if proto == "bgp"
            else "/api/v2/monitor/router/ospf/neighbors"
        )
        neighbors: list[RoutingNeighbor] = []
        for v in await self._resolve_vdoms(vdom):
            try:
                rows = await self._get(path, params=self._vdom_params(v))
            except NetcomplyError as exc:
                if exc.http_status == 502 and "404" in exc.message:
                    continue
                raise
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                neighbor_id = (
                    row.get("neighbor_ip")
                    or row.get("remote_ip")
                    or row.get("neighbor_id")
                    or row.get("ip_addr")
                    or ""
                )
                if not neighbor_id:
                    continue
                neighbors.append(
                    RoutingNeighbor(
                        protocol=proto,
                        neighbor=str(neighbor_id),
                        state=str(row.get("state") or "") or None,
                        interface=str(row.get("interface") or "") or None,
                        up_down=str(
                            row.get("up_down") or row.get("uptime") or row.get("dead_time") or ""
                        )
                        or None,
                        prefixes_received=_to_int(
                            row.get("accepted_prefixes")
                            if row.get("accepted_prefixes") is not None
                            else row.get("received_prefixes")
                        ),
                    )
                )
        return neighbors

    async def list_arp(
        self, ip_address: str | None = None, *, vdom: str | None = None
    ) -> list[ArpEntry]:
        entries: list[ArpEntry] = []
        for v in await self._resolve_vdoms(vdom):
            params = self._vdom_params(v)
            rows: Any = None
            for path in ("/api/v2/monitor/network/arp", "/api/v2/monitor/system/arp"):
                try:
                    rows = await self._get(path, params=params)
                    break
                except NetcomplyError as exc:
                    if exc.http_status == 502 and "404" in exc.message:
                        continue
                    raise
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                ip = str(row.get("ip") or "").strip()
                mac = str(row.get("mac") or "").strip()
                if not ip or not mac:
                    continue
                if ip_address and ip != ip_address:
                    continue
                age_raw = _to_int(row.get("age"))
                entries.append(
                    ArpEntry(
                        ip_address=ip,
                        mac_address=mac,
                        age_minutes=(age_raw // 60) if age_raw is not None else None,
                        interface=str(row.get("interface") or "") or None,
                    )
                )
        return entries

    async def get_logs(self, count: int = 50, severity: str | None = None) -> list[LogEntry]:
        raw: Any = None
        for path in ("/api/v2/log/memory/event/system", "/api/v2/log/disk/event/system"):
            try:
                raw = await self._get(path, params=self._vdom_params(extra={"rows": count}))
                break
            except NetcomplyError as exc:
                if exc.http_status == 502 and "404" in exc.message:
                    continue
                raise
        rows = (
            raw.get("results", [])
            if isinstance(raw, dict)
            else (raw if isinstance(raw, list) else [])
        )
        entries: list[LogEntry] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            sev = str(row.get("level") or "")
            if severity and severity.lower() not in sev.lower():
                continue
            ts = f"{row.get('date', '')} {row.get('time', '')}".strip() or str(
                row.get("timestamp") or ""
            )
            msg = str(row.get("msg") or row.get("logdesc") or "")
            entries.append(
                LogEntry(
                    timestamp=ts,
                    facility=str(row.get("type") or row.get("subtype") or "event") or None,
                    severity=sev or None,
                    mnemonic=str(row.get("logid") or "") or None,
                    message=redact_text(msg)[:400],
                )
            )
            if len(entries) >= count:
                break
        return entries

    async def get_ha_status(self) -> dict[str, Any]:
        ha_cfg: dict[str, Any] = {}
        with contextlib.suppress(NetcomplyError):
            res = await self._get("/api/v2/cmdb/system/ha")
            if isinstance(res, dict):
                ha_cfg = res

        mode = str(ha_cfg.get("mode") or "standalone")
        group_name = str(ha_cfg.get("group-name") or ha_cfg.get("group_name") or "")

        peers: list[dict[str, Any]] = []
        with contextlib.suppress(NetcomplyError):
            peer_res = await self._get("/api/v2/monitor/system/ha-peer")
            if isinstance(peer_res, list):
                peers = [p for p in peer_res if isinstance(p, dict)]

        checksums: list[dict[str, Any]] = []
        with contextlib.suppress(NetcomplyError):
            cs_res = await self._get("/api/v2/monitor/system/ha-checksums")
            if isinstance(cs_res, list):
                checksums = [c for c in cs_res if isinstance(c, dict)]

        members: list[dict[str, Any]] = []
        seen_serials: set[str] = set()
        for idx, peer in enumerate(peers):
            serial = str(peer.get("serial_no") or peer.get("serial") or "")
            if serial:
                seen_serials.add(serial)
            members.append(
                {
                    "hostname": str(peer.get("hostname") or f"node-{idx + 1}"),
                    "serial": serial,
                    "role": "primary" if peer.get("master") or peer.get("primary") else "secondary",
                    "priority": _to_int(peer.get("priority")),
                    "state": "healthy" if not peer.get("link_failed") else "link_failed",
                    "link_failed": bool(peer.get("link_failed", False)),
                }
            )
        if not members and checksums:
            for idx, cs in enumerate(checksums):
                members.append(
                    {
                        "hostname": str(cs.get("hostname") or f"node-{idx + 1}"),
                        "serial": str(cs.get("serial_no") or cs.get("serial") or ""),
                        "role": "primary" if cs.get("is_manage_master") else "secondary",
                        "priority": None,
                        "state": "online",
                        "link_failed": False,
                    }
                )

        if mode == "standalone" and len(members) <= 1:
            sync_status = "standalone"
        else:
            root_checksums = {
                (
                    cs.get("checksum", {}).get("all")
                    if isinstance(cs.get("checksum"), dict)
                    else cs.get("checksum")
                )
                for cs in checksums
                if cs.get("checksum") is not None
            }
            link_issue = any(m.get("link_failed") for m in members)
            if link_issue or len(root_checksums) > 1:
                sync_status = "out-of-sync"
            else:
                sync_status = "in-sync"

        return {
            "mode": mode,
            "group_name": group_name,
            "sync_status": sync_status,
            "members": members,
        }

    async def get_firewall_sessions(
        self,
        *,
        src_ip: str | None = None,
        dst_ip: str | None = None,
        dst_port: int | None = None,
        protocol: str | None = None,
        limit: int = 50,
        vdom: str | None = None,
    ) -> list[dict[str, Any]]:
        sessions: list[dict[str, Any]] = []
        want_proto = protocol.lower() if protocol else None
        for v in await self._resolve_vdoms(vdom):
            raw = await self._get(
                "/api/v2/monitor/firewall/session",
                params=self._vdom_params(v, {"count": limit}),
            )
            if isinstance(raw, dict):
                details = raw.get("details")
                if isinstance(details, dict):
                    rows = list(details.values())
                elif isinstance(details, list):
                    rows = details
                else:
                    rows = []
            elif isinstance(raw, list):
                rows = raw
            else:
                rows = []

            for r in rows:
                if not isinstance(r, dict):
                    continue
                proto_raw = r.get("proto")
                proto_str = (
                    _PROTO_NAMES.get(int(proto_raw), str(proto_raw))
                    if isinstance(proto_raw, int)
                    or (isinstance(proto_raw, str) and proto_raw.isdigit())
                    else str(proto_raw or "").lower()
                )
                sip = str(r.get("src") or r.get("srcip") or "")
                dip = str(r.get("dst") or r.get("dstip") or "")
                dport = _to_int(r.get("dport"))
                if src_ip and sip != src_ip:
                    continue
                if dst_ip and dip != dst_ip:
                    continue
                if dst_port is not None and dport != dst_port:
                    continue
                if want_proto and proto_str != want_proto:
                    continue
                sessions.append(
                    {
                        "src_ip": sip,
                        "src_port": _to_int(r.get("sport")),
                        "dst_ip": dip,
                        "dst_port": dport,
                        "protocol": proto_str,
                        "proto_state": str(r.get("proto_state") or ""),
                        "policy_id": _to_int(r.get("policyid")),
                        "src_interface": str(r.get("sintf") or r.get("srcintf") or ""),
                        "dst_interface": str(r.get("dintf") or r.get("dstintf") or ""),
                        "duration_seconds": _to_int(r.get("duration")),
                        "bytes": _to_int(r.get("bytes")),
                        "packets": _to_int(r.get("packets")),
                        "nat_ip": str(r.get("nsrc") or r.get("nat") or "") or None,
                        "vdom": str(r.get("vdom") or v or "root"),
                    }
                )
                if len(sessions) >= limit:
                    return sessions
        return sessions

    async def lookup_firewall_policy(
        self,
        *,
        src_ip: str,
        dst_ip: str,
        dst_port: int | None = None,
        protocol: str = "tcp",
        src_interface: str = "",
        vdom: str | None = None,
    ) -> dict[str, Any]:
        proto_num = _PROTO_NUMS.get(protocol.lower(), protocol)
        query: dict[str, Any] = {
            "sourceip": src_ip,
            "destip": dst_ip,
            "protocol": proto_num,
        }
        if src_interface:
            query["srcintf"] = src_interface
        if dst_port is not None:
            query["destport"] = dst_port

        raw = await self._get(
            "/api/v2/monitor/firewall/policy-lookup",
            params=self._vdom_params(vdom, query),
        )
        res = raw if isinstance(raw, dict) else {}
        pid = _to_int(
            res.get("policy_id") if res.get("policy_id") is not None else res.get("policyid")
        )
        action = str(res.get("action") or ("accept" if pid and pid > 0 else "deny"))
        return {
            "matched": bool(pid is not None and pid > 0),
            "policy_id": pid,
            "policy_name": str(res.get("policy_name") or res.get("name") or ""),
            "action": action,
            "src_ip": src_ip,
            "dst_ip": dst_ip,
            "dst_port": dst_port,
            "protocol": protocol.lower(),
            "src_interface": str(res.get("srcintf") or src_interface or ""),
            "dst_interface": str(res.get("dstintf") or ""),
            "vdom": self._effective_vdom(vdom) or "root",
        }

    async def get_ipsec_tunnels(self, *, vdom: str | None = None) -> list[dict[str, Any]]:
        tunnels: list[dict[str, Any]] = []
        for v in await self._resolve_vdoms(vdom):
            rows = await self._get("/api/v2/monitor/vpn/ipsec", params=self._vdom_params(v))
            if not isinstance(rows, list):
                continue
            for p1 in rows:
                if not isinstance(p1, dict):
                    continue
                p1_name = str(p1.get("name") or "")
                rgwy = str(p1.get("rgwy") or "")
                proxyids = p1.get("proxyid") or []
                if isinstance(proxyids, list) and proxyids:
                    for p2 in proxyids:
                        if not isinstance(p2, dict):
                            continue
                        tunnels.append(
                            {
                                "name": str(p2.get("p2name") or p1_name),
                                "phase1_name": p1_name,
                                "remote_gateway": rgwy,
                                "status": str(p2.get("status") or "down").lower(),
                                "incoming_bytes": _to_int(
                                    p2.get("incoming_bytes")
                                    if p2.get("incoming_bytes") is not None
                                    else p1.get("incoming_bytes")
                                )
                                or 0,
                                "outgoing_bytes": _to_int(
                                    p2.get("outgoing_bytes")
                                    if p2.get("outgoing_bytes") is not None
                                    else p1.get("outgoing_bytes")
                                )
                                or 0,
                                "proxy_src": str(p2.get("proxy_src") or ""),
                                "proxy_dst": str(p2.get("proxy_dst") or ""),
                                "vdom": v or "root",
                            }
                        )
                else:
                    tunnels.append(
                        {
                            "name": p1_name,
                            "phase1_name": p1_name,
                            "remote_gateway": rgwy,
                            "status": str(p1.get("status") or "down").lower(),
                            "incoming_bytes": _to_int(p1.get("incoming_bytes")) or 0,
                            "outgoing_bytes": _to_int(p1.get("outgoing_bytes")) or 0,
                            "proxy_src": "",
                            "proxy_dst": "",
                            "vdom": v or "root",
                        }
                    )
        return tunnels

    async def get_vips(self, *, vdom: str | None = None) -> list[dict[str, Any]]:
        vips: list[dict[str, Any]] = []
        for v in await self._resolve_vdoms(vdom):
            rows = await self._get("/api/v2/cmdb/firewall/vip", params=self._vdom_params(v))
            if not isinstance(rows, list):
                continue
            for r in rows:
                if not isinstance(r, dict):
                    continue
                mapped = r.get("mappedip")
                if isinstance(mapped, list):
                    mapped_str = ", ".join(
                        str(m.get("range") if isinstance(m, dict) else m) for m in mapped if m
                    )
                else:
                    mapped_str = str(mapped or "")
                vips.append(
                    {
                        "name": str(r.get("name") or ""),
                        "extip": str(r.get("extip") or ""),
                        "mappedip": mapped_str,
                        "extintf": str(r.get("extintf") or ""),
                        "portforward": str(r.get("portforward") or "disable"),
                        "extport": str(r.get("extport") or ""),
                        "mappedport": str(r.get("mappedport") or ""),
                        "protocol": str(r.get("protocol") or ""),
                        "comment": str(r.get("comment") or ""),
                        "vdom": v or "root",
                    }
                )
        return vips

    async def get_firewall_services(self, *, vdom: str | None = None) -> list[dict[str, Any]]:
        services: list[dict[str, Any]] = []
        for v in await self._resolve_vdoms(vdom):
            rows = await self._get(
                "/api/v2/cmdb/firewall.service/custom", params=self._vdom_params(v)
            )
            if not isinstance(rows, list):
                continue
            for r in rows:
                if not isinstance(r, dict):
                    continue
                services.append(
                    {
                        "name": str(r.get("name") or ""),
                        "category": str(r.get("category") or ""),
                        "protocol": str(r.get("protocol") or ""),
                        "tcp_portrange": str(r.get("tcp-portrange") or ""),
                        "udp_portrange": str(r.get("udp-portrange") or ""),
                        "comment": str(r.get("comment") or ""),
                        "vdom": v or "root",
                    }
                )
        return services

    # ---------------------------------------------------------------- writes/config

    async def get_config(self, config_type: str = "running") -> str:
        """Full config download (FortiOS backup endpoint returns text)."""
        assert self._client is not None
        effective = self._effective_vdom()
        params: dict[str, Any] = (
            {"scope": "vdom", "vdom": effective}
            if effective and effective != "*"
            else {"scope": "global"}
        )
        response = await self._client.request(
            "GET", "/api/v2/monitor/system/config/backup", params=params
        )
        if response.status_code == 401:
            raise AuthenticationFailedError("Authentication failed for the selected device.")
        if response.status_code >= 400:
            raise NetcomplyError(
                f"FortiOS config backup failed (HTTP {response.status_code}).",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )
        return response.text

    async def get_firewall_policies(self, *, vdom: str | None = None) -> list[dict[str, Any]]:
        vdoms = await self._resolve_vdoms(vdom)

        def names(field: Any) -> list[str]:
            return [e.get("name", "") for e in (field or []) if isinstance(e, dict)]

        policies: list[dict[str, Any]] = []
        for v in vdoms:
            rows = await self._get("/api/v2/cmdb/firewall/policy", params=self._vdom_params(v))
            for row in rows or []:
                item: dict[str, Any] = {
                    "policy_id": row.get("policyid"),
                    "name": row.get("name") or "",
                    "status": row.get("status") or "",
                    "action": row.get("action") or "",
                    "src_interfaces": names(row.get("srcintf")),
                    "dst_interfaces": names(row.get("dstintf")),
                    "src_addresses": names(row.get("srcaddr")),
                    "dst_addresses": names(row.get("dstaddr")),
                    "services": names(row.get("service")),
                    "schedule": row.get("schedule") or "",
                    "nat": row.get("nat") or "",
                    "log_traffic": row.get("logtraffic") or "",
                    # UTM/security profiles — always present (empty = not
                    # attached) so "which policies lack profile X" is
                    # answerable from the normalized model.
                    "utm_status": row.get("utm-status") or "",
                    "av_profile": row.get("av-profile") or "",
                    "ips_sensor": row.get("ips-sensor") or "",
                    "webfilter_profile": row.get("webfilter-profile") or "",
                    "application_list": row.get("application-list") or "",
                    "ssl_ssh_profile": row.get("ssl-ssh-profile") or "",
                }
                if v is not None:
                    item["vdom"] = v
                policies.append(item)
        return policies

    async def shutdown_interface(self, name: str) -> None:
        await self._set_interface_fields(name, {"status": "down"})

    async def no_shutdown_interface(self, name: str) -> None:
        await self._set_interface_fields(name, {"status": "up"})

    async def set_interface_description(self, name: str, description: str) -> None:
        await self._set_interface_fields(name, {"description": description})

    async def _set_interface_fields(self, name: str, fields: dict[str, Any]) -> None:
        # CMDB PUT merges the delta into the interface object.
        await self._request(
            "PUT",
            f"/api/v2/cmdb/system/interface/{quote(name, safe='')}",
            json=fields,
            params=self._write_vdom_params(),
        )

    async def create_address(self, name: str, subnet: str, comment: str | None = None) -> None:
        """Create a firewall address object (type ipmask). `subnet` is CIDR."""
        network = ipaddress.ip_network(subnet, strict=False)
        body: dict[str, Any] = {
            "name": name,
            "type": "ipmask",
            "subnet": f"{network.network_address} {network.netmask}",
        }
        if comment:
            body["comment"] = comment
        await self._request(
            "POST",
            "/api/v2/cmdb/firewall/address",
            json=body,
            params=self._write_vdom_params(),
        )

    async def delete_address(self, name: str) -> None:
        await self._request(
            "DELETE",
            f"/api/v2/cmdb/firewall/address/{quote(name, safe='')}",
            params=self._write_vdom_params(),
        )

    async def get_address(self, name: str) -> dict[str, Any] | None:
        try:
            results = await self._get(
                f"/api/v2/cmdb/firewall/address/{quote(name, safe='')}",
                params=self._vdom_params(),
            )
        except NetcomplyError as exc:
            if exc.http_status == 502 and "404" in exc.message:
                return None
            raise
        if isinstance(results, list) and results:
            return results[0]
        return results if isinstance(results, dict) and results else None

    async def create_address_group(
        self, name: str, members: list[str], comment: str | None = None
    ) -> None:
        body: dict[str, Any] = {
            "name": name,
            "member": [{"name": m} for m in members],
        }
        if comment:
            body["comment"] = comment
        await self._request(
            "POST",
            "/api/v2/cmdb/firewall/addrgrp",
            json=body,
            params=self._write_vdom_params(),
        )

    async def delete_address_group(self, name: str) -> None:
        await self._request(
            "DELETE",
            f"/api/v2/cmdb/firewall/addrgrp/{quote(name, safe='')}",
            params=self._write_vdom_params(),
        )

    async def get_address_group(self, name: str) -> dict[str, Any] | None:
        try:
            results = await self._get(
                f"/api/v2/cmdb/firewall/addrgrp/{quote(name, safe='')}",
                params=self._vdom_params(),
            )
        except NetcomplyError as exc:
            if exc.http_status == 502 and "404" in exc.message:
                return None
            raise
        if isinstance(results, list) and results:
            return results[0]
        return results if isinstance(results, dict) and results else None

    # ------------------------------------------------- firewall policy writes

    @staticmethod
    def _policy_core(policy: dict[str, Any]) -> dict[str, Any]:
        """The fields that define a policy's behavior (name-keyed compare)."""
        return {
            "action": policy.get("action"),
            "src_interfaces": sorted(policy.get("src_interfaces", [])),
            "dst_interfaces": sorted(policy.get("dst_interfaces", [])),
            "src_addresses": sorted(policy.get("src_addresses", [])),
            "dst_addresses": sorted(policy.get("dst_addresses", [])),
            "services": sorted(policy.get("services", [])),
        }

    async def find_policies_by_name(self, name: str) -> list[dict[str, Any]]:
        return [p for p in await self.get_firewall_policies() if p.get("name") == name]

    async def get_policy_by_id(self, policy_id: int) -> dict[str, Any] | None:
        for p in await self.get_firewall_policies():
            if p.get("policy_id") == policy_id:
                return p
        return None

    async def create_firewall_policy(self, params: dict[str, Any]) -> int:
        """Create a policy. FortiOS appends CMDB-created policies at the END of
        the rule list (before the implicit deny) — they cannot shadow existing
        rules until an operator reorders them. Returns the new policyid."""

        def objects(names: list[str]) -> list[dict[str, str]]:
            return [{"name": n} for n in names]

        body = {
            "name": params["name"],
            "status": params.get("status", "disable"),
            "action": params["action"],
            "srcintf": objects(params["src_interfaces"]),
            "dstintf": objects(params["dst_interfaces"]),
            "srcaddr": objects(params["src_addresses"]),
            "dstaddr": objects(params["dst_addresses"]),
            "service": objects(params["services"]),
            "schedule": params.get("schedule", "always"),
            "nat": "enable" if params.get("nat") else "disable",
            "logtraffic": params.get("log_traffic", "disable"),
        }
        if params.get("comment"):
            body["comments"] = params["comment"]
        await self._request(
            "POST",
            "/api/v2/cmdb/firewall/policy",
            json=body,
            params=self._write_vdom_params(),
        )
        # policyid is assigned by the device; read it back via the name.
        created = await self.find_policies_by_name(params["name"])
        if not created:
            raise ParsingFailedError("Firewall policy not present after create.")
        return int(created[-1]["policy_id"])

    async def delete_firewall_policy(self, policy_id: int) -> None:
        await self._request(
            "DELETE",
            f"/api/v2/cmdb/firewall/policy/{policy_id}",
            params=self._write_vdom_params(),
        )

    async def set_firewall_policy_status(self, policy_id: int, enabled: bool) -> None:
        await self._request(
            "PUT",
            f"/api/v2/cmdb/firewall/policy/{policy_id}",
            json={"status": "enable" if enabled else "disable"},
            params=self._write_vdom_params(),
        )

    async def find_interface_by_ip(self, ip: str) -> str | None:
        """Name of the interface holding this management IP (mgmt-plane guard)."""
        rows = await self._get("/api/v2/cmdb/system/interface", params=self._vdom_params())
        for row in rows or []:
            if str(row.get("ip", "")).split()[0] == ip:
                return row.get("name")
        return None

    # ---------------------------------------------------------------- http

    async def _get_monitor_interfaces(
        self, *, vdom: str | None = None
    ) -> dict[str, dict[str, Any]]:
        try:
            rows = await self._get(
                "/api/v2/monitor/system/interface", params=self._vdom_params(vdom)
            )
        except NetcomplyError:
            return {}
        out: dict[str, dict[str, Any]] = {}
        # FortiOS 7.2 returns a dict keyed by name; some versions return a list.
        if isinstance(rows, dict):
            entries = list(rows.values())
        elif isinstance(rows, list):
            entries = rows
        else:
            return out
        for row in entries:
            name = row.get("name") or row.get("id")
            if name:
                out[name] = row
        return out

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
    ) -> tuple[Any, dict]:
        assert self._client is not None
        try:
            response = await self._client.request(method, path, json=json, params=params)
        except httpx.ConnectError as exc:
            raise DeviceUnreachableError("The device is unreachable.") from exc
        except httpx.TimeoutException as exc:
            raise CommandTimeoutError("The device did not respond in time.") from exc
        if response.status_code == 401:
            if self._session_auth and not _retried and self._credentials is not None:
                # GUI sessions expire; re-login once and retry.
                await self._session_login(*self._credentials)
                return await self._request_envelope(
                    method, path, json=json, params=params, _retried=True
                )
            raise AuthenticationFailedError(
                "Authentication failed for the selected device.",
                details={"hint": "FortiOS REST: username 'token' uses password as API token."},
            )
        if response.status_code >= 400:
            raise NetcomplyError(
                f"FortiOS API rejected the request (HTTP {response.status_code} for {path}).",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise ParsingFailedError("FortiOS returned a non-JSON response.") from exc
        if not isinstance(payload, dict):
            return payload, {}
        if payload.get("status") not in (None, "success", 0, "0"):
            raise NetcomplyError(
                f"FortiOS API error: {payload.get('status')}.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )
        return payload.get("results", payload), payload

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
