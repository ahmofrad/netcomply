"""Capability registry (CAPABILITIES.md §4-§5).

Every executable network operation maps to a registered capability. The AI
may only request registered capabilities; unknown names are rejected.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.enums import RiskLevel
from app.core.errors import ErrorCode, NetcomplyError


class GetFactsParams(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InterfaceListParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    admin_status: Literal["up", "down"] | None = None
    oper_status: Literal["up", "down"] | None = None
    mode: Literal["access", "trunk", "routed"] | None = None
    vlan: int | None = Field(default=None, ge=1, le=4094)
    name_pattern: str | None = Field(default=None, max_length=64)


class InterfaceGetParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interface: str = Field(min_length=1, max_length=64)


class CliShowParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command: str = Field(min_length=1, max_length=512)


class CliDiagnosticParams(BaseModel):
    """Parameters for cli.diagnostic: a bounded batch of read-verb commands
    run over one recorded session (CAPABILITIES.md §6.10)."""

    model_config = ConfigDict(extra="forbid")

    commands: list[str] = Field(min_length=1, max_length=20)
    # Per-command output cap in characters; oversized transcripts are
    # truncated with an explicit marker rather than dropped.
    max_output_chars: int = Field(default=16384, ge=256, le=65536)


class GetConfigParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section: str | None = Field(default=None, max_length=128)


class GetUsersParams(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConfigBackupParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config_type: Literal["running"] = "running"


class InterfaceErrorsParams(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UnusedPortsParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_days: int = Field(default=30, ge=1, le=365)


class InterfaceSummaryParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Only rows with at least one error counter when true (default: all rows,
    # worst first).
    errors_only: bool = False


class SystemClockParams(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoParams(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RoutingNeighborsParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    protocol: Literal["ospf", "eigrp", "bgp"] = "ospf"


class MacListParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mac_address: str | None = Field(default=None, max_length=32)
    vlan: int | None = Field(default=None, ge=1, le=4094)
    interface: str | None = Field(default=None, max_length=64)

    @field_validator("mac_address")
    @classmethod
    def normalize_mac_address(cls, value: str | None) -> str | None:
        if value is None:
            return None
        hexadecimal = "".join(character for character in value if character not in ".:-").lower()
        if len(hexadecimal) != 12 or any(
            character not in "0123456789abcdef" for character in hexadecimal
        ):
            raise ValueError("Use a 48-bit MAC address such as 30:F6:EF:6C:A2:87.")
        return ".".join(hexadecimal[index : index + 4] for index in range(0, 12, 4))


class ArpListParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ip_address: str | None = Field(default=None, max_length=45)


class LogsParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    count: int = Field(default=50, ge=1, le=500)
    severity: str | None = None  # informational | warning | error | critical


class InterfaceShutdownParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interface: str = Field(min_length=1, max_length=64)


class InterfaceNoShutdownParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interface: str = Field(min_length=1, max_length=64)


class InterfaceSetDescriptionParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interface: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9 _\-\.\(\)#/:,]+$")


class InterfaceSetVlanParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interface: str = Field(min_length=1, max_length=64)
    vlan_id: int = Field(ge=1, le=4094)


class VlanCreateParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vlan_id: int = Field(ge=2, le=4094)  # VLAN 1 is the default; never "create" it
    name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")


class VlanDeleteParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vlan_id: int = Field(ge=2, le=4094)


class ConfigSaveParams(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DeviceReloadParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    in_minutes: int = Field(ge=1, le=1440)  # immediate reload is unsupported


class ServersParams(BaseModel):
    """Shared params for ntp/dns/syslog set_servers."""

    model_config = ConfigDict(extra="forbid")

    servers: list[str] = Field(min_length=1, max_length=8)


class SnmpCommunityParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    community: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_\-\.]+$")
    access: Literal["RO", "RW"] = "RO"


class PortSecuritySetMaxParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interface: str = Field(min_length=1, max_length=64)
    maximum: int = Field(ge=1, le=64)


class PortSecuritySetParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interface: str = Field(min_length=1, max_length=64)
    enabled: bool = True
    maximum: int | None = Field(default=None, ge=1, le=64)
    violation: Literal["shutdown", "restrict", "protect"] | None = None


class SetSpeedDuplexParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interface: str = Field(min_length=1, max_length=64)
    speed: Literal["auto", "10", "100", "1000"] | None = None
    duplex: Literal["auto", "full", "half"] | None = None


class ClearCountersParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interface: str = Field(min_length=1, max_length=64)


class SpanAddParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session: int = Field(ge=1, le=66)
    source_interfaces: list[str] = Field(min_length=1, max_length=8)
    destination_interface: str = Field(min_length=1, max_length=64)


class SpanRemoveParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session: int = Field(ge=1, le=66)


class VoiceVlanParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interface: str = Field(min_length=1, max_length=64)
    vlan_id: int | None = Field(default=None, ge=1, le=4094)  # None removes the voice VLAN


class SetModeParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interface: str = Field(min_length=1, max_length=64)
    mode: Literal["access", "trunk"]


class PortfastParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interface: str = Field(min_length=1, max_length=64)
    enabled: bool = True


class StormControlParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interface: str = Field(min_length=1, max_length=64)
    # Percent of link bandwidth, e.g. "5.00". None removes storm control.
    broadcast: str | None = Field(default=None, pattern=r"^\d{1,2}(\.\d{1,2})?$|^100(\.0{1,2})?$")


class BannerSetParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # '#' is the CLI delimiter used when applying the banner.
    text: str = Field(min_length=1, max_length=500, pattern=r"^[^#]+$")


class AclListParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=128)


class SetTrunkVlansParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interface: str = Field(min_length=1, max_length=64)
    vlans: list[int] = Field(min_length=1, max_length=256)  # exact allowed set


class DiscoveryProtoParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interface: str = Field(min_length=1, max_length=64)
    enabled: bool = True


class AddressCreateParams(BaseModel):
    """Firewall address object (FortiOS CMDB firewall/address, type ipmask)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=79, pattern=r"^[A-Za-z0-9_\-\. ]+$")
    subnet: str = Field(pattern=r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}/\d{1,2}$")
    comment: str | None = Field(default=None, max_length=255)


class AddressDeleteParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=79)


class FirewallPolicyCreateParams(BaseModel):
    """New policies land at the END of the rule list (before implicit deny)
    and are disabled unless explicitly enabled — they cannot shadow or disrupt
    existing traffic paths until an operator reorders/enables them."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=79, pattern=r"^[A-Za-z0-9_\-\. ]+$")
    src_interfaces: list[str] = Field(min_length=1, max_length=16)
    dst_interfaces: list[str] = Field(min_length=1, max_length=16)
    src_addresses: list[str] = Field(min_length=1, max_length=64)
    dst_addresses: list[str] = Field(min_length=1, max_length=64)
    services: list[str] = Field(min_length=1, max_length=64)
    action: Literal["accept", "deny"]
    status: Literal["enable", "disable"] = "disable"  # safe default
    nat: bool = False
    log_traffic: Literal["disable", "all", "utm"] = "disable"
    comment: str | None = Field(default=None, max_length=255)


class FirewallPolicyNameParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=79)


class FirewallPolicySetStatusParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=79)
    status: Literal["enable", "disable"]


class AddressGroupCreateParams(BaseModel):
    """Firewall address GROUP (firewall/addrgrp) — members must be existing
    address objects (verified at planning)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=79, pattern=r"^[A-Za-z0-9_\-\. ]+$")
    members: list[str] = Field(min_length=1, max_length=64)
    comment: str | None = Field(default=None, max_length=255)


class AddressGroupDeleteParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=79)


class OptionalVdomParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vdom: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_\-\*]+$")


class FirewallPolicyListParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vdom: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_\-\*]+$")
    adom: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")
    package: str | None = Field(default=None, max_length=128)


class FirewallSessionListParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    src_ip: str | None = Field(default=None, max_length=45)
    dst_ip: str | None = Field(default=None, max_length=45)
    dst_port: int | None = Field(default=None, ge=1, le=65535)
    protocol: Literal["tcp", "udp", "icmp", "icmpv6", "gre", "esp"] | None = None
    limit: int = Field(default=50, ge=1, le=200)
    vdom: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_\-\*]+$")


class FirewallPolicyLookupParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    src_ip: str = Field(min_length=1, max_length=45)
    dst_ip: str = Field(min_length=1, max_length=45)
    dst_port: int | None = Field(default=None, ge=1, le=65535)
    protocol: Literal["tcp", "udp", "icmp"] = "tcp"
    src_interface: str = Field(default="", max_length=64)
    vdom: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_\-\*]+$")


class FortiAdomParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adom: str = Field(default="root", min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")


class FortiManagerInstallPreviewParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adom: str = Field(default="root", min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")
    device: str = Field(min_length=1, max_length=128)
    vdom: str = Field(default="root", min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")


class FortiAnalyzerLogSearchParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adom: str = Field(default="root", min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")
    logtype: Literal["traffic", "event", "utm", "attack"] = "traffic"
    filter: str | None = Field(default=None, max_length=256)
    limit: int = Field(default=50, ge=1, le=200)


class WafServerPoolListParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pool_name: str | None = Field(default=None, max_length=64)


class WafLogParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    count: int = Field(default=50, ge=1, le=200)
    src_ip: str | None = Field(default=None, max_length=45)
    policy: str | None = Field(default=None, max_length=79)
    action: str | None = Field(default=None, max_length=32)


class WafIpListParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    list_name: str = Field(default="default", min_length=1, max_length=64)


class WafPoolMemberStatusParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pool_name: str = Field(min_length=1, max_length=64)
    member_ip: str = Field(min_length=1, max_length=64)
    status: Literal["enable", "disable", "maintain"]


class WafIpListAddParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    list_name: str = Field(default="default", min_length=1, max_length=64)
    ip: str = Field(min_length=1, max_length=64)
    entry_type: Literal["black-ip", "trust-ip"] = "black-ip"

    @field_validator("ip")
    @classmethod
    def validate_ip_or_cidr(cls, value: str) -> str:
        ipaddress.ip_network(value.strip(), strict=False)
        return value.strip()


class WafIpListRemoveParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    list_name: str = Field(default="default", min_length=1, max_length=64)
    ip: str = Field(min_length=1, max_length=64)


class WafPolicySetStatusParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=79)
    status: Literal["enable", "disable"]


@dataclass(frozen=True)
class Capability:
    name: str
    version: str
    description: str
    operation_type: Literal["observe", "plan", "change", "verify"]
    access: Literal["read", "write"]
    risk: RiskLevel
    permission: str  # RBAC permission name required to request this capability
    parameters_model: type[BaseModel]
    approval_required: bool
    supported_platforms: frozenset[str] = field(default_factory=lambda: frozenset({"iosxe", "ios"}))


_REGISTRY: dict[str, Capability] = {}


def register(capability: Capability) -> None:
    _REGISTRY[capability.name] = capability


def get(name: str) -> Capability:
    if name == "external.mcp.invoke":
        from app.integrations.mcp_intent import EXTERNAL_CAPABILITY

        return EXTERNAL_CAPABILITY
    if name in {"netbox.inventory_import", "netbox.inventory_import_confirm"}:
        from app.inventory.netbox_import import (
            NETBOX_IMPORT_CAPABILITY_DEFINITION,
            NETBOX_IMPORT_CONFIRM_CAPABILITY_DEFINITION,
        )

        return (
            NETBOX_IMPORT_CAPABILITY_DEFINITION
            if name == "netbox.inventory_import"
            else NETBOX_IMPORT_CONFIRM_CAPABILITY_DEFINITION
        )
    try:
        return _REGISTRY[name]
    except KeyError as exc:
        raise NetcomplyError(
            f"Unknown capability: {name}",
            code=ErrorCode.UNKNOWN_CAPABILITY,
            http_status=422,
            details={"capability": name},
        ) from exc


def all_capabilities() -> list[Capability]:
    return sorted(_REGISTRY.values(), key=lambda c: c.name)


def validate_parameters(name: str, parameters: dict) -> BaseModel:
    capability = get(name)
    try:
        return capability.parameters_model.model_validate(parameters)
    except Exception as exc:
        raise NetcomplyError(
            f"Invalid parameters for capability {name}.",
            code=ErrorCode.VALIDATION_FAILED,
            http_status=422,
            details={"capability": name},
        ) from exc


# ---------------------------------------------------------------- catalog

register(
    Capability(
        name="device.get_facts",
        version="1.0",
        description="Retrieve normalized device identity and software information.",
        operation_type="observe",
        access="read",
        risk=RiskLevel.LOW,
        permission="device.get_facts",
        parameters_model=GetFactsParams,
        approval_required=False,
        supported_platforms=frozenset(
            {
                "iosxe",
                "ios",
                "nxos",
                "asa",
                "fake",
                "fortios",
                "fortiweb",
                "ftd",
                "fmc",
                "ilo",
                "routeros",
                "msa",
                "isapi",
                "dahua",
                "nvr",
                "onvif",
            }
        ),
    )
)

register(
    Capability(
        name="interface.list",
        version="1.0",
        description=(
            "List interfaces with CURRENT live state (use for 'show down interfaces', "
            "'currently down', 'right now'). Optional filters: admin_status, oper_status, "
            "mode, vlan, name_pattern."
        ),
        operation_type="observe",
        access="read",
        risk=RiskLevel.LOW,
        permission="interface.list",
        parameters_model=InterfaceListParams,
        approval_required=False,
        supported_platforms=frozenset(
            {
                "iosxe",
                "ios",
                "nxos",
                "asa",
                "fake",
                "fortios",
                "fortiweb",
                "ftd",
                "fmc",
                "ilo",
                "routeros",
            }
        ),
    )
)

register(
    Capability(
        name="interface.get",
        version="1.0",
        description="Return detailed normalized state for one interface.",
        operation_type="observe",
        access="read",
        risk=RiskLevel.LOW,
        permission="interface.get",
        parameters_model=InterfaceGetParams,
        approval_required=False,
        supported_platforms=frozenset(
            {
                "iosxe",
                "ios",
                "nxos",
                "asa",
                "fake",
                "fortios",
                "fortiweb",
                "ftd",
                "fmc",
                "ilo",
                "routeros",
            }
        ),
    )
)

register(
    Capability(
        name="device.get_users",
        version="1.0",
        description=(
            "List local administrative user accounts on the device "
            "(username, privilege, credential algorithm — never hashes)."
        ),
        operation_type="observe",
        access="read",
        risk=RiskLevel.LOW,
        permission="device.get_users",
        parameters_model=GetUsersParams,
        approval_required=False,
        supported_platforms=frozenset({"iosxe", "ios", "fake"}),
    )
)

register(
    Capability(
        name="device.get_config",
        version="1.0",
        description="Retrieve the running configuration (redacted on display).",
        operation_type="observe",
        access="read",
        risk=RiskLevel.LOW,
        permission="device.get_config",
        parameters_model=GetConfigParams,
        approval_required=False,
        supported_platforms=frozenset(
            {"iosxe", "ios", "nxos", "asa", "fake", "fortios", "fortiweb", "routeros"}
        ),
    )
)

register(
    Capability(
        name="config.backup",
        version="1.0",
        description="Capture a configuration snapshot into controlled storage.",
        operation_type="observe",
        access="read",
        risk=RiskLevel.LOW,
        permission="config.backup",
        parameters_model=ConfigBackupParams,
        approval_required=False,
        supported_platforms=frozenset(
            {"iosxe", "ios", "nxos", "asa", "fake", "fortios", "fortiweb", "routeros"}
        ),
    )
)

register(
    Capability(
        name="interface.errors",
        version="1.0",
        description=(
            "Per-interface error counters (input errors, CRC errors, output errors), "
            "sorted by total errors descending. Use for 'most errors', 'CRC errors', "
            "'interface errors', 'errors on this switch' questions."
        ),
        operation_type="observe",
        access="read",
        risk=RiskLevel.LOW,
        permission="interface.errors",
        parameters_model=InterfaceErrorsParams,
        approval_required=False,
        supported_platforms=frozenset({"iosxe", "ios", "nxos", "asa", "fake", "routeros"}),
    )
)

# ---------------------------------------------------------------------------
# Wave 1 read capabilities (v0.5): normalized operational reads across Cisco
# IOS/IOS-XE, NX-OS, ASA, FortiOS, FortiWeb, and FortiAnalyzer.
_READ_PLATFORMS = frozenset({"iosxe", "ios", "fake"})
_READ_PLATFORM_OVERRIDES: dict[str, frozenset[str]] = {
    "neighbor.list": frozenset({"iosxe", "ios", "nxos", "fake", "fortios", "routeros"}),
    "vlan.list": frozenset({"iosxe", "ios", "nxos", "fake", "fortios"}),
    "mac.list": frozenset({"iosxe", "ios", "nxos", "fake"}),
    "arp.list": frozenset({"iosxe", "ios", "nxos", "asa", "fake", "fortios", "routeros"}),
    "dhcp.get_bindings": frozenset({"iosxe", "ios", "fake", "routeros"}),
    "system.get_resources": frozenset(
        {"iosxe", "ios", "nxos", "asa", "fake", "fortios", "fortiweb", "routeros"}
    ),
    "system.get_environment": frozenset({"iosxe", "ios", "nxos", "fake", "routeros"}),
    "system.get_logs": frozenset(
        {"iosxe", "ios", "nxos", "asa", "fake", "fortios", "fortianalyzer"}
    ),
    "system.get_inventory": frozenset(
        {"iosxe", "ios", "nxos", "asa", "fake", "fortios", "fortiweb"}
    ),
    "routing.get_routes": frozenset({"iosxe", "ios", "nxos", "asa", "fake", "fortios", "routeros"}),
    "routing.get_neighbors": frozenset({"iosxe", "ios", "nxos", "asa", "fake", "fortios"}),
    "redundancy.list": frozenset({"iosxe", "ios", "nxos", "fake"}),
    "config.diff": frozenset({"iosxe", "ios", "nxos", "fake"}),
}

_READ_SPECS: list[tuple[str, str, str, type[BaseModel]]] = [
    ("neighbor.list", "Discovered neighbors (CDP/LLDP), normalized.", "neighbor.list", NoParams),
    ("vlan.list", "VLANs with member ports.", "vlan.list", NoParams),
    ("mac.list", "MAC address table entries.", "mac.list", MacListParams),
    ("arp.list", "ARP table entries.", "arp.list", ArpListParams),
    (
        "spanningtree.list",
        "Spanning-tree port roles/states per VLAN.",
        "spanningtree.list",
        NoParams,
    ),
    ("system.get_resources", "CPU and memory utilization.", "system.get_resources", NoParams),
    (
        "system.get_environment",
        "Power supplies and temperature status.",
        "system.get_environment",
        NoParams,
    ),
    (
        "system.get_logs",
        "Recent syslog entries (bounded, redacted).",
        "system.get_logs",
        LogsParams,
    ),
    (
        "system.get_inventory",
        "Hardware inventory (PIDs, serials).",
        "system.get_inventory",
        NoParams,
    ),
    ("stack.list", "Stack members and their state.", "stack.list", NoParams),
    (
        "interface.err_disabled",
        "Err-disabled ports and reasons.",
        "interface.err_disabled",
        NoParams,
    ),
    ("interface.get_power", "PoE draw per port.", "interface.get_power", NoParams),
    ("routing.get_routes", "IP routing table.", "routing.get_routes", NoParams),
    (
        "routing.get_neighbors",
        "Routing protocol adjacencies (ospf/eigrp/bgp).",
        "routing.get_neighbors",
        RoutingNeighborsParams,
    ),
    ("dhcp.get_bindings", "DHCP bindings.", "dhcp.get_bindings", NoParams),
    ("redundancy.list", "HSRP/VRRP group state.", "redundancy.list", NoParams),
    ("config.diff", "Running vs startup configuration diff summary.", "config.diff", NoParams),
]

for _name, _desc, _perm, _params in _READ_SPECS:
    register(
        Capability(
            name=_name,
            version="1.0",
            description=_desc,
            operation_type="observe",
            access="read",
            risk=RiskLevel.LOW,
            permission=_perm,
            parameters_model=_params,
            approval_required=False,
            supported_platforms=_READ_PLATFORM_OVERRIDES.get(_name, _READ_PLATFORMS),
        )
    )

register(
    Capability(
        name="interface.unused_ports",
        version="1.0",
        description=(
            "Find access ports continuously down for at least min_days, "
            "based on collected state history. ONLY for 'down for N days', "
            "'unused for weeks/months', 'sitting idle for a long time' — never "
            "for current state (use interface.list for that)."
        ),
        operation_type="observe",
        access="read",
        risk=RiskLevel.LOW,
        permission="interface.unused_ports",
        parameters_model=UnusedPortsParams,
        approval_required=False,
        # DB-driven capability: works for any platform with collected history.
        supported_platforms=frozenset({"iosxe", "ios", "fake"}),
    )
)

register(
    Capability(
        name="cli.show",
        version="1.0",
        description="Run an allow-listed read-only diagnostic command.",
        operation_type="observe",
        access="read",
        risk=RiskLevel.LOW,
        permission="cli.show",  # explicit permission, off by default (SECURITY.md §11)
        parameters_model=CliShowParams,
        approval_required=False,
        supported_platforms=frozenset(
            {"iosxe", "ios", "nxos", "asa", "ftd", "fake", "routeros"}
        ),
    )
)

register(
    Capability(
        name="interface.summary",
        version="1.0",
        description=(
            "One-shot interface health view: state, mode, VLAN, description and error "
            "counters merged, worst ports first. Use for 'which ports look sick', "
            "'any CRC errors'. Set errors_only=true to see only ports with errors."
        ),
        operation_type="observe",
        access="read",
        risk=RiskLevel.LOW,
        permission="interface.summary",
        parameters_model=InterfaceSummaryParams,
        approval_required=False,
        supported_platforms=frozenset({"iosxe", "ios", "nxos", "fake"}),
    )
)

register(
    Capability(
        name="system.get_clock",
        version="1.0",
        description=(
            "Device clock, timezone and NTP synchronization status. Use for "
            "'is the clock right', 'is NTP synced', timestamp sanity checks."
        ),
        operation_type="observe",
        access="read",
        risk=RiskLevel.LOW,
        permission="system.get_clock",
        parameters_model=SystemClockParams,
        approval_required=False,
        supported_platforms=frozenset({"iosxe", "ios", "nxos", "fake", "fortios", "fortiweb"}),
    )
)

register(
    Capability(
        name="cli.diagnostic",
        version="1.0",
        description=(
            "Run a batch of read-only diagnostic commands over one device session "
            "(open-ended troubleshooting). Read verbs only (show/ping/traceroute); "
            "no config mode, chaining, or output redirection. Every command and "
            "output is recorded to the audit trail."
        ),
        operation_type="observe",
        access="read",
        risk=RiskLevel.LOW,
        permission="cli.diagnostic",  # explicit permission, off by default (SECURITY.md §11)
        parameters_model=CliDiagnosticParams,
        approval_required=False,
        supported_platforms=frozenset({"iosxe", "ios", "nxos", "asa", "ftd", "fake"}),
    )
)

# Write capabilities. Execution requires the planning → approval → fresh
# pre-check path (ADR-0004); they never run outside it.
_CapSpec = tuple[str, str, Literal["read", "write"], RiskLevel, str, type[BaseModel]]

register(
    Capability(
        name="interface.shutdown",
        version="1.0",
        description="Administratively disable an interface.",
        operation_type="change",
        access="write",
        risk=RiskLevel.MEDIUM,
        permission="interface.shutdown",
        parameters_model=InterfaceShutdownParams,
        approval_required=True,
        supported_platforms=frozenset(
            {"iosxe", "ios", "nxos", "asa", "fake", "fortios", "ftd", "routeros"}
        ),
    )
)

register(
    Capability(
        name="interface.no_shutdown",
        version="1.0",
        description="Administratively enable an interface.",
        operation_type="change",
        access="write",
        risk=RiskLevel.MEDIUM,
        permission="interface.no_shutdown",
        parameters_model=InterfaceNoShutdownParams,
        approval_required=True,
        supported_platforms=frozenset(
            {"iosxe", "ios", "nxos", "asa", "fake", "fortios", "ftd", "routeros"}
        ),
    )
)

register(
    Capability(
        name="interface.set_description",
        version="1.0",
        description="Set an interface description.",
        operation_type="change",
        access="write",
        risk=RiskLevel.LOW,
        permission="interface.set_description",
        parameters_model=InterfaceSetDescriptionParams,
        approval_required=True,
        supported_platforms=frozenset(
            {"iosxe", "ios", "nxos", "asa", "fake", "fortios", "ftd", "routeros"}
        ),
    )
)

# Wave 2 write capabilities (v0.5).
register(
    Capability(
        name="interface.set_vlan",
        version="1.0",
        description="Assign an access interface to a VLAN.",
        operation_type="change",
        access="write",
        risk=RiskLevel.MEDIUM,
        permission="vlan.create",
        parameters_model=InterfaceSetVlanParams,
        approval_required=True,
        supported_platforms=frozenset({"iosxe", "ios", "nxos", "fake"}),
    )
)
register(
    Capability(
        name="vlan.create",
        version="1.0",
        description="Create a VLAN with a name.",
        operation_type="change",
        access="write",
        risk=RiskLevel.MEDIUM,
        permission="vlan.create",
        parameters_model=VlanCreateParams,
        approval_required=True,
        supported_platforms=frozenset({"iosxe", "ios", "nxos", "fake"}),
    )
)
register(
    Capability(
        name="vlan.delete",
        version="1.0",
        description="Delete a VLAN (blocked when it has member ports).",
        operation_type="change",
        access="write",
        risk=RiskLevel.HIGH,
        permission="vlan.delete",
        parameters_model=VlanDeleteParams,
        approval_required=True,
        supported_platforms=frozenset({"iosxe", "ios", "nxos", "fake"}),
    )
)
register(
    Capability(
        name="config.save",
        version="1.0",
        description="Persist running-config to startup-config (write memory).",
        operation_type="change",
        access="write",
        risk=RiskLevel.MEDIUM,
        permission="config.save",
        parameters_model=ConfigSaveParams,
        approval_required=True,
        supported_platforms=frozenset({"iosxe", "ios", "nxos", "asa", "fake"}),
    )
)
register(
    Capability(
        name="device.reload",
        version="1.0",
        description=(
            "Schedule a device reload in N minutes (cancellable). Immediate reload is unsupported."
        ),
        operation_type="change",
        access="write",
        risk=RiskLevel.CRITICAL,
        permission="device.reload",
        parameters_model=DeviceReloadParams,
        approval_required=True,
        supported_platforms=frozenset({"iosxe", "ios", "fake"}),
    )
)

# Wave 3 (v0.6): network services and port security.
_WAVE3_SPECS: list[_CapSpec] = [
    ("ntp.get", "Configured NTP servers.", "read", RiskLevel.LOW, "ntp.get", NoParams),
    ("dns.get", "Configured DNS servers.", "read", RiskLevel.LOW, "dns.get", NoParams),
    (
        "syslog.get_servers",
        "Configured syslog hosts.",
        "read",
        RiskLevel.LOW,
        "syslog.get_servers",
        NoParams,
    ),
    (
        "snmp.get_community",
        "SNMP community access (community strings masked).",
        "read",
        RiskLevel.LOW,
        "snmp.get_community",
        NoParams,
    ),
    (
        "port_security.list",
        "Port-security status per interface.",
        "read",
        RiskLevel.LOW,
        "port_security.list",
        NoParams,
    ),
    ("qos.list", "QoS policy maps.", "read", RiskLevel.LOW, "qos.list", NoParams),
    (
        "ntp.set_servers",
        "Set NTP servers.",
        "write",
        RiskLevel.MEDIUM,
        "ntp.set_servers",
        ServersParams,
    ),
    (
        "dns.set_servers",
        "Set DNS servers.",
        "write",
        RiskLevel.MEDIUM,
        "dns.set_servers",
        ServersParams,
    ),
    (
        "syslog.set_servers",
        "Set syslog hosts.",
        "write",
        RiskLevel.MEDIUM,
        "syslog.set_servers",
        ServersParams,
    ),
    (
        "snmp.set_community",
        "Set an SNMP community (RO/RW).",
        "write",
        RiskLevel.HIGH,
        "snmp.set_community",
        SnmpCommunityParams,
    ),
    (
        "interface.errdisable_recovery",
        "Recover an err-disabled interface (shut then no shut).",
        "write",
        RiskLevel.MEDIUM,
        "interface.errdisable_recovery",
        InterfaceNoShutdownParams,
    ),
    (
        "port_security.set_max",
        "Set port-security maximum MAC addresses on a port.",
        "write",
        RiskLevel.MEDIUM,
        "port_security.set_max",
        PortSecuritySetMaxParams,
    ),
]

for _name, _desc, _access, _risk, _perm, _params in _WAVE3_SPECS:
    register(
        Capability(
            name=_name,
            version="1.0",
            description=_desc,
            operation_type="observe" if _access == "read" else "change",
            access=_access,
            risk=_risk,
            permission=_perm,
            parameters_model=_params,
            approval_required=_access == "write",
            supported_platforms=frozenset({"iosxe", "ios", "fake"}),
        )
    )

# Wave 4: AAA compliance, SPAN, 802.1X, transceivers, and port-speed writes.
_WAVE4_SPECS: list[_CapSpec] = [
    (
        "security.get_aaa",
        "AAA/TACACS+/RADIUS server configuration (shared keys masked).",
        "read",
        RiskLevel.LOW,
        "security.get_aaa",
        NoParams,
    ),
    ("span.list", "SPAN/monitor sessions.", "read", RiskLevel.LOW, "span.list", NoParams),
    (
        "dot1x.list",
        "802.1X/MAB authentication sessions.",
        "read",
        RiskLevel.LOW,
        "dot1x.list",
        NoParams,
    ),
    (
        "interface.get_transceiver",
        "Transceiver DOM data (temperature, optical power) per port.",
        "read",
        RiskLevel.LOW,
        "interface.get_transceiver",
        NoParams,
    ),
    (
        "port_security.set",
        "Configure port security on a port (enable, maximum, violation mode).",
        "write",
        RiskLevel.MEDIUM,
        "port_security.set",
        PortSecuritySetParams,
    ),
    (
        "interface.set_speed_duplex",
        "Set interface speed and/or duplex.",
        "write",
        RiskLevel.MEDIUM,
        "interface.set_speed_duplex",
        SetSpeedDuplexParams,
    ),
    (
        "interface.clear_counters",
        "Clear interface counters (resets observability data; no config change).",
        "write",
        RiskLevel.LOW,
        "interface.clear_counters",
        ClearCountersParams,
    ),
    (
        "span.add",
        "Create a SPAN/monitor session (source ports to a destination port).",
        "write",
        RiskLevel.MEDIUM,
        "span.add",
        SpanAddParams,
    ),
    (
        "span.remove",
        "Remove a SPAN/monitor session.",
        "write",
        RiskLevel.MEDIUM,
        "span.remove",
        SpanRemoveParams,
    ),
]

_WAVE4_PLATFORM_OVERRIDES: dict[str, frozenset[str]] = {
    "interface.get_transceiver": frozenset({"iosxe", "ios", "nxos", "fake"}),
}

for _name, _desc, _access, _risk, _perm, _params in _WAVE4_SPECS:
    register(
        Capability(
            name=_name,
            version="1.0",
            description=_desc,
            operation_type="observe" if _access == "read" else "change",
            access=_access,
            risk=_risk,
            permission=_perm,
            parameters_model=_params,
            approval_required=_access == "write",
            supported_platforms=_WAVE4_PLATFORM_OVERRIDES.get(
                _name, frozenset({"iosxe", "ios", "fake"})
            ),
        )
    )

# Wave 5 (v0.8): VTP/EtherChannel reads, interface hardening writes, banner.
_WAVE5_SPECS: list[_CapSpec] = [
    ("vtp.get", "VTP domain status.", "read", RiskLevel.LOW, "vtp.get", NoParams),
    (
        "etherchannel.list",
        "Port-channel bundles with member ports.",
        "read",
        RiskLevel.LOW,
        "etherchannel.list",
        NoParams,
    ),
    (
        "interface.set_voice_vlan",
        "Set (or remove) the voice VLAN on an access port.",
        "write",
        RiskLevel.MEDIUM,
        "interface.set_voice_vlan",
        VoiceVlanParams,
    ),
    (
        "interface.set_mode",
        "Set switchport mode (access/trunk). Blocked on uplinks and protected ports.",
        "write",
        RiskLevel.HIGH,
        "interface.set_mode",
        SetModeParams,
    ),
    (
        "spanningtree.portfast",
        "Enable/disable spanning-tree portfast (blocked on trunks and uplinks).",
        "write",
        RiskLevel.MEDIUM,
        "spanningtree.portfast",
        PortfastParams,
    ),
    (
        "storm_control.set",
        "Set (or remove) broadcast storm control on a port.",
        "write",
        RiskLevel.MEDIUM,
        "storm_control.set",
        StormControlParams,
    ),
    (
        "banner.set",
        "Set the MOTD banner.",
        "write",
        RiskLevel.LOW,
        "banner.set",
        BannerSetParams,
    ),
]

_WAVE5_PLATFORM_OVERRIDES: dict[str, frozenset[str]] = {
    "etherchannel.list": frozenset({"iosxe", "ios", "nxos", "fake"}),
}

for _name, _desc, _access, _risk, _perm, _params in _WAVE5_SPECS:
    register(
        Capability(
            name=_name,
            version="1.0",
            description=_desc,
            operation_type="observe" if _access == "read" else "change",
            access=_access,
            risk=_risk,
            permission=_perm,
            parameters_model=_params,
            approval_required=_access == "write",
            supported_platforms=_WAVE5_PLATFORM_OVERRIDES.get(
                _name, frozenset({"iosxe", "ios", "fake"})
            ),
        )
    )

# Wave 6 (v0.9): compliance reads (ACL/VRF/license), trunk VLANs, CDP/LLDP.
_WAVE6_SPECS: list[_CapSpec] = [
    ("acl.list", "IP access lists with entries.", "read", RiskLevel.LOW, "acl.list", AclListParams),
    ("vrf.list", "VRFs with interfaces.", "read", RiskLevel.LOW, "vrf.list", NoParams),
    (
        "license.get",
        "Smart Licensing registration/authorization status.",
        "read",
        RiskLevel.LOW,
        "license.get",
        NoParams,
    ),
    (
        "interface.set_trunk_vlans",
        "Set the exact allowed VLAN list on a trunk port.",
        "write",
        RiskLevel.HIGH,
        "interface.set_trunk_vlans",
        SetTrunkVlansParams,
    ),
    (
        "cdp.set",
        "Enable/disable CDP on an interface.",
        "write",
        RiskLevel.LOW,
        "cdp.set",
        DiscoveryProtoParams,
    ),
    (
        "lldp.set",
        "Enable/disable LLDP (transmit and receive) on an interface.",
        "write",
        RiskLevel.LOW,
        "lldp.set",
        DiscoveryProtoParams,
    ),
]

_WAVE6_PLATFORM_OVERRIDES: dict[str, frozenset[str]] = {
    "acl.list": frozenset({"iosxe", "ios", "nxos", "asa", "fake"}),
    "vrf.list": frozenset({"iosxe", "ios", "nxos", "fake"}),
}

for _name, _desc, _access, _risk, _perm, _params in _WAVE6_SPECS:
    register(
        Capability(
            name=_name,
            version="1.0",
            description=_desc,
            operation_type="observe" if _access == "read" else "change",
            access=_access,
            risk=_risk,
            permission=_perm,
            parameters_model=_params,
            approval_required=_access == "write",
            supported_platforms=_WAVE6_PLATFORM_OVERRIDES.get(
                _name, frozenset({"iosxe", "ios", "fake"})
            ),
        )
    )

# v0.2 FortiOS writes (FortiGate REST CMDB) — firewall policies & reads.
register(
    Capability(
        name="firewall.policy.list",
        version="1.0",
        description=(
            "Firewall policies with interfaces, addresses, services, action, "
            "and UTM security profiles."
        ),
        operation_type="observe",
        access="read",
        risk=RiskLevel.LOW,
        permission="firewall.policy.list",
        parameters_model=FirewallPolicyListParams,
        approval_required=False,
        supported_platforms=frozenset({"fortios", "fortimanager"}),
    )
)
_FORTI_READ_SPECS: list[tuple[str, str, type[BaseModel], frozenset[str]]] = [
    (
        "vdom.list",
        "Configured FortiGate VDOMs and operation modes.",
        NoParams,
        frozenset({"fortios"}),
    ),
    (
        "ha.status",
        "Firewall high-availability cluster mode, sync status, and members.",
        NoParams,
        frozenset({"fortios", "fortiweb", "asa"}),
    ),
    (
        "firewall.session.list",
        "Active firewall session table (source, destination, port, policy ID, bytes).",
        FirewallSessionListParams,
        frozenset({"fortios"}),
    ),
    (
        "firewall.policy.lookup",
        "Simulate which firewall policy matches a 5-tuple traffic flow.",
        FirewallPolicyLookupParams,
        frozenset({"fortios"}),
    ),
    (
        "vpn.ipsec.list",
        "IPsec VPN Phase-1 / Phase-2 tunnel state and byte counters.",
        OptionalVdomParams,
        frozenset({"fortios", "asa", "routeros"}),
    ),
    (
        "firewall.vip.list",
        "Firewall Virtual IPs / DNAT port-forwarding mappings.",
        OptionalVdomParams,
        frozenset({"fortios"}),
    ),
    (
        "firewall.service.list",
        "Custom firewall service definitions and port ranges.",
        OptionalVdomParams,
        frozenset({"fortios"}),
    ),
    (
        "fortimanager.adom.list",
        "List FortiManager Administrative Domains (ADOMs).",
        NoParams,
        frozenset({"fortimanager"}),
    ),
    (
        "fortimanager.device.list",
        "List FortiGate devices managed by FortiManager and their config sync state.",
        FortiAdomParams,
        frozenset({"fortimanager"}),
    ),
    (
        "fortimanager.package.list",
        "List policy packages and installation targets in a FortiManager ADOM.",
        FortiAdomParams,
        frozenset({"fortimanager"}),
    ),
    (
        "fortimanager.install.preview",
        "Preview pending FortiManager policy package CLI changes for a target without installing.",
        FortiManagerInstallPreviewParams,
        frozenset({"fortimanager"}),
    ),
    (
        "fortianalyzer.device.list",
        "List FortiGate devices sending logs to FortiAnalyzer.",
        FortiAdomParams,
        frozenset({"fortianalyzer"}),
    ),
    (
        "fortianalyzer.logs.search",
        "Search bounded traffic, event, or UTM/attack logs on FortiAnalyzer.",
        FortiAnalyzerLogSearchParams,
        frozenset({"fortianalyzer"}),
    ),
    (
        "fmc.device.list",
        "List Cisco FTD firewalls managed by FMC and their health/software status.",
        NoParams,
        frozenset({"fmc"}),
    ),
]

for _name, _desc, _params, _platforms in _FORTI_READ_SPECS:
    register(
        Capability(
            name=_name,
            version="1.0",
            description=_desc,
            operation_type="observe",
            access="read",
            risk=RiskLevel.LOW,
            permission=_name,
            parameters_model=_params,
            approval_required=False,
            supported_platforms=_platforms,
        )
    )
register(
    Capability(
        name="address.create",
        version="1.0",
        description="Create a firewall address object (ipmask).",
        operation_type="change",
        access="write",
        risk=RiskLevel.MEDIUM,
        permission="address.create",
        parameters_model=AddressCreateParams,
        approval_required=True,
        supported_platforms=frozenset({"fortios"}),
    )
)
register(
    Capability(
        name="address.delete",
        version="1.0",
        description="Delete a firewall address object.",
        operation_type="change",
        access="write",
        risk=RiskLevel.HIGH,
        permission="address.delete",
        parameters_model=AddressDeleteParams,
        approval_required=True,
        supported_platforms=frozenset({"fortios"}),
    )
)

# Address groups group existing address objects — same blast radius as
# address objects (an empty member list would match nothing, not everything).
_ADDRGRP_SPECS: list[tuple[str, str, RiskLevel, type[BaseModel]]] = [
    (
        "address_group.create",
        "Create a firewall address group from existing address objects.",
        RiskLevel.MEDIUM,
        AddressGroupCreateParams,
    ),
    (
        "address_group.delete",
        "Delete a firewall address group.",
        RiskLevel.HIGH,
        AddressGroupDeleteParams,
    ),
]

for _name, _desc, _risk, _params in _ADDRGRP_SPECS:
    register(
        Capability(
            name=_name,
            version="1.0",
            description=_desc,
            operation_type="change",
            access="write",
            risk=_risk,
            permission=_name,
            parameters_model=_params,
            approval_required=True,
            supported_platforms=frozenset({"fortios"}),
        )
    )

# FortiOS firewall policy writes (v0.2). Risk design: CMDB-created policies
# land at the END of the rule list (before the implicit deny) and default to
# disabled, so they cannot shadow or disrupt existing traffic until an
# operator reorders/enables them. Reordering is intentionally not supported.
_FW_POLICY_SPECS: list[tuple[str, str, RiskLevel, type[BaseModel]]] = [
    (
        "firewall.policy.create",
        "Create a firewall policy (bottom of the rule list, disabled by default).",
        RiskLevel.HIGH,
        FirewallPolicyCreateParams,
    ),
    (
        "firewall.policy.delete",
        "Delete a firewall policy by name.",
        RiskLevel.HIGH,
        FirewallPolicyNameParams,
    ),
    (
        "firewall.policy.set_status",
        "Enable or disable a firewall policy by name.",
        RiskLevel.HIGH,
        FirewallPolicySetStatusParams,
    ),
]

for _name, _desc, _risk, _params in _FW_POLICY_SPECS:
    register(
        Capability(
            name=_name,
            version="1.0",
            description=_desc,
            operation_type="change",
            access="write",
            risk=_risk,
            permission=_name,
            parameters_model=_params,
            approval_required=True,
            supported_platforms=frozenset({"fortios"}),
        )
    )

# FortiWeb WAF read & write capabilities (REST API /api/v2.0/...).
_WAF_READ_SPECS: list[tuple[str, str, type[BaseModel]]] = [
    (
        "waf.virtual_server.list",
        "List FortiWeb virtual servers, IPs, interfaces, and SSL state.",
        NoParams,
    ),
    (
        "waf.server_pool.list",
        "List FortiWeb server pools and per-member health status.",
        WafServerPoolListParams,
    ),
    (
        "waf.policy.list",
        "List FortiWeb server policies, protection profiles, and monitor mode.",
        NoParams,
    ),
    (
        "waf.cert.list",
        "List FortiWeb local SSL/TLS certificates and days until expiration.",
        NoParams,
    ),
    (
        "waf.logs.attack",
        "Retrieve recent FortiWeb attack logs filtered by IP, policy, or action.",
        WafLogParams,
    ),
    (
        "waf.logs.traffic",
        "Retrieve recent FortiWeb HTTP traffic logs filtered by IP, policy, or action.",
        WafLogParams,
    ),
    (
        "waf.ip_list.list",
        "List FortiWeb trusted and blocked IP list entries.",
        WafIpListParams,
    ),
]

for _name, _desc, _params in _WAF_READ_SPECS:
    register(
        Capability(
            name=_name,
            version="1.0",
            description=_desc,
            operation_type="observe",
            access="read",
            risk=RiskLevel.LOW,
            permission=_name,
            parameters_model=_params,
            approval_required=False,
            supported_platforms=frozenset({"fortiweb"}),
        )
    )

_WAF_WRITE_SPECS: list[tuple[str, str, RiskLevel, type[BaseModel]]] = [
    (
        "waf.server_pool.set_member_status",
        "Enable, disable, or place a FortiWeb server-pool backend member in maintenance mode.",
        RiskLevel.MEDIUM,
        WafPoolMemberStatusParams,
    ),
    (
        "waf.ip_list.add",
        "Add a blacklisted or trusted IP/CIDR entry to a FortiWeb IP list.",
        RiskLevel.MEDIUM,
        WafIpListAddParams,
    ),
    (
        "waf.ip_list.remove",
        "Remove an IP/CIDR entry from a FortiWeb IP list.",
        RiskLevel.LOW,
        WafIpListRemoveParams,
    ),
    (
        "waf.policy.set_status",
        "Enable or disable a FortiWeb server policy by name.",
        RiskLevel.HIGH,
        WafPolicySetStatusParams,
    ),
]

for _name, _desc, _risk, _params in _WAF_WRITE_SPECS:
    register(
        Capability(
            name=_name,
            version="1.0",
            description=_desc,
            operation_type="change",
            access="write",
            risk=_risk,
            permission=_name,
            parameters_model=_params,
            approval_required=True,
            supported_platforms=frozenset({"fortiweb"}),
        )
    )

# HPE ProLiant server management over iLO Redfish (DEVICE_DRIVERS.md §25i).
register(
    Capability(
        name="system.get_health",
        version="1.0",
        description=(
            "Server health summary: overall health, power state, BIOS and iLO firmware "
            "version, power draw, power supplies, and temperatures."
        ),
        operation_type="observe",
        access="read",
        risk=RiskLevel.LOW,
        permission="system.get_health",
        parameters_model=NoParams,
        approval_required=False,
        supported_platforms=frozenset({"ilo"}),
    )
)

# HPE MSA storage monitoring over the HTTPS XML API (read-only).
_STORAGE_READ_SPECS: list[tuple[str, str]] = [
    (
        "storage.get_health",
        "Storage array health: system health and reason, controllers, enclosures, "
        "pool usage, and disk/volume health summaries.",
    ),
    (
        "storage.list_pools",
        "Storage pools with capacity, health, status, and disk/volume counts.",
    ),
    (
        "storage.list_volumes",
        "Storage volumes with pool, size, health, and status.",
    ),
    (
        "storage.list_disks",
        "Storage disks with enclosure/slot, model, serial, size, usage, health, and status.",
    ),
]

for _name, _desc in _STORAGE_READ_SPECS:
    register(
        Capability(
            name=_name,
            version="1.0",
            description=_desc,
            operation_type="observe",
            access="read",
            risk=RiskLevel.LOW,
            permission=_name,
            parameters_model=NoParams,
            approval_required=False,
            supported_platforms=frozenset({"msa"}),
        )
    )

# MikroTik RouterOS read-only inspection and stored-export drift (item 4).
_ROUTEROS_READ_SPECS: list[tuple[str, str]] = [
    (
        "ip.address.list",
        "RouterOS IPv4 and IPv6 addresses assigned to interfaces.",
    ),
    (
        "firewall.filter.list",
        "RouterOS IP firewall filter rules (chain, action, match, counters).",
    ),
    (
        "firewall.nat.list",
        "RouterOS IP firewall NAT rules (chain, action, match, translation).",
    ),
    (
        "bridge.host.list",
        "RouterOS bridge host table (MAC, bridge, port, VLAN).",
    ),
    (
        "system.get_services",
        "RouterOS IP services and their ports, source addresses, and disabled state.",
    ),
    (
        "config.drift",
        "Compare the two most recent stored redacted RouterOS configuration exports.",
    ),
]

for _name, _desc in _ROUTEROS_READ_SPECS:
    register(
        Capability(
            name=_name,
            version="1.0",
            description=_desc,
            operation_type="observe",
            access="read",
            risk=RiskLevel.LOW,
            permission=_name,
            parameters_model=NoParams,
            approval_required=False,
            supported_platforms=frozenset({"routeros"}),
        )
    )

# Hikvision ISAPI and Dahua CGI cameras (read-only, item 5).
_CAMERA_READ_SPECS: list[tuple[str, str]] = [
    (
        "camera.get_health",
        "Camera health summary: uptime, device time, CPU/memory where reported, "
        "and storage health counts. Read-only metadata; no video or snapshots.",
    ),
    (
        "camera.list_streams",
        "Configured camera video streams with channel, resolution, codec, frame rate, "
        "and bitrate. Configuration only; no video is fetched.",
    ),
    (
        "camera.list_storage",
        "Camera storage devices (SD card, HDD, NAS) with status, capacity, and health.",
    ),
    (
        "camera.get_checks",
        "Stored camera/NVR health checks: storage, streams, time sync, certificate "
        "expiry, unread data, and NVR impact from the latest collection.",
    ),
]

for _name, _desc in _CAMERA_READ_SPECS:
    register(
        Capability(
            name=_name,
            version="1.0",
            description=_desc,
            operation_type="observe",
            access="read",
            risk=RiskLevel.LOW,
            permission=_name,
            parameters_model=NoParams,
            approval_required=False,
                    supported_platforms=frozenset({"isapi", "dahua", "nvr", "onvif"}),
    )
)

for _name, _desc, _platforms in (
    (
        "camera.get_recording",
        "Optional camera/NVR recording state: active tracks and last recorded time. "
        "Read-only metadata; no video or tracks are fetched.",
        frozenset({"isapi", "dahua", "nvr"}),
    ),
    (
        "camera.list_channels",
        "NVR input channels with source IP/MAC metadata for camera link discovery. "
        "Read-only metadata; no live video is fetched.",
        frozenset({"nvr"}),
    ),
):
    register(
        Capability(
            name=_name,
            version="1.0",
            description=_desc,
            operation_type="observe",
            access="read",
            risk=RiskLevel.LOW,
            permission=_name,
            parameters_model=NoParams,
            approval_required=False,
            supported_platforms=_platforms,
        )
    )

register(
    Capability(
        name="server.power_on",
        version="1.0",
        description="Power on a server through its management controller (ResetType On).",
        operation_type="change",
        access="write",
        risk=RiskLevel.MEDIUM,
        permission="server.power_on",
        parameters_model=NoParams,
        approval_required=True,
        supported_platforms=frozenset({"ilo"}),
    )
)

register(
    Capability(
        name="server.power_off",
        version="1.0",
        description=(
            "Gracefully shut down a server through its management controller "
            "(ResetType GracefulShutdown)."
        ),
        operation_type="change",
        access="write",
        risk=RiskLevel.HIGH,
        permission="server.power_off",
        parameters_model=NoParams,
        approval_required=True,
        supported_platforms=frozenset({"ilo"}),
    )
)
