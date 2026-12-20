"""HPE ProLiant iLO driver over the Redfish HTTPS API (DEVICE_DRIVERS.md §25i).

Reads system facts, NICs, and server health (power state, power supplies,
temperatures) from the iLO Redfish service. Writes are limited to graceful
power on/off with polling verification and the standard approval, pre-check,
lock, and audit flow. Restart is not supported (no reliable rollback).
"""

from __future__ import annotations

import asyncio
import ssl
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
)
from app.core.security import redact_text
from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import (
    DeviceFacts,
    HostKeyInfo,
    InterfaceState,
    ServerHealth,
)
from app.devices.base.tls import get_tls_host_key

_SYSTEM_COLLECTION = "/redfish/v1/Systems/"
_MANAGER_COLLECTION = "/redfish/v1/Managers/"
_CHASSIS_COLLECTION = "/redfish/v1/Chassis/"


def _status_field(payload: dict[str, Any], key: str = "Health") -> str | None:
    status = payload.get("Status")
    if isinstance(status, dict):
        value = status.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _int_or_none(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _float_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class HpeIloDriver:
    platform = "ilo"

    SUPPORTED = {
        "device.get_facts",
        "interface.list",
        "interface.get",
        "system.get_health",
        "server.power_on",
        "server.power_off",
    }

    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        power_timeout_seconds: float | None = None,
        power_poll_seconds: float | None = None,
    ) -> None:
        self._client: httpx.AsyncClient | None = None
        self._transport = transport
        self._sleep = sleep or asyncio.sleep
        self._power_timeout_override = power_timeout_seconds
        self._power_poll_override = power_poll_seconds
        self._target: ConnectionTarget | None = None
        self._system_path: str | None = None
        self._manager_path: str | None = None
        self._chassis_path: str | None = None

    def supported_capabilities(self) -> set[str]:
        return set(self.SUPPORTED)

    # ------------------------------------------------------------- lifecycle

    async def open(self, target: ConnectionTarget, secret: Any) -> None:
        settings = get_settings()
        username = getattr(secret, "username", "") or ""
        password = secret.password or ""
        if not username:
            raise AuthenticationFailedError(
                "An iLO user name is required in the credential profile."
            )
        verify: bool | str
        if settings.ilo_ca_bundle:
            verify = settings.ilo_ca_bundle
        else:
            verify = settings.ilo_verify_tls
        self._target = target
        self._client = httpx.AsyncClient(
            base_url=f"https://{target.host}:{target.port}",
            verify=verify,
            timeout=float(settings.ilo_timeout_seconds),
            auth=(username, password),
            transport=self._transport,
        )
        try:
            self._system_path, _ = await self._resolve_resource(
                f"{_SYSTEM_COLLECTION}1/", _SYSTEM_COLLECTION, "computer system"
            )
        except Exception:
            await self.close()
            raise

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def get_host_key(self) -> HostKeyInfo | None:
        """TLS pinning via TOFU policy (SECURITY.md §10.1)."""
        if self._target is None:
            return None
        return await get_tls_host_key(self._target.host, self._target.port)

    # ------------------------------------------------------------- transport

    async def _request(
        self, method: str, path: str, *, json: dict[str, Any] | None = None
    ) -> httpx.Response:
        assert self._client is not None
        try:
            response = await self._client.request(method, path, json=json)
        except httpx.TimeoutException as exc:
            raise CommandTimeoutError(f"The iLO request timed out ({method} {path}).") from exc
        except httpx.HTTPError as exc:
            cause = exc.__cause__ or exc.__context__
            if isinstance(cause, ssl.SSLError) or "certificate verify failed" in str(exc).lower():
                raise DeviceUnreachableError(
                    "iLO TLS certificate verification failed. Supply a trusted CA bundle "
                    "(NETCOMPLY_ILO_CA_BUNDLE) or use TOFU mode (NETCOMPLY_ILO_VERIFY_TLS=false)."
                ) from exc
            raise DeviceUnreachableError(
                "The iLO management interface could not be reached."
            ) from exc
        if response.status_code in (401, 403):
            raise AuthenticationFailedError(
                "Authentication failed for the iLO Redfish API. Check the credential "
                "profile and iLO user permissions."
            )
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
                message = error.get("@Message.ExtendedInfo")
                if isinstance(message, list) and message:
                    first = message[0]
                    if isinstance(first, dict) and first.get("Message"):
                        return str(first["Message"])
                if error.get("message"):
                    return str(error["message"])
        return "no details"

    def _raise_for_status(self, response: httpx.Response, action: str) -> None:
        message = redact_text(self._error_text(response))[:300]
        raise NetcomplyError(
            f"{action} was rejected by iLO (HTTP {response.status_code}): {message}",
            code=ErrorCode.COMMAND_REJECTED,
            http_status=502,
        )

    async def _fetch(
        self, path: str, *, method: str = "GET", body: dict[str, Any] | None = None,
        allow_not_found: bool = False,
    ) -> dict[str, Any] | None:
        response = await self._request(method, path, json=body)
        if response.status_code == 404 and allow_not_found:
            return None
        if response.status_code >= 400:
            self._raise_for_status(response, "The iLO Redfish request" if method == "GET"
                                   else "The iLO Redfish action")
        if response.status_code == 204 or not response.content:
            return {}
        try:
            payload = response.json()
        except ValueError as exc:
            raise ParsingFailedError("iLO returned a non-JSON response.") from exc
        if not isinstance(payload, dict):
            raise ParsingFailedError("iLO returned an unexpected response shape.")
        return payload

    async def _resolve_resource(
        self, preferred: str, collection: str, label: str
    ) -> tuple[str, dict[str, Any]]:
        payload = await self._fetch(preferred, allow_not_found=True)
        if payload is not None:
            return preferred, payload
        coll = await self._fetch(collection)
        members = coll.get("Members") if isinstance(coll, dict) else None
        links: list[str] = []
        for member in members or []:
            link = member.get("@odata.id") if isinstance(member, dict) else None
            if isinstance(link, str) and link:
                links.append(link)
        if len(links) != 1:
            raise ParsingFailedError(
                f"iLO did not return exactly one {label} resource; refusing to guess."
            )
        path = links[0] if links[0].endswith("/") else links[0] + "/"
        detail = await self._fetch(path)
        assert detail is not None
        return path, detail

    async def _system(self) -> tuple[str, dict[str, Any]]:
        assert self._system_path is not None
        payload = await self._fetch(self._system_path)
        assert payload is not None
        return self._system_path, payload

    async def _manager(self) -> dict[str, Any]:
        if self._manager_path is None:
            preferred = f"{_MANAGER_COLLECTION}1/"
            manager = await self._fetch(preferred, allow_not_found=True)
            if manager is not None:
                self._manager_path = preferred
                return manager
            self._manager_path, manager = await self._resolve_resource(
                preferred, _MANAGER_COLLECTION, "manager"
            )
            return manager
        payload = await self._fetch(self._manager_path)
        assert payload is not None
        return payload

    async def _chassis(self) -> str:
        if self._chassis_path is None:
            self._chassis_path, _ = await self._resolve_resource(
                f"{_CHASSIS_COLLECTION}1/", _CHASSIS_COLLECTION, "chassis"
            )
        return self._chassis_path

    # --------------------------------------------------------------- reads

    async def get_facts(self) -> DeviceFacts:
        assert self._target is not None
        _, system = await self._system()
        manager = await self._manager()
        model = system.get("Model")
        serial = system.get("SerialNumber")
        firmware = manager.get("FirmwareVersion")
        return DeviceFacts(
            hostname=self._target.hostname,
            vendor="hpe",
            platform="ilo",
            model=str(model).strip() if model else None,
            serial_number=str(serial).strip() if serial else None,
            os_version=str(firmware).strip() if firmware else None,
        )

    async def _interfaces(self) -> list[InterfaceState]:
        system_path, _ = await self._system()
        collection_path = f"{system_path.rstrip('/')}/EthernetInterfaces/"
        collection = await self._fetch(collection_path)
        members = collection.get("Members") if collection else None
        links: list[str] = []
        for member in members or []:
            link = member.get("@odata.id") if isinstance(member, dict) else None
            if isinstance(link, str) and link:
                links.append(link)
        out: list[InterfaceState] = []
        for link in links[:128]:
            detail = await self._fetch(link)
            if not detail:
                continue
            name = detail.get("Id") or detail.get("Name")
            if not isinstance(name, str) or not name.strip():
                continue
            name = name.strip()
            enabled = detail.get("InterfaceEnabled", True)
            state = _status_field(detail, "State")
            admin_up = bool(enabled) and str(state or "").lower() not in {
                "disabled",
                "absent",
                "unavailableoffline",
            }
            link_status = str(detail.get("LinkStatus") or "").strip().lower()
            oper_up = admin_up and link_status == "linkup"
            description = detail.get("Description")
            if not isinstance(description, str) or not description.strip():
                alt = detail.get("Name")
                description = alt if isinstance(alt, str) else None
            out.append(
                InterfaceState(
                    name=name,
                    short_name=name,
                    description=(
                        description.strip()
                        if isinstance(description, str) and description.strip()
                        else None
                    ),
                    admin_status="up" if admin_up else "down",
                    oper_status="up" if oper_up else "down",
                    speed_mbps=_int_or_none(detail.get("SpeedMbps")),
                )
            )
        return out

    async def list_interfaces(self, filters: dict[str, Any] | None = None) -> list[InterfaceState]:
        rows = await self._interfaces()
        active = filters or {}
        out = rows
        if active.get("admin_status"):
            out = [i for i in out if i.admin_status == active["admin_status"]]
        if active.get("oper_status"):
            out = [i for i in out if i.oper_status == active["oper_status"]]
        if active.get("mode"):
            out = [i for i in out if i.mode == active["mode"]]
        if active.get("name_pattern"):
            pattern = str(active["name_pattern"]).lower()
            out = [i for i in out if pattern in i.name.lower()]
        return out

    async def get_interface(self, name: str) -> InterfaceState | None:
        wanted = name.strip().casefold()
        for iface in await self._interfaces():
            if iface.name.casefold() == wanted:
                return iface
        return None

    async def get_power_state(self) -> str:
        _, system = await self._system()
        state = system.get("PowerState")
        if not isinstance(state, str) or not state.strip():
            raise ParsingFailedError("iLO system resource has no PowerState.")
        return state.strip()

    async def get_health(self) -> ServerHealth:
        _, system = await self._system()
        manager = await self._manager()
        chassis_path = await self._chassis()
        power = await self._fetch(f"{chassis_path.rstrip('/')}/Power/") or {}
        thermal = await self._fetch(f"{chassis_path.rstrip('/')}/Thermal/") or {}
        supplies: list[dict[str, Any]] = []
        for row in power.get("PowerSupplies") or []:
            if not isinstance(row, dict):
                continue
            supplies.append(
                {
                    "name": str(row.get("Name") or row.get("MemberId") or "Power supply"),
                    "health": _status_field(row),
                    "state": _status_field(row, "State"),
                    "power_output_watts": _float_or_none(row.get("PowerOutputWatts")),
                }
            )
        temperatures: list[dict[str, Any]] = []
        for row in (thermal.get("Temperatures") or [])[:50]:
            if not isinstance(row, dict):
                continue
            temperatures.append(
                {
                    "name": str(row.get("Name") or row.get("MemberId") or "Temperature"),
                    "reading_celsius": _float_or_none(row.get("ReadingCelsius")),
                    "health": _status_field(row),
                    "state": _status_field(row, "State"),
                }
            )
        power_control = power.get("PowerControl")
        consumed: float | None = None
        if isinstance(power_control, list):
            for row in power_control:
                if isinstance(row, dict) and row.get("PowerConsumedWatts") is not None:
                    consumed = _float_or_none(row.get("PowerConsumedWatts"))
                    break
        memory_summary = system.get("MemorySummary")
        processor_summary = system.get("ProcessorSummary")
        memory_health = (
            _status_field(memory_summary, "HealthRollup") or _status_field(memory_summary)
            if isinstance(memory_summary, dict)
            else None
        )
        processor_health = (
            _status_field(processor_summary, "HealthRollup") or _status_field(processor_summary)
            if isinstance(processor_summary, dict)
            else None
        )
        return ServerHealth(
            health=_status_field(system),
            power_state=str(system.get("PowerState")) if system.get("PowerState") else None,
            manufacturer=str(system.get("Manufacturer")) if system.get("Manufacturer") else None,
            model=str(system.get("Model")) if system.get("Model") else None,
            serial_number=str(system.get("SerialNumber")) if system.get("SerialNumber") else None,
            bios_version=str(system.get("BiosVersion")) if system.get("BiosVersion") else None,
            ilo_firmware_version=(
                str(manager.get("FirmwareVersion")) if manager.get("FirmwareVersion") else None
            ),
            memory_health=memory_health,
            processor_health=processor_health,
            power_consumed_watts=consumed,
            power_supplies=supplies,
            temperatures=temperatures,
        )

    # -------------------------------------------------------------- writes

    async def power_on(self) -> None:
        if (await self.get_power_state()).casefold() == "on":
            return
        await self._reset("On")
        await self._wait_for_power_state("On")

    async def power_off(self) -> None:
        if (await self.get_power_state()).casefold() == "off":
            return
        await self._reset("GracefulShutdown")
        await self._wait_for_power_state("Off")

    async def _reset(self, reset_type: str) -> None:
        system_path, system = await self._system()
        actions = system.get("Actions")
        reset = actions.get("#ComputerSystem.Reset") if isinstance(actions, dict) else None
        target = reset.get("target") if isinstance(reset, dict) else None
        if not isinstance(target, str) or not target.startswith("/redfish/v1/"):
            raise ParsingFailedError("iLO system resource does not advertise a reset action.")
        await self._fetch(target, method="POST", body={"ResetType": reset_type})

    async def _wait_for_power_state(self, desired: str) -> None:
        settings = get_settings()
        timeout = (
            self._power_timeout_override
            if self._power_timeout_override is not None
            else float(settings.ilo_power_timeout_seconds)
        )
        poll = (
            self._power_poll_override
            if self._power_poll_override is not None
            else float(settings.ilo_power_poll_seconds)
        )
        deadline = time.monotonic() + timeout
        while True:
            state = await self.get_power_state()
            if state.casefold() == desired.casefold():
                return
            if time.monotonic() >= deadline:
                raise CommandTimeoutError(
                    f"The server did not reach power state {desired} within "
                    f"{timeout:.0f} seconds."
                )
            await self._sleep(poll)
