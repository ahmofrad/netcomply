"""Permission-filtered registered capability metadata; never vendor commands."""

from __future__ import annotations

from app.capabilities import registry
from app.mcp.tools.serialization import _safe


async def catalog(*, platform: str | None = None, actor, session) -> dict[str, object]:
    items = [
        {
            "name": capability.name,
            "version": capability.version,
            "description": capability.description,
            "operation_type": capability.operation_type,
            "access": capability.access,
            "risk": capability.risk.value,
            "permission": capability.permission,
            "approval_required": capability.approval_required,
            "supported_platforms": sorted(capability.supported_platforms),
            "parameters": capability.parameters_model.model_json_schema(),
        }
        for capability in registry.all_capabilities()
        if capability.permission in actor.permissions
        and (platform is None or platform.lower() in capability.supported_platforms)
    ]
    return _safe(
        {
            "items": items[:100],
            "items_truncated": max(0, len(items) - 100),
        }
    )
