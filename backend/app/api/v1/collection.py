"""Collection endpoints: manual sweep trigger + status (v0.2).

Manual triggers are useful for dogfooding and tests; the scheduled loop runs
on NETCOMPLY_COLLECTION_INTERVAL_SECONDS regardless.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, require
from app.database.session import get_db
from app.inventory.collector import StateCollector
from app.models.history import CollectionRun

router = APIRouter(prefix="/collection", tags=["collection"])


@router.post("/run", status_code=202)
async def trigger_collection(
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.test")),
):
    """Run one collection sweep now (manual trigger)."""
    run = await StateCollector(session).collect_all(trigger="manual")
    return {
        "id": str(run.id),
        "devices_total": run.devices_total,
        "devices_succeeded": run.devices_succeeded,
        "devices_failed": run.devices_failed,
    }


@router.get("/status")
async def collection_status(
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.read")),
):
    """Latest sweep summary — evidence coverage for time-based queries."""
    result = await session.execute(
        select(CollectionRun)
        .where(CollectionRun.finished_at.is_not(None))
        .order_by(CollectionRun.started_at.desc())
        .limit(1)
    )
    run = result.scalar_one_or_none()
    if run is None:
        return {"status": "never_run"}
    return {
        "status": "ok",
        "last_run": {
            "id": str(run.id),
            "started_at": run.started_at.isoformat(),
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            "trigger": run.trigger,
            "devices_total": run.devices_total,
            "devices_succeeded": run.devices_succeeded,
            "devices_failed": run.devices_failed,
        },
    }
