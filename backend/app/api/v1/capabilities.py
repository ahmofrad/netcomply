"""Capability catalog endpoint (API.md §17)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.capabilities import registry as capability_registry
from app.core.auth import CurrentUser, require

router = APIRouter(prefix="/capabilities", tags=["capabilities"])


@router.get("")
async def list_capabilities(current: CurrentUser = Depends(require("task.read"))) -> dict:
    return {
        "items": [
            {
                "name": c.name,
                "version": c.version,
                "description": c.description,
                "operation_type": c.operation_type,
                "access": c.access,
                "risk": c.risk.value,
                "approval_required": c.approval_required,
                "supported_platforms": sorted(c.supported_platforms),
            }
            for c in capability_registry.all_capabilities()
        ]
    }
