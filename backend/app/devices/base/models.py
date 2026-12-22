"""Normalized network models (ARCHITECTURE.md §8, DEVICE_DRIVERS.md §8).

Core application layers consume these models; raw vendor text never crosses
the driver boundary.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class DeviceFacts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hostname: str
    vendor: str
    platform: str
    model: str | None = None
    serial_number: str | None = None
    os_version: str | None = None
    architecture: str | None = None
    uptime_seconds: int | None = None
    device_name: str | None = None
    mac_address: str | None = None
    hardware_version: str | None = None


class CameraHealth(BaseModel):
    """Read-only camera health summary (Hikvision ISAPI / Dahua CGI)."""

    model_config = ConfigDict(extra="forbid")

    vendor: str
    platform: str
    uptime_seconds: int | None = None
    current_time: str | None = None
    cpu_usage_percent: float | None = None
    memory_usage_percent: float | None = None
    storage_total: int = 0
    storage_problems: int = 0
    health: str | None = None


class CameraStream(BaseModel):
    """Configured camera video stream metadata (never live video)."""

    model_config = ConfigDict(extra="forbid")

    channel_id: str
    name: str | None = None
    stream_type: str | None = None
    enabled: bool | None = None
    resolution: str | None = None
    codec: str | None = None
    frame_rate: float | None = None
    bitrate_kbps: int | None = None


class CameraRecording(BaseModel):
    """Optional camera/NVR recording status metadata (never video content)."""

    model_config = ConfigDict(extra="forbid")

    available: bool = False
    supported: bool = True
    recording: bool | None = None
    tracks_total: int | None = None
    tracks_recording: int | None = None
    last_recorded_at: str | None = None
    message: str | None = None


class CameraChannel(BaseModel):
    """NVR channel metadata used for camera link discovery."""

    model_config = ConfigDict(extra="forbid")

    channel_id: str
    name: str | None = None
    source_ip: str | None = None
    source_mac: str | None = None
    enabled: bool | None = None


class CameraStorageDevice(BaseModel):
    """Camera SD card, HDD, or NAS storage summary."""

    model_config = ConfigDict(extra="forbid")

    name: str
    type: str | None = None
    status: str | None = None
    health: str | None = None
    total_bytes: int | None = None
    used_bytes: int | None = None
    free_bytes: int | None = None


class ServerHealth(BaseModel):
    """Server management health (HPE iLO Redfish)."""

    model_config = ConfigDict(extra="forbid")

    health: str | None = None
    power_state: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    serial_number: str | None = None
    bios_version: str | None = None
    ilo_firmware_version: str | None = None
    memory_health: str | None = None
    processor_health: str | None = None
    power_consumed_watts: float | None = None
    power_supplies: list[dict] = []
    temperatures: list[dict] = []


class StoragePool(BaseModel):
    """Storage pool summary (HPE MSA XML API)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    serial_number: str | None = None
    total_capacity: str | None = None
    available_capacity: str | None = None
    health: str | None = None
    status: str | None = None
    disk_count: int | None = None
    volume_count: int | None = None


class StorageVolume(BaseModel):
    """Storage volume summary (HPE MSA XML API)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    pool: str | None = None
    size: str | None = None
    health: str | None = None
    status: str | None = None


class StorageDisk(BaseModel):
    """Storage disk summary (HPE MSA XML API)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    enclosure: str | None = None
    slot: str | None = None
    model: str | None = None
    serial_number: str | None = None
    size: str | None = None
    usage: str | None = None
    health: str | None = None
    status: str | None = None


class StorageHealth(BaseModel):
    """Storage array health summary (HPE MSA XML API, read-only)."""

    model_config = ConfigDict(extra="forbid")

    system_name: str | None = None
    vendor: str = "hpe"
    platform: str = "msa"
    model: str | None = None
    serial_number: str | None = None
    health: str | None = None
    health_reason: str | None = None
    enclosure_count: int | None = None
    controllers: list[dict] = []
    enclosures: list[dict] = []
    pools: list[dict] = []
    pools_total: int = 0
    pools_degraded: int = 0
    volumes_total: int = 0
    volumes_degraded: int = 0
    disks_total: int = 0
    disks_failed: int = 0
    disks_degraded: int = 0


class HostKeyInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key_type: str
    fingerprint: str  # e.g. "SHA256:..."
    not_after: datetime | None = None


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
    mac_address: str | None = None
    mtu: int | None = None
    l2_mtu: int | None = None
    is_port_channel_member: bool = False
    port_channel: str | None = None
    is_uplink: bool = False
    # Platform-specific topology membership that blocks shutdown, for example
    # a bridge, VLAN, or bond member port on RouterOS.
    shutdown_block_reason: str | None = None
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


class Neighbor(BaseModel):
    """A discovered neighbor (CDP/LLDP)."""

    model_config = ConfigDict(extra="forbid")

    local_interface: str
    neighbor_hostname: str
    neighbor_interface: str | None = None
    neighbor_ip: str | None = None
    platform: str | None = None
    capabilities: str | None = None
    protocol: str  # cdp | lldp


class Vlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vlan_id: int
    name: str
    status: str  # active | suspended
    interfaces: list[str] = []


class MacEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mac_address: str
    vlan_id: int | None = None
    entry_type: str  # dynamic | static
    port: str | None = None


class ArpEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ip_address: str
    mac_address: str
    age_minutes: int | None = None  # None = permanent
    interface: str | None = None


class SpanningTreePort(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vlan_id: int
    interface: str
    role: str  # Desg | Root | Back | Altn
    status: str  # FWD | BLK | ...
    cost: int | None = None


class SystemResources(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cpu_5_sec_pct: int | None = None
    cpu_1_min_pct: int | None = None
    cpu_5_min_pct: int | None = None
    memory_total_bytes: int | None = None
    memory_used_bytes: int | None = None
    memory_free_bytes: int | None = None
    disk_total_bytes: int | None = None
    disk_free_bytes: int | None = None
    uptime_seconds: int | None = None
    os_version: str | None = None


class EnvironmentStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    power_supplies: list[dict[str, str]] = []
    inlet_temperature_c: int | None = None
    inlet_state: str | None = None
    hotspot_temperature_c: int | None = None
    hotspot_state: str | None = None
    sensors: list[dict] = []


class LogEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timestamp: str
    facility: str | None = None
    severity: str | None = None
    mnemonic: str | None = None
    message: str


class InventoryItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str | None = None
    pid: str | None = None
    vid: str | None = None
    serial_number: str | None = None


class StackMember(BaseModel):
    model_config = ConfigDict(extra="forbid")

    switch_number: int
    role: str
    mac_address: str | None = None
    priority: int | None = None
    state: str | None = None


class ErrDisabledInterface(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interface: str
    name: str | None = None
    reason: str  # link-flap | psecure-violation | ...


class PowerInterface(BaseModel):
    """PoE draw per port (show power inline)."""

    model_config = ConfigDict(extra="forbid")

    interface: str
    admin_status: str | None = None
    operational_status: str | None = None
    power_watts: float | None = None
    device: str | None = None
    max_watts: float | None = None


class Route(BaseModel):
    model_config = ConfigDict(extra="forbid")

    network: str
    prefix_length: int | None = None
    protocol: str | None = None
    distance: int | None = None
    metric: int | None = None
    nexthop_ip: str | None = None
    nexthop_if: str | None = None
    uptime: str | None = None
    comment: str | None = None


class RoutingNeighbor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    protocol: str  # ospf | eigrp | bgp
    neighbor: str
    state: str | None = None
    interface: str | None = None
    up_down: str | None = None
    prefixes_received: int | None = None


class DhcpBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ip_address: str
    client_id: str
    lease_expiration: str | None = None
    binding_type: str | None = None
    state: str | None = None


class RedundancyGroup(BaseModel):
    """HSRP/VRRP group state."""

    model_config = ConfigDict(extra="forbid")

    interface: str
    group: str | None = None
    protocol: str  # hsrp | vrrp
    state: str | None = None
    virtual_ip: str | None = None
    active_router: str | None = None
    standby_router: str | None = None


class InterfaceHealthRow(BaseModel):
    """One row of interface.summary: state + errors + description merged,
    sorted by total errors descending (the 'which ports look sick' view)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    short_name: str
    description: str | None = None
    admin_status: str
    oper_status: str
    mode: str | None = None
    access_vlan: int | None = None
    input_errors: int = 0
    output_errors: int = 0
    crc_errors: int = 0
    is_uplink: bool = False

    @property
    def total_errors(self) -> int:
        return self.input_errors + self.output_errors + self.crc_errors


class ClockStatus(BaseModel):
    """Device clock and timezone state (system.get_clock)."""

    model_config = ConfigDict(extra="forbid")

    time: str | None = None
    timezone: str | None = None
    utc_offset: str | None = None
    time_source: str | None = None  # NTP source or "calendar"/"none"
    ntp_synced: bool | None = None
    summer_time: str | None = None
