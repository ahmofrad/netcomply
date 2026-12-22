"""Capability executor: normalized capability dispatch into drivers.

Read capabilities only. Write capabilities require the planning path and are
never dispatched here.
"""

from __future__ import annotations

import difflib
import hashlib
import uuid
from dataclasses import asdict, is_dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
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
    if capability_name == "camera.get_checks":
        if session is None:
            raise NetcomplyError(
                "camera.get_checks requires a database session.",
                code=capability_registry.ErrorCode.INTERNAL_ERROR,
            )
        return await _camera_checks(session, device)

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
        command = validate_show_command(params.command, platform=device.platform.lower())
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
        commands = [
            validate_diagnostic_command(c, platform=device.platform.lower())
            for c in params.commands
        ]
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
        # RouterOS export snapshots are stored redacted so a later drift view
        # cannot expose credentials. Other platforms keep the existing path.
        routeros = device.platform.lower() == "routeros"
        stored = redact_text(config) if routeros else config
        snapshot = Snapshot(
            device_id=device.id,
            task_id=task_id,
            snapshot_type=SnapshotType.CONFIG_BACKUP.value,
            resource_type="device",
            resource_id=device.hostname,
            captured_at=datetime.now(UTC),
            data_json={"config": stored, **({"redacted": True} if routeros else {})},
            content_hash=hashlib.sha256(stored.encode()).hexdigest(),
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
                "bytes": len(stored),
            },
        )

    if capability_name == "config.drift":
        if session is None:
            raise NetcomplyError(
                "config.drift requires a database session.",
                code=capability_registry.ErrorCode.INTERNAL_ERROR,
            )
        return await _config_drift(session, device)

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
    "system.get_health": "get_health",
    "routing.get_routes": "get_routes",
    "routing.get_neighbors": "get_routing_neighbors",
    "dhcp.get_bindings": "get_dhcp_bindings",
    "redundancy.list": "get_redundancy",
    "config.diff": "get_config_diff",
    "ip.address.list": "list_ip_addresses",
    "firewall.filter.list": "list_firewall_filter",
    "firewall.nat.list": "list_firewall_nat",
    "bridge.host.list": "list_bridge_hosts",
    "system.get_services": "list_services",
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
    "vdom.list": "list_vdoms",
    "ha.status": "get_ha_status",
    "firewall.session.list": "get_firewall_sessions",
    "firewall.policy.lookup": "lookup_firewall_policy",
    "vpn.ipsec.list": "get_ipsec_tunnels",
    "firewall.vip.list": "get_vips",
    "firewall.service.list": "get_firewall_services",
    "fortimanager.adom.list": "list_adoms",
    "fortimanager.device.list": "list_managed_devices",
    "fortimanager.package.list": "list_packages",
    "fortimanager.install.preview": "install_preview",
    "fortianalyzer.device.list": "list_logging_devices",
    "fortianalyzer.logs.search": "search_logs",
    "fmc.device.list": "list_managed_devices",
    "waf.virtual_server.list": "list_waf_virtual_servers",
    "waf.server_pool.list": "list_waf_server_pools",
    "waf.policy.list": "get_waf_policies",
    "waf.cert.list": "list_waf_certs",
    "waf.logs.attack": "get_waf_attack_logs",
    "waf.logs.traffic": "get_waf_traffic_logs",
    "waf.ip_list.list": "get_waf_ip_list",
    "storage.get_health": "get_health",
    "storage.list_pools": "list_pools",
    "storage.list_volumes": "list_volumes",
    "storage.list_disks": "list_disks",
    "camera.get_health": "get_health",
    "camera.list_streams": "list_streams",
    "camera.list_storage": "list_storage",
    "camera.get_recording": "get_recording",
    "camera.list_channels": "list_channels",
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
    "system.get_health": "health",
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
    "vdom.list": "vdoms",
    "ha.status": "ha_status",
    "firewall.session.list": "firewall_sessions",
    "firewall.policy.lookup": "policy_lookup",
    "vpn.ipsec.list": "vpn_tunnels",
    "firewall.vip.list": "vips",
    "firewall.service.list": "firewall_services",
    "fortimanager.adom.list": "fmg_adoms",
    "fortimanager.device.list": "fmg_devices",
    "fortimanager.package.list": "fmg_packages",
    "fortimanager.install.preview": "fmg_install_preview",
    "fortianalyzer.device.list": "faz_devices",
    "fortianalyzer.logs.search": "faz_logs",
    "fmc.device.list": "fmc_devices",
    "waf.virtual_server.list": "waf_virtual_servers",
    "waf.server_pool.list": "waf_server_pools",
    "waf.policy.list": "waf_policies",
    "waf.cert.list": "waf_certs",
    "waf.logs.attack": "waf_attack_logs",
    "waf.logs.traffic": "waf_traffic_logs",
    "waf.ip_list.list": "waf_ip_lists",
    "storage.get_health": "health",
    "storage.list_pools": "pools",
    "storage.list_volumes": "volumes",
    "storage.list_disks": "disks",
    "camera.get_health": "camera_health",
    "camera.list_streams": "camera_streams",
    "camera.list_storage": "camera_storage",
    "camera.get_recording": "camera_recording",
    "camera.list_channels": "camera_channels",
    "ip.address.list": "ip_addresses",
    "firewall.filter.list": "filter_rules",
    "firewall.nat.list": "nat_rules",
    "bridge.host.list": "bridge_hosts",
    "system.get_services": "services",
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
    result_data: dict[str, Any] = {
        key: [_dump(item) for item in data] if isinstance(data, list) else _dump(data)
    }
    if capability_name.startswith("camera."):
        result_data["unread"] = list(getattr(driver, "last_unread", []))
    return CapabilityResult(
        capability=capability_name,
        device_id=str(device.id),
        status=CapabilityResultStatus.SUCCESS,
        data=result_data,
    )


def _call_kwargs(capability_name: str, params: BaseModel) -> dict:
    from app.capabilities.registry import (
        AclListParams,
        ArpListParams,
        FirewallPolicyListParams,
        FirewallPolicyLookupParams,
        FirewallSessionListParams,
        FortiAdomParams,
        FortiAnalyzerLogSearchParams,
        FortiManagerInstallPreviewParams,
        LogsParams,
        MacListParams,
        OptionalVdomParams,
        RoutingNeighborsParams,
        WafIpListParams,
        WafLogParams,
        WafServerPoolListParams,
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
    if isinstance(params, OptionalVdomParams):
        return {"vdom": params.vdom} if params.vdom is not None else {}
    if isinstance(params, FirewallPolicyListParams):
        return params.model_dump(exclude_none=True)
    if isinstance(params, FirewallSessionListParams):
        return params.model_dump(exclude_none=True)
    if isinstance(params, FirewallPolicyLookupParams):
        return params.model_dump(exclude_none=True)
    if isinstance(params, FortiAdomParams):
        return {"adom": params.adom}
    if isinstance(params, FortiManagerInstallPreviewParams):
        return params.model_dump(exclude_none=True)
    if isinstance(params, FortiAnalyzerLogSearchParams):
        return {
            "adom": params.adom,
            "logtype": params.logtype,
            "filter_expr": params.filter,
            "limit": params.limit,
        }
    if isinstance(params, WafServerPoolListParams):
        return {"pool_name": params.pool_name} if params.pool_name else {}
    if isinstance(params, WafLogParams):
        return params.model_dump(exclude_none=True)
    if isinstance(params, WafIpListParams):
        return {"list_name": params.list_name}
    return {}


def _dump(model: Any) -> dict[str, Any]:
    if isinstance(model, BaseModel):
        return model.model_dump()
    if is_dataclass(model) and not isinstance(model, type):
        return asdict(model)
    return dict(model)


_MAX_DRIFT_LINES = 200
_MAX_DRIFT_CHARS = 16000


async def _camera_checks(session: AsyncSession, device: Device) -> CapabilityResult:
    from app.inventory.camera_service import camera_impact, latest_camera_observation

    observation = await latest_camera_observation(session, device.id)
    impact = await camera_impact(session, device)
    if observation is None:
        return CapabilityResult(
            capability="camera.get_checks",
            device_id=str(device.id),
            status=CapabilityResultStatus.SUCCESS,
            data={
                "available": False,
                "observed_at": None,
                "checks": [],
                "unread": [],
                "impact": impact,
                "message": (
                    "No camera observation is stored yet. Run a collection sweep first."
                ),
            },
        )
    return CapabilityResult(
        capability="camera.get_checks",
        device_id=str(device.id),
        status=CapabilityResultStatus.SUCCESS,
        data={
            "available": True,
            "observed_at": observation.observed_at.isoformat(),
            "health": observation.health_json or {},
            "checks": observation.checks_json or [],
            "unread": observation.unread_json or [],
            "impact": impact,
        },
    )


async def _config_drift(session: AsyncSession, device: Device) -> CapabilityResult:
    """Compare the two most recent stored config export snapshots."""
    snapshots = list(
        (
            await session.execute(
                select(Snapshot)
                .where(
                    Snapshot.device_id == device.id,
                    Snapshot.snapshot_type == SnapshotType.CONFIG_BACKUP.value,
                    Snapshot.resource_type == "device",
                )
                .order_by(Snapshot.captured_at.desc(), Snapshot.id.desc())
                .limit(2)
            )
        )
        .scalars()
        .all()
    )
    if not snapshots:
        return CapabilityResult(
            capability="config.drift",
            device_id=str(device.id),
            status=CapabilityResultStatus.SUCCESS,
            data={
                "available": False,
                "changed": False,
                "baseline": False,
                "message": "No configuration snapshots stored yet.",
            },
        )
    current = snapshots[0]
    current_config = str(
        current.data_json.get("config", "") if isinstance(current.data_json, dict) else ""
    )
    base = {
        "available": True,
        "current_snapshot_id": str(current.id),
        "current_captured_at": current.captured_at.isoformat(),
        "config_redacted": True,
    }
    if len(snapshots) == 1:
        return CapabilityResult(
            capability="config.drift",
            device_id=str(device.id),
            status=CapabilityResultStatus.SUCCESS,
            data={
                **base,
                "changed": False,
                "baseline": True,
                "previous_snapshot_id": None,
                "previous_captured_at": None,
                "added_lines": 0,
                "removed_lines": 0,
                "diff": "",
                "truncated": False,
                "message": "First configuration snapshot stored.",
            },
        )
    previous = snapshots[1]
    previous_config = str(
        previous.data_json.get("config", "")
        if isinstance(previous.data_json, dict)
        else ""
    )
    diff_lines = list(
        difflib.unified_diff(
            previous_config.splitlines(),
            current_config.splitlines(),
            fromfile=f"snapshot-{str(previous.id)[:8]}",
            tofile=f"snapshot-{str(current.id)[:8]}",
            lineterm="",
            n=2,
        )
    )
    added = sum(
        1 for line in diff_lines if line.startswith("+") and not line.startswith("+++")
    )
    removed = sum(
        1 for line in diff_lines if line.startswith("-") and not line.startswith("---")
    )
    truncated = len(diff_lines) > _MAX_DRIFT_LINES
    diff_text = "\n".join(diff_lines[:_MAX_DRIFT_LINES])
    if len(diff_text) > _MAX_DRIFT_CHARS:
        diff_text = diff_text[:_MAX_DRIFT_CHARS]
        truncated = True
    return CapabilityResult(
        capability="config.drift",
        device_id=str(device.id),
        status=CapabilityResultStatus.SUCCESS,
        data={
            **base,
            "changed": bool(diff_lines),
            "baseline": False,
            "previous_snapshot_id": str(previous.id),
            "previous_captured_at": previous.captured_at.isoformat(),
            "added_lines": added,
            "removed_lines": removed,
            "diff": diff_text,
            "truncated": truncated,
        },
    )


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
