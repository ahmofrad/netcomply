"""Read-only inventory and persisted observation operations."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

from pydantic import Field

from app.inventory.observations import ObservationService
from app.inventory.service import InventoryService
from app.mcp.tools.serialization import serialize_device


async def search(
    *,
    search: str | None = None,
    site: str | None = None,
    role: str | None = None,
    vendor: str | None = None,
    platform: str | None = None,
    enabled: bool | None = None,
    limit: Annotated[int, Field(ge=1, le=100)] = 50,
    offset: Annotated[int, Field(ge=0)] = 0,
    session,
    actor,
) -> dict[str, object]:
    actor.require("device.read")
    devices, total = await InventoryService(session).list_devices(
        search=search,
        site=site,
        role=role,
        vendor=vendor,
        platform=platform,
        enabled=enabled,
        limit=limit,
        offset=offset,
    )
    return {
        "items": [serialize_device(device) for device in devices],
        "page": {"limit": limit, "offset": offset, "total": total},
    }


async def observations(
    *,
    device_id: uuid.UUID,
    include_interfaces: bool = True,
    interface_limit: Annotated[int, Field(ge=1, le=200)] = 100,
    session,
    actor,
) -> dict[str, object]:
    actor.require("device.read")
    return await ObservationService(session).get_device(
        device_id,
        include_interfaces=include_interfaces,
        interface_limit=interface_limit,
        now=datetime.now(UTC),
    )
