"""Capability executor: normalized capability dispatch into drivers.

Read capabilities only. Write capabilities require the planning path and are
never dispatched here.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.capabilities import registry as capability_registry
from app.capabilities.cli_policy import validate_show_command
from app.core.enums import CapabilityResultStatus, SnapshotType
from app.core.errors import NetcomplyError
from app.core.security import redact_text
from app.devices.base.driver import CapabilityResult, DeviceDriver
from app.models.execution import Snapshot
from app.models.inventory import Device


async def execute_read_capability(
    driver: DeviceDriver,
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
    params = capability_registry.validate_parameters(capability_name, parameters)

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
        command = validate_show_command(params.command)
        output = await driver.run_show(command)
        return CapabilityResult(
            capability=capability_name,
            device_id=str(device.id),
            status=CapabilityResultStatus.SUCCESS,
            data={"command": command, "output": redact_text(output)},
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

    # Registered read capability without an executor implementation yet.
    raise NetcomplyError(
        f"Capability {capability_name} has no executor in this build.",
        code=capability_registry.ErrorCode.UNSUPPORTED_CAPABILITY,
        http_status=422,
    )


def _dump(model: Any) -> dict[str, Any]:
    if isinstance(model, BaseModel):
        return model.model_dump()
    return dict(model)
