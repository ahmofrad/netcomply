"""Capability executor: normalized capability dispatch into drivers.

Read capabilities only. Write capabilities require the planning path and are
never dispatched here.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import asdict, is_dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.capabilities import registry as capability_registry
from app.capabilities.cli_policy import validate_diagnostic_command, validate_show_command
from app.core.enums import CapabilityResultStatus, SnapshotType
from app.core.errors import ErrorCode, NetcomplyError
from app.core.security import redact_text
from app.devices.base.driver import CapabilityResult, DeviceDriver
from app.models.execution import Snapshot
from app.models.inventory import Device


async def execute_read_capability(
    driver: DeviceDriver | None,
    device: Device,
    capability_name: str,
    parameters: dict[str, Any],
    *,
    session: AsyncSession | None = None,
    task_id: uuid.UUID | None = None,
) -> CapabilityResult:
    capability = capability_registry.get(capability_name)
    if capability.access != "read":
        raise NetcomplyError(
            f"Capability {capability_name} is a write capability and requires the planning path.",
            code=capability_registry.ErrorCode.UNSUPPORTED_CAPABILITY,
            http_status=422,
        )
    if device.platform.lower() not in capability.supported_platforms:
        raise NetcomplyError(
            f"Capability {capability_name} is not supported on platform {device.platform}.",
            code=capability_registry.ErrorCode.UNSUPPORTED_CAPABILITY,
            http_status=422,
        )
    # Driver-level declaration (DEVICE_DRIVERS.md §21): no fallback guessing.
    if capability_name != "interface.unused_ports" and capability_name not in (
        driver.supported_capabilities() if driver is not None else set()
    ):
        raise NetcomplyError(
            f"Capability {capability_name} is not implemented by this driver.",
            code=capability_registry.ErrorCode.UNSUPPORTED_CAPABILITY,
            http_status=422,
        )
    params = capability_registry.validate_parameters(capability_name, parameters)

    # The only driverless capability: state comes from collected history.
    if capability_name == "interface.unused_ports":
        if session is None:
            raise NetcomplyError(
                "interface.unused_ports requires a database session.",
                code=capability_registry.ErrorCode.INTERNAL_ERROR,
            )
        assert isinstance(params, capability_registry.UnusedPortsParams)
        return await _unused_ports(session, device, params.min_days)

    if driver is None:
        raise NetcomplyError(
            f"Capability {capability_name} requires a device driver.",
            code=capability_registry.ErrorCode.INTERNAL_ERROR,
        )

    if capability_name == "device.get_facts":
        facts = await driver.get_facts()
        return CapabilityResult(
            capability=capability_name,
            device_id=str(device.id),
            status=CapabilityResultStatus.SUCCESS,
            data={"facts": _dump(facts)},
        )

    if capability_name == "interface.list":
        interfaces = await driver.list_interfaces(params.model_dump(exclude_none=True))
        return CapabilityResult(
            capability=capability_name,
            device_id=str(device.id),
            status=CapabilityResultStatus.SUCCESS,
            data={"interfaces": [_dump(i) for i in interfaces]},
        )

    if capability_name == "interface.get":
        assert isinstance(params, capability_registry.InterfaceGetParams)
        interface = await driver.get_interface(params.interface)
        if interface is None:
            return CapabilityResult(
                capability=capability_name,
                device_id=str(device.id),
                status=CapabilityResultStatus.FAILED,
                error_code="TARGET_NOT_FOUND",
                error_message=f"Interface {params.interface} not found on {device.hostname}.",
            )
        return CapabilityResult(
            capability=capability_name,
            device_id=str(device.id),
            status=CapabilityResultStatus.SUCCESS,
            data={"interface": _dump(interface)},
        )

    if capability_name == "cli.show":
        assert isinstance(params, capability_registry.CliShowParams)
        command = validate_show_command(params.command)
        output = await driver.run_show(command)
        return CapabilityResult(
            capability=capability_name,
            device_id=str(device.id),
            status=CapabilityResultStatus.SUCCESS,
            data={"command": command, "output": redact_text(output)},
        )

    if capability_name == "cli.diagnostic":
        assert isinstance(params, capability_registry.CliDiagnosticParams)
        # Diagnostic sessions are refused outright on protected devices —
        # the read-verb allow-list is deliberately wider than cli.show's,
        # so the protected-device fence carries the safety weight here
        # (CAPABILITIES.md §6.10).
        if device.protected:
            raise NetcomplyError(
                f"Diagnostic sessions are not permitted on protected device '{device.hostname}'.",
                code=ErrorCode.SAFETY_BLOCKED,
                http_status=403,
                details={"device_id": str(device.id)},
            )
        commands = [validate_diagnostic_command(c) for c in params.commands]
        transcript: list[dict[str, str]] = []
        truncated_any = False
        for command in commands:
            try:
                output = await driver.run_show(command)
                failed = False
            except NetcomplyError as exc:
                output = exc.message
                failed = True
            output = redact_text(output)
            if len(output) > params.max_output_chars:
                output = output[: params.max_output_chars] + "\n... [truncated]"
                truncated_any = True
            transcript.append({"command": command, "output": output, "failed": str(failed)})
        return CapabilityResult(
            capability=capability_name,
            device_id=str(device.id),
            status=CapabilityResultStatus.SUCCESS,
            data={
                "commands": transcript,
                "command_count": len(transcript),
                "failed_commands": sum(1 for t in transcript if t["failed"] == "True"),
                "truncated": truncated_any,
            },
        )

    if capability_name == "device.get_config":
        config = await driver.get_config("running")
        # Redact secrets before display/AI use (SECURITY.md §17); bound size.
        redacted = redact_text(config)[:65536]
        return CapabilityResult(
            capability=capability_name,
            device_id=str(device.id),
            status=CapabilityResultStatus.SUCCESS,
            data={"config": redacted, "truncated": len(config) > 65536},
        )

    if capability_name == "device.get_users":
        users = await driver.get_users()
        return CapabilityResult(
            capability=capability_name,
            device_id=str(device.id),
            status=CapabilityResultStatus.SUCCESS,
            data={
                "users": [
                    {
                        "username": u.username,
                        "privilege": u.privilege,
                        "secret_type": u.secret_type,
                    }
                    for u in users
                ]
            },
        )

    if capability_name == "interface.errors":
        rows = await driver.get_interface_errors()
        ordered = sorted(rows, key=lambda r: r.total_errors, reverse=True)
        return CapabilityResult(
            capability=capability_name,
            device_id=str(device.id),
            status=CapabilityResultStatus.SUCCESS,
            data={
                "interfaces": [
                    {
                        "name": r.name,
                        "short_name": r.short_name,
                        "description": r.description,
                        "admin_status": r.admin_status,
                        "oper_status": r.oper_status,
                        "input_errors": r.input_errors,
                        "output_errors": r.output_errors,
                        "crc_errors": r.crc_errors,
                        "total_errors": r.total_errors,
                    }
                    for r in ordered
                ]
            },
        )

    if capability_name == "config.backup":
        if session is None:
            raise NetcomplyError(
                "config.backup requires a database session.",
                code=capability_registry.ErrorCode.INTERNAL_ERROR,
            )
        config = await driver.get_config("running")
        snapshot = Snapshot(
            device_id=device.id,
            task_id=task_id,
            snapshot_type=SnapshotType.CONFIG_BACKUP.value,
            resource_type="device",
            resource_id=device.hostname,
            captured_at=datetime.now(UTC),
            # Raw config stays in controlled storage, never in audit rows.
            data_json={"config": config},
            content_hash=hashlib.sha256(config.encode()).hexdigest(),
        )
        session.add(snapshot)
        await session.flush()
        return CapabilityResult(
            capability=capability_name,
            device_id=str(device.id),
            status=CapabilityResultStatus.SUCCESS,
            data={
                "snapshot_id": str(snapshot.id),
                "captured_at": snapshot.captured_at.isoformat(),
                "config_hash": snapshot.content_hash,
                "bytes": len(config),
            },
        )

    # Registered read capability without a dedicated executor falls into the
    # Wave-1 dispatch table.
    return await _dispatch_read(driver, device, capability_name, params)


_WAVE1_DISPATCH: dict[str, str] = {
    "neighbor.list": "get_neighbors",
    "vlan.list": "list_vlans",
    "mac.list": "list_mac_table",
    "arp.list": "list_arp",
    "spanningtree.list": "list_spanning_tree",
    "system.get_resources": "get_resources",
    "system.get_environment": "get_environment",
    "system.get_logs": "get_logs",
    "system.get_inventory": "get_inventory",
    "stack.list": "list_stack",
    "interface.err_disabled": "get_err_disabled",
    "interface.get_power": "get_power_inline",
    "interface.summary": "get_interface_health",
    "system.get_clock": "get_clock_status",
    "routing.get_routes": "get_routes",
    "routing.get_neighbors": "get_routing_neighbors",
    "dhcp.get_bindings": "get_dhcp_bindings",
    "redundancy.list": "get_redundancy",
    "config.diff": "get_config_diff",
    "ntp.get": "get_network_services",
    "dns.get": "get_network_services",
    "syslog.get_servers": "get_network_services",
    "snmp.get_community": "get_network_services",
    "port_security.list": "get_port_security",
    "qos.list": "get_qos_policies",
    "security.get_aaa": "get_aaa_config",
    "span.list": "get_span_sessions",
    "dot1x.list": "get_dot1x_sessions",
    "interface.get_transceiver": "get_transceivers",
    "vtp.get": "get_vtp_status",
    "etherchannel.list": "list_etherchannels",
    "acl.list": "get_acls",
    "vrf.list": "list_vrfs",
    "license.get": "get_license_status",
    "firewall.policy.list": "get_firewall_policies",
}

_RESULT_KEYS: dict[str, str] = {
    "neighbor.list": "neighbors",
    "vlan.list": "vlans",
    "mac.list": "mac_entries",
    "arp.list": "arp_entries",
    "spanningtree.list": "ports",
    "system.get_resources": "resources",
    "system.get_environment": "environment",
    "system.get_logs": "logs",
    "system.get_inventory": "items",
    "stack.list": "members",
    "interface.err_disabled": "interfaces",
    "interface.get_power": "interfaces",
    "interface.summary": "interfaces",
    "system.get_clock": "clock",
    "routing.get_routes": "routes",
    "routing.get_neighbors": "neighbors",
    "dhcp.get_bindings": "bindings",
    "redundancy.list": "groups",
    "ntp.get": "services",
    "dns.get": "services",
    "syslog.get_servers": "services",
    "snmp.get_community": "services",
    "port_security.list": "port_security",
    "qos.list": "policies",
    "security.get_aaa": "aaa",
    "span.list": "sessions",
    "dot1x.list": "sessions",
    "interface.get_transceiver": "transceivers",
    "vtp.get": "vtp",
    "etherchannel.list": "bundles",
    "acl.list": "acls",
    "vrf.list": "vrfs",
    "license.get": "license",
    "firewall.policy.list": "firewall_policies",
}


async def _dispatch_read(
    driver: DeviceDriver, device: Device, capability_name: str, params: BaseModel
) -> CapabilityResult:
    method_name = _WAVE1_DISPATCH.get(capability_name)
    if method_name is None:
        raise NetcomplyError(
            f"Capability {capability_name} has no executor in this build.",
            code=capability_registry.ErrorCode.UNSUPPORTED_CAPABILITY,
            http_status=422,
        )
    method = getattr(driver, method_name, None)
    if method is None:
        raise NetcomplyError(
            f"Driver does not implement {method_name} for {capability_name}.",
            code=capability_registry.ErrorCode.UNSUPPORTED_CAPABILITY,
            http_status=422,
        )

    kwargs = _call_kwargs(capability_name, params)
    data = await method(**kwargs)

    if capability_name == "config.diff":
        return CapabilityResult(
            capability=capability_name,
            device_id=str(device.id),
            status=CapabilityResultStatus.SUCCESS,
            data=data if isinstance(data, dict) else {"diff": data},
        )

    if capability_name == "interface.summary":
        assert isinstance(params, capability_registry.InterfaceSummaryParams)
        if params.errors_only:
            data = [row for row in data if row.total_errors > 0]

    key = _RESULT_KEYS.get(capability_name, "items")
    return CapabilityResult(
        capability=capability_name,
        device_id=str(device.id),
        status=CapabilityResultStatus.SUCCESS,
        data={key: [_dump(item) for item in data] if isinstance(data, list) else _dump(data)},
    )


def _call_kwargs(capability_name: str, params: BaseModel) -> dict:
    from app.capabilities.registry import (
        AclListParams,
        ArpListParams,
        LogsParams,
        MacListParams,
        RoutingNeighborsParams,
    )

    if isinstance(params, MacListParams):
        return {
            "mac_address": params.mac_address,
            "vlan": params.vlan,
            "interface": params.interface,
        }
    if isinstance(params, ArpListParams):
        return {"ip_address": params.ip_address}
    if isinstance(params, RoutingNeighborsParams):
        return {"protocol": params.protocol}
    if isinstance(params, LogsParams):
        return {"count": params.count, "severity": params.severity}
    if isinstance(params, AclListParams):
        return {"name": params.name}
    return {}


def _dump(model: Any) -> dict[str, Any]:
    if isinstance(model, BaseModel):
        return model.model_dump()
    if is_dataclass(model) and not isinstance(model, type):
        return asdict(model)
    return dict(model)


async def _unused_ports(session: AsyncSession, device: Device, min_days: int) -> CapabilityResult:
    """DB-driven capability: find access ports continuously down for min_days.

    Evidence honesty (PRD §25): results are only as strong as collection
    coverage. If we've watched the device less than min_days, results carry a
    warning and evidence_days reflects actual coverage.
    """
    from datetime import timedelta

    from sqlalchemy import func, select

    from app.models.history import InterfaceStateCurrent

    now = datetime.now(UTC)
    cutoff = now - timedelta(days=min_days)

    # Per-device coverage: how long we have observed THIS device. Evidence is
    # per-device (PRD §25) — a freshly onboarded device has no long history
    # regardless of how long Netcomply has watched the rest of the network.
    first_seen = (
        await session.execute(
            select(func.min(InterfaceStateCurrent.first_seen_at)).where(
                InterfaceStateCurrent.device_id == device.id
            )
        )
    ).scalar_one_or_none()
    coverage_days = 0.0
    if first_seen is not None:
        coverage_days = max(0.0, (now - first_seen).total_seconds() / 86400)

    rows = (
        (
            await session.execute(
                select(InterfaceStateCurrent)
                .where(
                    InterfaceStateCurrent.device_id == device.id,
                    InterfaceStateCurrent.oper_status == "down",
                    InterfaceStateCurrent.state_since <= cutoff,
                    InterfaceStateCurrent.is_uplink.is_(False),
                    InterfaceStateCurrent.is_port_channel_member.is_(False),
                )
                .order_by(InterfaceStateCurrent.interface_name)
            )
        )
        .scalars()
        .all()
    )

    interfaces = [
        {
            "name": r.interface_name,
            "short_name": r.short_name,
            "description": r.description,
            "admin_status": r.admin_status,
            "oper_status": r.oper_status,
            "mode": r.mode,
            "access_vlan": r.access_vlan,
            "state_since": r.state_since.isoformat(),
            "down_days": round((now - r.state_since).total_seconds() / 86400, 2),
        }
        for r in rows
        # access ports and unclassified switchports only
        if r.mode in (None, "access")
    ]

    warnings = []
    if coverage_days < min_days:
        warnings.append(
            f"Evidence covers {coverage_days:.1f} days, less than the requested {min_days}. "
            "Results reflect only what has actually been observed."
        )

    return CapabilityResult(
        capability="interface.unused_ports",
        device_id=str(device.id),
        status=CapabilityResultStatus.SUCCESS,
        data={
            "interfaces": interfaces,
            "evidence": {
                "min_days": min_days,
                "coverage_days": round(coverage_days, 2),
                "coverage_complete": coverage_days >= min_days,
            },
            "warnings": warnings,
        },
    )
