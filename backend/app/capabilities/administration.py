"""Persisted descriptions and base-risk policy for registered capabilities.

Executable definitions and approval policy stay immutable in the registry.
Overrides affect only new planning decisions and catalog display; historical
plans and AI instruction prompts are never changed by administrator text.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.capabilities import registry
from app.capabilities.registry import Capability
from app.core.enums import AuditEventType, RiskLevel
from app.core.errors import ErrorCode, NetcomplyError
from app.models.capabilities import CapabilityMetadataOverride


def serialize(
    capability: Capability, override: CapabilityMetadataOverride | None = None
) -> dict[str, Any]:
    """The API exposes policy provenance without allowing executable edits."""
    effective = apply_override(capability, override)
    return {
        "name": capability.name,
        "version": capability.version,
        "description": effective.description,
        "operation_type": capability.operation_type,
        "access": capability.access,
        "risk": effective.risk.value,
        "permission": capability.permission,
        "approval_required": effective.approval_required,
        "supported_platforms": sorted(capability.supported_platforms),
        "customized": override is not None,
        "default": {
            "description": capability.description,
            "risk": capability.risk.value,
            "approval_required": capability.approval_required,
        },
        "updated_at": override.updated_at.isoformat() if override is not None else None,
    }


def apply_override(
    capability: Capability, override: CapabilityMetadataOverride | None
) -> Capability:
    if override is None:
        return capability
    if override.capability_name != capability.name:
        raise NetcomplyError(
            "Capability metadata identity mismatch.", code=ErrorCode.INTERNAL_ERROR
        )
    try:
        risk = RiskLevel(override.risk)
    except ValueError as exc:
        raise NetcomplyError(
            "Stored capability risk is invalid; restore the capability defaults.",
            code=ErrorCode.INTERNAL_ERROR,
        ) from exc
    return replace(
        capability,
        description=override.description,
        risk=risk,
        # The execution approval gate is structural. This is catalog metadata
        # only; both read and write defaults remain approval-free / mandatory.
        approval_required=capability.approval_required,
    )


class CapabilityAdministration:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.audit = AuditService(session)

    async def list_capabilities(self) -> list[dict[str, Any]]:
        result = await self.session.execute(select(CapabilityMetadataOverride))
        overrides = {item.capability_name: item for item in result.scalars().all()}
        return [
            serialize(capability, overrides.get(capability.name))
            for capability in registry.all_capabilities()
        ]

    async def _lock(self) -> None:
        # Serialize restore against single-row edits and concurrent policy reads
        # within the transaction; no device lock or execution lock is involved.
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:identity, 0))"),
            {"identity": "netcomply:capability-metadata"},
        )

    async def update(
        self,
        name: str,
        *,
        actor_id: uuid.UUID | None,
        description: str | None,
        risk: RiskLevel | None,
        expected_updated_at: datetime | None,
        timestamp_supplied: bool = False,
    ) -> dict[str, Any]:
        capability = registry.get(name)  # unknown operations can never be inserted
        await self._lock()
        current = (
            await self.session.execute(
                select(CapabilityMetadataOverride)
                .where(CapabilityMetadataOverride.capability_name == name)
                .with_for_update()
            )
        ).scalar_one_or_none()
        current_timestamp = current.updated_at.isoformat() if current is not None else None
        if current is not None and not timestamp_supplied:
            raise NetcomplyError(
                "Supply the current updated_at token before changing this capability.",
                code=ErrorCode.TASK_STATE_CONFLICT,
                http_status=409,
            )
        if (current.updated_at if current is not None else None) != expected_updated_at:
            raise NetcomplyError(
                "This capability was changed by another administrator. Reload it before saving.",
                code=ErrorCode.TASK_STATE_CONFLICT,
                http_status=409,
            )
        next_description = (
            description
            if description is not None
            else (current.description if current is not None else capability.description)
        )
        next_risk = (
            risk.value
            if risk is not None
            else (current.risk if current is not None else capability.risk.value)
        )
        is_default = (
            next_description == capability.description and next_risk == capability.risk.value
        )
        if current is None and is_default:
            return serialize(capability)
        now = datetime.now(UTC)
        if is_default:
            if current is not None:
                await self.session.delete(current)
            override = None
        elif current is None:
            override = CapabilityMetadataOverride(
                capability_name=name,
                description=next_description,
                risk=next_risk,
                updated_at=now,
                updated_by=actor_id,
            )
            self.session.add(override)
        else:
            current.description = next_description
            current.risk = next_risk
            current.updated_at = now
            current.updated_by = actor_id
            override = current
        await self.session.flush()
        await self.audit.record(
            AuditEventType.CAPABILITY_UPDATED,
            actor_user_id=actor_id,
            metadata={
                "capability": name,
                "restored_default": is_default,
                "before": {
                    "description": current.description,
                    "risk": current.risk,
                    "updated_at": current_timestamp,
                }
                if current is not None
                else None,
                "after": {
                    "description": next_description,
                    "risk": next_risk,
                    "approval_required": capability.approval_required,
                },
            },
        )
        return serialize(capability, override)

    async def restore_defaults(self, *, actor_id: uuid.UUID | None) -> list[dict[str, Any]]:
        await self._lock()
        result = await self.session.execute(
            delete(CapabilityMetadataOverride).returning(CapabilityMetadataOverride.capability_name)
        )
        names = sorted(result.scalars().all())
        if not names:
            return [serialize(capability) for capability in registry.all_capabilities()]
        await self.audit.record(
            AuditEventType.CAPABILITY_DEFAULTS_RESTORED,
            actor_user_id=actor_id,
            metadata={"capabilities": names, "restored_count": len(names)},
        )
        return [serialize(capability) for capability in registry.all_capabilities()]


async def apply_metadata(session: AsyncSession, capabilities: list[Capability]) -> list[Capability]:
    """Resolve planning metadata in the same transaction as the new plan."""
    if not capabilities:
        return []
    result = await session.execute(
        select(CapabilityMetadataOverride).where(
            CapabilityMetadataOverride.capability_name.in_(
                [capability.name for capability in capabilities]
            )
        )
    )
    overrides = {item.capability_name: item for item in result.scalars().all()}
    return [
        apply_override(capability, overrides.get(capability.name)) for capability in capabilities
    ]
