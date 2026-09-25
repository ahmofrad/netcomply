"""Capability registry (CAPABILITIES.md §4-§5).

Every executable network operation maps to a registered capability. The AI
may only request registered capabilities; unknown names are rejected.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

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
        supported_platforms=frozenset({"iosxe", "ios", "fake"}),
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
        supported_platforms=frozenset({"iosxe", "ios", "fake"}),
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
        supported_platforms=frozenset({"iosxe", "ios", "fake"}),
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
        supported_platforms=frozenset({"iosxe", "ios", "fake"}),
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
        supported_platforms=frozenset({"iosxe", "ios", "fake"}),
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
        supported_platforms=frozenset({"iosxe", "ios", "fake"}),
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
        supported_platforms=frozenset({"iosxe", "ios", "fake"}),
    )
)

# Write capabilities. Execution requires the planning → approval → fresh
# pre-check path (ADR-0004); they never run outside it.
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
        supported_platforms=frozenset({"iosxe", "ios", "fake"}),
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
        supported_platforms=frozenset({"iosxe", "ios", "fake"}),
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
        supported_platforms=frozenset({"iosxe", "ios", "fake"}),
    )
)
