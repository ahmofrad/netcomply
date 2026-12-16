"""Capability catalog and admin-only metadata policy (API.md §17)."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.capabilities.administration import CapabilityAdministration
from app.core.auth import CurrentUser, require
from app.core.enums import RiskLevel
from app.core.errors import ValidationFailedError
from app.database.session import get_db

router = APIRouter(prefix="/capabilities", tags=["capabilities"])


class CapabilityMetadataUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str | None = Field(default=None, min_length=1, max_length=500)
    risk: RiskLevel | None = None
    # A missing value means an uncustomized row. Null restores that same row.
    updated_at: datetime | None = None


@router.get("")
async def list_capabilities(
    current: CurrentUser = Depends(require("task.read")),
    session: AsyncSession = Depends(get_db),
) -> dict:
    return {"items": await CapabilityAdministration(session).list_capabilities()}


@router.patch("/{name}")
async def update_capability(
    name: str,
    payload: CapabilityMetadataUpdate,
    current: CurrentUser = Depends(require("capability.manage")),
    session: AsyncSession = Depends(get_db),
) -> dict:
    if not payload.model_fields_set - {"updated_at"}:
        raise ValidationFailedError("Provide at least one metadata field to update.")
    item = await CapabilityAdministration(session).update(
        name,
        actor_id=current.id,
        description=payload.description,
        risk=payload.risk,
        expected_updated_at=payload.updated_at,
        timestamp_supplied="updated_at" in payload.model_fields_set,
    )
    await session.commit()
    return item


@router.post("/restore-defaults")
async def restore_capability_defaults(
    current: CurrentUser = Depends(require("capability.manage")),
    session: AsyncSession = Depends(get_db),
) -> dict:
    items = await CapabilityAdministration(session).restore_defaults(actor_id=current.id)
    await session.commit()
    return {"items": items}
