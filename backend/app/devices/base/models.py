"""Normalized network models (ARCHITECTURE.md §8, DEVICE_DRIVERS.md §8).

Core application layers consume these models; raw vendor text never crosses
the driver boundary.
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class DeviceFacts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hostname: str
    vendor: str
    platform: str
    model: str | None = None
    serial_number: str | None = None
    os_version: str | None = None
    uptime_seconds: int | None = None


class HostKeyInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key_type: str
    fingerprint: str  # e.g. "SHA256:..."


class InterfaceState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    short_name: str
    description: str | None = None
    admin_status: str  # up | down
    oper_status: str  # up | down | notconnect ...
    mode: str | None = None  # access | trunk | routed
    access_vlan: int | None = None
    native_vlan: int | None = None
    speed_mbps: int | None = None
    duplex: str | None = None
    is_port_channel_member: bool = False
    port_channel: str | None = None
    is_uplink: bool = False
    input_errors: int | None = None
    output_errors: int | None = None
    crc_errors: int | None = None


class InterfaceErrors(BaseModel):
    """Per-interface error counters (interface.errors capability)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    short_name: str
    description: str | None = None
    admin_status: str
    oper_status: str
    input_errors: int = 0
    output_errors: int = 0
    crc_errors: int = 0

    @property
    def total_errors(self) -> int:
        return self.input_errors + self.output_errors + self.crc_errors
