"""Inventory API routes (API.md §9)."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import (
    DeviceCreate,
    DeviceListOut,
    DeviceOut,
    DeviceUpdate,
    HostKeyOut,
    Page,
    SiteCreate,
    SiteOut,
    SiteUpdate,
    TaskOut,
)
from app.core.auth import CurrentUser, require
from app.core.idempotency import idempotency_lookup, idempotency_store
from app.core.ratelimit import rate_limit
from app.database.session import get_db
from app.inventory.service import InventoryService
from app.models.inventory import Device
from app.models.tasks import Task

router = APIRouter(prefix="/devices", tags=["devices"])
sites_router = APIRouter(prefix="/sites", tags=["sites"])


def _serialize_device(device: Device) -> DeviceOut:
    return DeviceOut(
        id=str(device.id),
        hostname=device.hostname,
        management_ip=str(device.management_ip),
        vendor=device.vendor,
        platform=device.platform,
        model=device.model,
        serial_number=device.serial_number,
        os_version=device.os_version,
        device_type=device.device_type,
        role=device.role,
        vdom=getattr(device, "vdom", None),
        site=(
            SiteOut(
                id=str(device.site.id),
                name=device.site.name,
                description=device.site.description,
            )
            if device.site
            else None
        ),
        tags=[t.name for t in device.tags],
        transport={"type": device.transport_type, "port": device.transport_port},
        credential_profile_id=(
            str(device.credential_profile_id) if device.credential_profile_id else None
        ),
        enabled=device.enabled,
        protected=device.protected,
        protected_reason=device.protected_reason,
        connectivity_status=device.connectivity_status,
        last_seen_at=device.last_seen_at.isoformat() if device.last_seen_at else None,
        created_at=device.created_at.isoformat() if device.created_at else None,
    )


def _serialize_task(task: Task) -> TaskOut:
    return TaskOut(
        id=str(task.id),
        task_type=task.task_type,
        status=task.status,
        error_code=task.error_code,
        error_message=task.error_message,
        created_at=task.created_at.isoformat() if task.created_at else None,
        completed_at=task.completed_at.isoformat() if task.completed_at else None,
    )


@router.post("", status_code=201, response_model=DeviceOut)
async def create_device(
    payload: DeviceCreate,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.create")),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    body = payload.model_dump(mode="json")
    replay = await idempotency_lookup(session, current, "devices.create", idempotency_key, body)
    if replay is not None:
        return replay
    service = InventoryService(session)
    device = await service.create_device(payload.model_dump())
    out = _serialize_device(device).model_dump(mode="json")
    await idempotency_store(session, current, "devices.create", idempotency_key, body, out)
    await session.commit()
    return out


class NetboxImportPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_kind: Literal[
        "switch", "firewall", "ftd", "server", "storage", "router", "camera", "nvr"
    ] = "switch"


class NetboxImportConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preview_id: uuid.UUID


@router.post("/netbox-import/preview", status_code=202, response_model=TaskOut)
async def preview_netbox_import(
    payload: NetboxImportPreview | None = None,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.create")),
    _limit: None = Depends(rate_limit("mcp.invoke", per_minute=20)),
):
    from app.execution.runner import get_runner
    from app.inventory.netbox_import_tasks import create_netbox_import_task

    task = await create_netbox_import_task(
        session,
        get_runner(),
        current,
        device_kind=payload.device_kind if payload is not None else "switch",
    )
    return _serialize_task(task)


@router.post("/netbox-import/confirm", status_code=202, response_model=TaskOut)
async def confirm_netbox_import(
    payload: NetboxImportConfirm,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.create")),
    _limit: None = Depends(rate_limit("mcp.invoke", per_minute=20)),
):
    from app.execution.runner import get_runner
    from app.inventory.netbox_import_tasks import create_netbox_import_task

    task = await create_netbox_import_task(
        session, get_runner(), current, preview_id=payload.preview_id
    )
    return _serialize_task(task)


@router.get("", response_model=DeviceListOut)
async def list_devices(
    vendor: str | None = None,
    platform: str | None = None,
    site: str | None = None,
    role: str | None = None,
    enabled: bool | None = None,
    search: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.read")),
):
    service = InventoryService(session)
    devices, total = await service.list_devices(
        vendor=vendor,
        platform=platform,
        site=site,
        role=role,
        enabled=enabled,
        search=search,
        limit=limit,
        offset=offset,
    )
    return DeviceListOut(
        items=[_serialize_device(d) for d in devices],
        page=Page(limit=limit, offset=offset, total=total),
    )


@router.get("/{device_id}", response_model=DeviceOut)
async def get_device(
    device_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.read")),
):
    service = InventoryService(session)
    return _serialize_device(await service.get_device(device_id))


# ---------------------------------------------------------------- sites


@router.get("/{device_id}/impact", response_model=dict)
async def get_device_impact(
    device_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.read")),
):
    """Show linked cameras for an NVR, or linked NVRs for a camera."""
    from app.inventory.camera_service import camera_impact

    device = await InventoryService(session).get_device(device_id)
    return await camera_impact(session, device)


@sites_router.get("", response_model=list[SiteOut])
async def list_sites(
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.read")),
):
    """Sites are first-class objects with device counts."""
    return await InventoryService(session).list_sites()


@sites_router.post("", status_code=201, response_model=SiteOut)
async def create_site(
    payload: SiteCreate,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.create")),
):
    service = InventoryService(session)
    site = await service.create_site(payload.name, payload.description)
    return SiteOut(id=str(site.id), name=site.name, description=site.description)


@sites_router.patch("/{site_id}", response_model=SiteOut)
async def update_site(
    site_id: uuid.UUID,
    payload: SiteUpdate,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.update")),
):
    service = InventoryService(session)
    site = await service.update_site(site_id, payload.name, payload.description)
    return SiteOut(id=str(site.id), name=site.name, description=site.description)


@sites_router.delete("/{site_id}", status_code=204)
async def delete_site(
    site_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.update")),
):
    await InventoryService(session).delete_site(site_id)
    return None


@router.patch("/{device_id}", response_model=DeviceOut)
async def update_device(
    device_id: uuid.UUID,
    payload: DeviceUpdate,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.update")),
):
    service = InventoryService(session)
    device = await service.update_device(device_id, payload.model_dump(exclude_unset=True))
    return _serialize_device(device)


@router.post("/{device_id}/disable", response_model=DeviceOut)
async def disable_device(
    device_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.disable")),
):
    service = InventoryService(session)
    return _serialize_device(await service.disable_device(device_id))


@router.delete("/{device_id}", status_code=204)
async def delete_device(
    device_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.delete")),
):
    """Guarded hard delete (PRD DEV-003a). 409 DEVICE_HAS_HISTORY when any
    task or change plan ever named the device — disable it instead."""
    service = InventoryService(session)
    await service.delete_device(device_id)
    return None


@router.post("/{device_id}/test", status_code=202, response_model=TaskOut)
async def test_connectivity(
    device_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.test")),
    _limit: None = Depends(rate_limit("device.test", per_minute=30)),
):
    """Creates a one-time read task that tests SSH and collects facts.

    Milestone 1 runs inline; responses still follow the task shape so the
    frontend contract does not change when the TaskRunner arrives (ADR-0007).
    """
    service = InventoryService(session)
    task = await service.test_connectivity(device_id)
    return _serialize_task(task)


@router.post("/{device_id}/refresh-facts", status_code=202, response_model=TaskOut)
async def refresh_facts(
    device_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.test")),
):
    """Re-collect and persist device facts (DEV-005). Same task shape as the
    connectivity test — the runner may take this over in a later milestone."""
    service = InventoryService(session)
    task = await service.test_connectivity(device_id)
    return _serialize_task(task)


@router.get("/{device_id}/host-keys", response_model=list[HostKeyOut])
async def list_host_keys(
    device_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.read")),
):
    service = InventoryService(session)
    device = await service.get_device(device_id)
    return [
        HostKeyOut(
            id=str(k.id),
            key_type=k.key_type,
            fingerprint=k.fingerprint,
            first_seen_at=k.first_seen_at.isoformat() if k.first_seen_at else None,
            last_verified_at=k.last_verified_at.isoformat() if k.last_verified_at else None,
        )
        for k in device.host_keys
    ]


@router.post("/{device_id}/host-keys/reset", status_code=204)
async def reset_host_keys(
    device_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.update")),
):
    """Explicit, audited re-enrollment (API.md §9.7). Next connection re-enrolls."""
    service = InventoryService(session)
    device = await service.get_device(device_id)
    await service.host_keys.reset(device)
    await service.session.commit()
    return None
