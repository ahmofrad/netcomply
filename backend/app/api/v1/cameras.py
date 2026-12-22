"""Camera/NVR fleet health, history, reports, links, thresholds, and cooldowns."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, require
from app.core.enums import AuditEventType
from app.core.errors import NotFoundError, ValidationFailedError
from app.database.session import get_db
from app.execution.runner import get_runner
from app.inventory import camera_config, camera_service
from app.inventory.collection_service import CollectionService
from app.inventory.service import InventoryService
from app.models.cameras import CameraHostCooldown

router = APIRouter(prefix="/cameras", tags=["cameras"])


class CameraSweepIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str | None = None
    site: str | None = None
    device_types: list[Literal["camera", "nvr"]] | None = None
    device_ids: list[uuid.UUID] | None = Field(default=None, max_length=500)


class CameraThresholdIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_id: uuid.UUID | None = None
    site_id: uuid.UUID | None = None
    cert_warning_days: float | None = Field(default=None, ge=0)
    storage_min_free_percent: float | None = Field(default=None, ge=0, le=100)
    clock_drift_seconds: float | None = Field(default=None, ge=0)
    cpu_warn_percent: float | None = Field(default=None, ge=0, le=100)
    memory_warn_percent: float | None = Field(default=None, ge=0, le=100)
    retention_warn_days: float | None = Field(default=None, ge=0)


@router.get("/health")
async def camera_health(
    status: Literal["ok", "warning", "critical", "unknown"] | None = None,
    site: str | None = None,
    role: str | None = None,
    unread_only: bool = False,
    search: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.read")),
):
    """Fleet view of camera/NVR observations with checks, changes, and context."""
    return await camera_service.camera_fleet_health(
        session,
        status=status,
        site=site,
        role=role,
        unread_only=unread_only,
        search=search,
        limit=limit,
        offset=offset,
    )


@router.post("/sweep", status_code=202)
async def sweep_cameras(
    payload: CameraSweepIn | None = None,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.test")),
):
    """Queue a bounded camera/NVR sweep for all, a site, or selected devices."""
    body = payload.model_dump(mode="json", exclude_none=True) if payload else {}
    filters: dict = {"device_types": body.get("device_types") or ["camera", "nvr"]}
    if body.get("role"):
        filters["role"] = body["role"]
    if body.get("site"):
        filters["site"] = body["site"]
    if body.get("device_ids"):
        filters["device_ids"] = [str(item) for item in body["device_ids"]]
    run = await CollectionService(session, get_runner()).request_run(
        trigger="manual", actor=current, filters=filters
    )
    return {"id": str(run.id), "status": "QUEUED"}


@router.get("/unread-report")
async def camera_unread_report(
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.read")),
):
    return await camera_service.camera_unread_report(session)


@router.get("/links")
async def camera_links(
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.read")),
):
    return await camera_service.camera_links_overview(session)


@router.post("/links/{link_id}/confirm")
async def confirm_camera_link(
    link_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.update")),
):
    try:
        link = await camera_service.confirm_camera_link(session, link_id)
    except ValueError as exc:
        raise NotFoundError(str(exc)) from exc
    await session.commit()
    return {
        "id": str(link.id),
        "status": link.status,
        "camera_id": str(link.camera_id),
        "nvr_id": str(link.nvr_id),
    }


@router.delete("/links/{link_id}", status_code=204)
async def dismiss_camera_link(
    link_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.update")),
):
    try:
        await camera_service.dismiss_camera_link(session, link_id)
    except ValueError as exc:
        raise ValidationFailedError(str(exc)) from exc
    await session.commit()
    return None


@router.get("/thresholds")
async def get_camera_thresholds(
    device_id: uuid.UUID | None = None,
    site_id: uuid.UUID | None = None,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.read")),
):
    try:
        return await camera_config.camera_threshold_response(
            session, device_id=device_id, site_id=site_id
        )
    except ValueError as exc:
        raise ValidationFailedError(str(exc)) from exc


@router.put("/thresholds")
async def put_camera_thresholds(
    payload: CameraThresholdIn,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.update")),
):
    values = payload.model_dump(exclude={"device_id", "site_id"}, exclude_none=True)
    if payload.device_id is not None and payload.site_id is not None:
        raise ValidationFailedError("Use either device_id or site_id, not both.")
    try:
        result = await camera_config.set_camera_thresholds(
            session,
            device_id=payload.device_id,
            site_id=payload.site_id,
            values=values,
        )
    except ValueError as exc:
        raise ValidationFailedError(str(exc)) from exc
    await session.commit()
    return result


@router.get("/cooldowns")
async def get_camera_cooldowns(
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.read")),
):
    return {"items": await camera_config.list_camera_cooldowns(session)}


@router.delete("/cooldowns/{host}", status_code=204)
async def clear_camera_cooldown(
    host: str,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.update")),
):
    key = host.lower().strip()
    row = await session.get(CameraHostCooldown, key)
    if row is None:
        raise NotFoundError("Camera cooldown not found.")
    await session.execute(delete(CameraHostCooldown).where(CameraHostCooldown.host == key))
    from app.audit.service import AuditService

    await AuditService(session).record(
        AuditEventType.CAMERA_AUTH_COOLDOWN,
        actor_user_id=current.id,
        metadata={"host": key, "action": "cleared"},
    )
    await session.commit()
    return None


@router.get("/devices/{device_id}/history")
async def camera_history(
    device_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=100),
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.read")),
):
    device = await InventoryService(session).get_device(device_id)
    return {
        "device_id": str(device.id),
        "hostname": device.hostname,
        "items": await camera_service.camera_history(session, device.id, limit=limit),
    }
