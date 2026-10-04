"""FortiOS (FortiGate) driver over the REST API (DEVICE_DRIVERS.md §25).

Read-only in v0.2: facts, interfaces, VLANs, LLDP neighbors. The REST monitor
API returns structured JSON, so parsing is deterministic — no CLI scraping.

Transport/auth:
- HTTPS on the device's configured port (443 by default).
- Credential profile username "token" → Bearer API token in `password`.
- Otherwise HTTP Basic is tried first, then GUI session login
  (POST /logincheck + session cookie + X-CSRFTOKEN) — FortiOS disables REST
  basic auth for many local admin accounts, while GUI login still works.
- FortiGates commonly run self-signed certificates; TLS verification is off
  by default and cert pinning is a documented follow-up. SSH TOFU does not
  apply (get_host_key returns None).

Response-shape notes, validated against a FortiGate-1800F on FortiOS 7.2:
- Every response envelope (even errors) carries serial/version/build.
- /api/v2/monitor/system/interface returns a dict keyed by interface name.
- LLDP neighbors live at /api/v2/monitor/network/lldp/neighbors (7.2) —
  /api/v2/monitor/lldp/neighbors is 7.4+; both are tried.
"""

from __future__ import annotations

import asyncio
import base64
from typing import Any
from urllib.parse import quote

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
from app.devices.base.models import DeviceFacts, HostKeyInfo, InterfaceState, Neighbor, Vlan

_DUPLEX = {0: "half", 1: "full"}


class FortiOSDriver:
    platform = "fortios"

    SUPPORTED = {
        "device.get_facts",
        "interface.list",
        "interface.get",
        "neighbor.list",
        "vlan.list",
        "firewall.policy.list",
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

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._client: httpx.AsyncClient | None = None
        self._session_auth = False
        self._credentials: tuple[str, str] | None = None
        self._transport = transport  # tests inject httpx.MockTransport here
        self._target: ConnectionTarget | None = None

    def supported_capabilities(self) -> set[str]:
        return set(self.SUPPORTED)

    async def open(self, target: ConnectionTarget, secret: Any) -> None:
        self._target = target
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
        self._client = httpx.AsyncClient(
            base_url=f"https://{target.host}:{target.port}",
            # Self-signed certs are the FortiGate norm; cert pinning is a
            # documented follow-up (DEVICE_DRIVERS.md §25).
            verify=False,  # noqa: S501  # nosec B501
            headers=headers,
            timeout=30.0,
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
        """TLS pinning via the existing TOFU policy (SECURITY.md §10.1):
        the peer certificate's SHA-256 fingerprint enrolls/verifies exactly
        like an SSH host key. The HTTP session itself stays verify=False
        (self-signed is the FortiGate norm) — trust comes from the pinned
        fingerprint, not the PKI."""
        import hashlib
        import ssl

        if self._target is None:
            return None
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        try:
            _reader, writer = await asyncio.open_connection(
                self._target.host, self._target.port, ssl=ctx
            )
            cert = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
            writer.close()
            await writer.wait_closed()
        except Exception:
            return None  # no cert, no pin — the caller treats None as unknown
        if cert is None:
            return None
        return HostKeyInfo(
            key_type="tls-x509",
            fingerprint="SHA256:" + base64.b64encode(hashlib.sha256(cert).digest()).decode(),
        )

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

    async def list_interfaces(self, filters: dict[str, Any] | None = None) -> list[InterfaceState]:
        # CMDB carries admin state/description/VLAN binding; the monitor table
        # (dict keyed by name) carries link state and speed.
        cmdb = await self._get("/api/v2/cmdb/system/interface")
        monitor_rows = await self._get_monitor_interfaces()
        out: list[InterfaceState] = []
        for row in cmdb:
            name = row.get("name", "")
            if not name:
                continue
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

    # ---------------------------------------------------------------- reads

    async def get_config(self, config_type: str = "running") -> str:
        """Full config download (FortiOS backup endpoint returns text)."""
        assert self._client is not None
        response = await self._client.request(
            "GET", "/api/v2/monitor/system/config/backup", params={"scope": "global"}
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

    async def get_firewall_policies(self) -> list[dict[str, Any]]:
        rows = await self._get("/api/v2/cmdb/firewall/policy")

        def names(field: Any) -> list[str]:
            return [e.get("name", "") for e in (field or []) if isinstance(e, dict)]

        policies: list[dict[str, Any]] = []
        for row in rows or []:
            policies.append(
                {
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
            )
        return policies

    # ---------------------------------------------------------------- writes

    async def shutdown_interface(self, name: str) -> None:
        await self._set_interface_fields(name, {"status": "down"})

    async def no_shutdown_interface(self, name: str) -> None:
        await self._set_interface_fields(name, {"status": "up"})

    async def set_interface_description(self, name: str, description: str) -> None:
        await self._set_interface_fields(name, {"description": description})

    async def _set_interface_fields(self, name: str, fields: dict[str, Any]) -> None:
        # CMDB PUT merges the delta into the interface object.
        await self._request(
            "PUT", f"/api/v2/cmdb/system/interface/{quote(name, safe='')}", json=fields
        )

    async def create_address(self, name: str, subnet: str, comment: str | None = None) -> None:
        """Create a firewall address object (type ipmask). `subnet` is CIDR."""
        import ipaddress

        network = ipaddress.ip_network(subnet, strict=False)
        body: dict[str, Any] = {
            "name": name,
            "type": "ipmask",
            "subnet": f"{network.network_address} {network.netmask}",
        }
        if comment:
            body["comment"] = comment
        await self._request("POST", "/api/v2/cmdb/firewall/address", json=body)

    async def delete_address(self, name: str) -> None:
        await self._request("DELETE", f"/api/v2/cmdb/firewall/address/{quote(name, safe='')}")

    async def get_address(self, name: str) -> dict[str, Any] | None:
        try:
            results = await self._get(f"/api/v2/cmdb/firewall/address/{quote(name, safe='')}")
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
        await self._request("POST", "/api/v2/cmdb/firewall/addrgrp", json=body)

    async def delete_address_group(self, name: str) -> None:
        await self._request("DELETE", f"/api/v2/cmdb/firewall/addrgrp/{quote(name, safe='')}")

    async def get_address_group(self, name: str) -> dict[str, Any] | None:
        try:
            results = await self._get(f"/api/v2/cmdb/firewall/addrgrp/{quote(name, safe='')}")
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
        await self._request("POST", "/api/v2/cmdb/firewall/policy", json=body)
        # policyid is assigned by the device; read it back via the name.
        created = await self.find_policies_by_name(params["name"])
        if not created:
            raise ParsingFailedError("Firewall policy not present after create.")
        return int(created[-1]["policy_id"])

    async def delete_firewall_policy(self, policy_id: int) -> None:
        await self._request("DELETE", f"/api/v2/cmdb/firewall/policy/{policy_id}")

    async def set_firewall_policy_status(self, policy_id: int, enabled: bool) -> None:
        await self._request(
            "PUT",
            f"/api/v2/cmdb/firewall/policy/{policy_id}",
            json={"status": "enable" if enabled else "disable"},
        )

    async def find_interface_by_ip(self, ip: str) -> str | None:
        """Name of the interface holding this management IP (mgmt-plane guard)."""
        rows = await self._get("/api/v2/cmdb/system/interface")
        for row in rows:
            if str(row.get("ip", "")).split()[0] == ip:
                return row.get("name")
        return None

    # ---------------------------------------------------------------- http

    async def _get_monitor_interfaces(self) -> dict[str, dict[str, Any]]:
        try:
            rows = await self._get("/api/v2/monitor/system/interface")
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

    async def _get(self, path: str) -> Any:
        results, _ = await self._request_envelope("GET", path)
        return results

    async def _request(self, method: str, path: str, json: dict[str, Any] | None = None) -> None:
        await self._request_envelope(method, path, json=json)

    async def _request_envelope(
        self, method: str, path: str, json: dict[str, Any] | None = None, *, _retried: bool = False
    ) -> tuple[Any, dict]:
        assert self._client is not None
        try:
            response = await self._client.request(method, path, json=json)
        except httpx.ConnectError as exc:
            raise DeviceUnreachableError("The device is unreachable.") from exc
        except httpx.TimeoutException as exc:
            raise CommandTimeoutError("The device did not respond in time.") from exc
        if response.status_code == 401:
            if self._session_auth and not _retried and self._credentials is not None:
                # GUI sessions expire; re-login once and retry.
                await self._session_login(*self._credentials)
                return await self._request_envelope(method, path, json=json, _retried=True)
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
