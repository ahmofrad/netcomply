"""Read-only queries for persisted device observation evidence."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.enums import CollectionStage, DeviceCollectionStatus
from app.core.errors import NotFoundError, ValidationFailedError
from app.core.security import redact_deep
from app.inventory.freshness import observation_stale
from app.models.history import DeviceCollectionState, InterfaceStateCurrent
from app.models.inventory import Device


def _timestamp(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


class ObservationService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_device(
        self,
        device_id: uuid.UUID,
        *,
        include_interfaces: bool,
        interface_limit: int = 100,
        now: datetime,
    ) -> dict[str, Any]:
        if not 1 <= interface_limit <= 200:
            raise ValidationFailedError("interface_limit must be between 1 and 200.")
        device = await self.session.get(Device, device_id)
        if device is None:
            raise NotFoundError("Device not found.")
        states = list(
            (
                await self.session.execute(
                    select(DeviceCollectionState).where(
                        DeviceCollectionState.device_id == device_id
                    )
                )
            )
            .scalars()
            .all()
        )
        by_stage = {state.stage: state for state in states}
        interfaces = None
        if include_interfaces:
            rows = list(
                (
                    await self.session.execute(
                        select(InterfaceStateCurrent)
                        .where(InterfaceStateCurrent.device_id == device_id)
                        .order_by(InterfaceStateCurrent.interface_name)
                        .limit(interface_limit)
                    )
                )
                .scalars()
                .all()
            )
            interfaces = {
                "count": len(rows),
                "limit": interface_limit,
                "items": [
                    {
                        "name": row.interface_name,
                        "short_name": row.short_name,
                        "description": row.description,
                        "admin_status": row.admin_status,
                        "oper_status": row.oper_status,
                        "mode": row.mode,
                        "access_vlan": row.access_vlan,
                        "is_uplink": row.is_uplink,
                        "is_port_channel_member": row.is_port_channel_member,
                        "shutdown_block_reason": row.shutdown_block_reason,
                        "state_since": row.state_since.isoformat(),
                        "first_seen_at": row.first_seen_at.isoformat(),
                        "observed_at": row.last_seen_at.isoformat(),
                    }
                    for row in rows
                ],
            }

        return redact_deep(
            {
                "device": {
                    "id": str(device.id),
                    "hostname": device.hostname,
                    "management_ip": str(device.management_ip),
                    "vendor": device.vendor,
                    "platform": device.platform,
                    "model": device.model,
                    "serial_number": device.serial_number,
                    "os_version": device.os_version,
                    "device_type": device.device_type,
                    "site": device.site.name if device.site is not None else None,
                    "role": device.role,
                    "enabled": device.enabled,
                    "connectivity_status": device.connectivity_status,
                    "last_seen_at": _timestamp(device.last_seen_at),
                    "facts_updated_at": _timestamp(device.facts_updated_at),
                },
                "collection": {
                    "stages": [
                        self._stage(by_stage.get(stage), stage, now) for stage in CollectionStage
                    ]
                },
                "interfaces": interfaces,
            }
        )

    @staticmethod
    def _stage(
        state: DeviceCollectionState | None, stage: CollectionStage, now: datetime
    ) -> dict[str, Any]:
        if state is None:
            return {
                "stage": stage.value,
                "status": DeviceCollectionStatus.NEVER_COLLECTED.value,
                "collection_run_id": None,
                "collection_attempted_at": None,
                "collection_succeeded_at": None,
                "observed_at": None,
                "stale": True,
                "error_code": None,
                "error_message": None,
            }
        return {
            "stage": stage.value,
            "status": state.status,
            "collection_run_id": str(state.latest_run_id) if state.latest_run_id else None,
            "collection_attempted_at": _timestamp(state.last_attempted_at),
            "collection_succeeded_at": _timestamp(state.last_succeeded_at),
            "observed_at": _timestamp(state.last_succeeded_at),
            "stale": observation_stale(
                last_succeeded_at=state.last_succeeded_at,
                attempted_at=state.last_attempted_at,
                now=now,
                stale_after_seconds=get_settings().collection_stale_after_seconds,
            ),
            "error_code": state.error_code,
            "error_message": state.error_message,
        }
