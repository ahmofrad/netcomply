"""Collection endpoints: manual sweep trigger + status (v0.2).

Manual triggers are useful for dogfooding and tests; the scheduled loop runs
on NETCOMPLY_COLLECTION_INTERVAL_SECONDS regardless.
"""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, require
from app.database.session import get_db
from app.execution.runner import get_runner
from app.inventory.collection_service import CollectionService

router = APIRouter(prefix="/collection", tags=["collection"])


class CollectionRunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_types: list[Literal["camera", "nvr"]] | None = None
    role: str | None = None
    site: str | None = None
    device_ids: list[uuid.UUID] | None = Field(default=None, max_length=500)


@router.post("/run", status_code=202)
async def trigger_collection(
    payload: CollectionRunIn | None = None,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.test")),
):
    """Queue one collection sweep without blocking the request on devices.

    A camera/NVR sweep can be narrowed by role or site. With no body the
    normal inventory sweep runs for every enabled device.
    """
    filters = (
        payload.model_dump(mode="json", exclude_none=True) if payload is not None else None
    )
    run = await CollectionService(session, get_runner()).request_run(
        trigger="manual", actor=current, filters=filters or None
    )
    return {"id": str(run.id), "status": "QUEUED"}


@router.get("/status")
async def collection_status(
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.read")),
):
    """Active and latest inventory sweep, excluding device-scoped observations."""
    service = CollectionService(session, get_runner())
    active = await service.active()
    latest = await service.latest()
    if latest is None and active is None:
        return {"status": "never_run"}

    def summary(run):
        return {
            "id": str(run.id),
            "started_at": run.started_at.isoformat(),
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            "trigger": run.trigger,
            "devices_total": run.devices_total,
            "devices_succeeded": run.devices_succeeded,
            "devices_failed": run.devices_failed,
            "devices_partial": run.devices_partial,
        }

    return {
        "status": "running" if active is not None else "ok",
        "active_run": summary(active) if active is not None else None,
        "last_run": summary(latest) if latest is not None else None,
    }
