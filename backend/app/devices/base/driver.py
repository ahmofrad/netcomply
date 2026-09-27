"""Driver contract (DEVICE_DRIVERS.md §3-§4).

Drivers translate between normalized capabilities and vendor reality.
They never: authenticate users, decide RBAC, decide approvals, or fan out
across devices.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from app.core.enums import CapabilityResultStatus
from app.devices.base.models import DeviceFacts, HostKeyInfo
from app.models.inventory import Device


@dataclass(frozen=True)
class ConnectionTarget:
    """Everything a driver needs to build a transport. No ORM, no secrets."""

    host: str
    port: int
    platform: str
    device_id: str
    hostname: str


@dataclass
class CapabilityResult:
    capability: str
    device_id: str
    status: CapabilityResultStatus
    data: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None


class DeviceDriver(Protocol):
    platform: str

    def supported_capabilities(self) -> set[str]: ...

    async def open(self, target: ConnectionTarget, secret: Any) -> None: ...

    async def close(self) -> None: ...

    async def get_facts(self) -> DeviceFacts: ...

    async def get_host_key(self) -> HostKeyInfo | None: ...

    async def list_interfaces(self, filters: dict[str, Any] | None = None) -> list[Any]: ...

    async def get_interface(self, name: str) -> Any: ...

    async def run_show(self, command: str) -> str: ...

    async def shutdown_interface(self, name: str) -> None: ...

    async def no_shutdown_interface(self, name: str) -> None: ...

    async def set_interface_description(self, name: str, description: str) -> None: ...

    async def get_config(self, config_type: str = "running") -> str: ...

    async def get_users(self) -> list[Any]: ...

    async def get_interface_errors(self) -> list[Any]: ...

    # Wave 1+ normalized reads used by typed call sites (planning, topology).
    async def get_neighbors(self) -> list[Any]: ...

    async def list_vlans(self) -> list[Any]: ...

    async def get_config_diff(self) -> dict[str, Any]: ...

    # FortiOS REST driver (device-scope address objects).
    async def get_address(self, name: str) -> dict[str, Any] | None: ...


class DriverRegistry:
    """Maps (vendor, platform) to a driver factory. No guessing on miss."""

    def __init__(self) -> None:
        self._factories: dict[tuple[str, str], type] = {}

    def register(self, vendor: str, platform: str, driver_cls: type) -> None:
        self._factories[(vendor.lower(), platform.lower())] = driver_cls

    def create(self, device: Device) -> DeviceDriver:
        key = (device.vendor.lower(), device.platform.lower())
        try:
            return self._factories[key]()
        except KeyError as exc:
            from app.core.errors import ErrorCode, NetcomplyError

            raise NetcomplyError(
                f"No driver registered for {device.vendor}/{device.platform}.",
                code=ErrorCode.UNSUPPORTED_CAPABILITY,
                http_status=422,
                details={"vendor": device.vendor, "platform": device.platform},
            ) from exc


registry = DriverRegistry()
