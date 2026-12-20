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
    vdom: str | None = None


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

    async def get_power_state(self) -> str: ...

    # FortiOS REST driver (device-scope address objects).
    async def get_address(self, name: str) -> dict[str, Any] | None: ...

    async def get_address_group(self, name: str) -> dict[str, Any] | None: ...


class DriverRegistry:
    """Maps (vendor, platform, transport) to a driver factory. No guessing on
    miss; a bare (vendor, platform) registration is the SSH-era default and
    acts as the fallback for any transport without a specific driver."""

    def __init__(self) -> None:
        self._factories: dict[tuple[str, str, str], type] = {}

    def register(
        self, vendor: str, platform: str, driver_cls: type, transport: str = "ssh"
    ) -> None:
        self._factories[(vendor.lower(), platform.lower(), transport.lower())] = driver_cls

    def create(self, device: Device) -> DeviceDriver:
        vendor, platform = device.vendor.lower(), device.platform.lower()
        transport = (getattr(device, "transport_type", None) or "ssh").lower()
        driver_cls = self._factories.get((vendor, platform, transport)) or self._factories.get(
            (vendor, platform, "ssh")
        )
        if driver_cls is None:
            from app.core.errors import ErrorCode, NetcomplyError

            raise NetcomplyError(
                f"No driver registered for {device.vendor}/{device.platform} over {transport}.",
                code=ErrorCode.UNSUPPORTED_CAPABILITY,
                http_status=422,
                details={"vendor": vendor, "platform": platform, "transport": transport},
            )
        return driver_cls()


registry = DriverRegistry()
