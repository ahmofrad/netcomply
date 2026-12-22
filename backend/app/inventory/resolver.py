"""Target resolution (ARCHITECTURE.md §6.4, PRD §11.1).

Natural-language targets always resolve to an explicit persisted device list.
Ambiguity blocks; disabled devices are excluded; nothing is guessed.
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.schemas import IntentTargets
from app.core.errors import ErrorCode, NetcomplyError
from app.models.inventory import Device, Tag


class TargetResolver:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def resolve(self, targets: IntentTargets) -> list[Device]:
        devices: list[Device] = []

        for name in targets.devices:
            devices.append(await self._resolve_one(name))

        if targets.device_filters:
            devices.extend(await self._resolve_filters(targets.device_filters))

        # de-duplicate while preserving order
        seen: set[uuid.UUID] = set()
        unique: list[Device] = []
        for d in devices:
            if d.id not in seen:
                seen.add(d.id)
                unique.append(d)

        if not unique:
            # "all switches" semantics: no explicit devices and no filters
            # means the request scopes to every enabled device.
            if not targets.devices and not (
                targets.device_filters and targets.device_filters.model_dump(exclude_none=True)
            ):
                result = await self.session.execute(
                    select(Device).where(Device.enabled.is_(True)).order_by(Device.hostname)
                )
                unique = list(result.scalars().all())

        if not unique:
            raise NetcomplyError(
                "The request did not resolve to any enabled device.",
                code=ErrorCode.TARGET_NOT_FOUND,
                http_status=422,
            )
        return unique

    async def _resolve_one(self, name_or_id: str) -> Device:
        # UUID form first (API-created tasks), then unique hostname (case-insensitive).
        try:
            device_id = uuid.UUID(name_or_id)
        except ValueError:
            device_id = None

        device: Device | None = None
        if device_id is not None:
            device = await self.session.get(Device, device_id)
        if device is None:
            result = await self.session.execute(
                select(Device).where(func.lower(Device.hostname) == name_or_id.lower())
            )
            matches = list(result.scalars().all())
            if len(matches) > 1:  # unreachable under the unique constraint; defense in depth
                raise NetcomplyError(
                    f"Target '{name_or_id}' is ambiguous.",
                    code=ErrorCode.TARGET_AMBIGUOUS,
                    http_status=422,
                )
            device = matches[0] if matches else None
        if device is None:
            raise NetcomplyError(
                f"Target device '{name_or_id}' was not found in inventory.",
                code=ErrorCode.TARGET_NOT_FOUND,
                http_status=422,
            )
        if not device.enabled:
            raise NetcomplyError(
                f"Device '{device.hostname}' is disabled and cannot be targeted.",
                code=ErrorCode.DEVICE_DISABLED,
                http_status=422,
            )
        return device

    async def _resolve_filters(self, filters) -> list[Device]:
        from app.models.inventory import Site

        stmt = select(Device).where(Device.enabled.is_(True))
        if filters.site:
            # Sites are objects: resolve the name to the site row, then match
            # by FK. Case-insensitive to be operator-friendly.
            site_result = await self.session.execute(
                select(Site).where(func.lower(Site.name) == filters.site.lower())
            )
            site = site_result.scalar_one_or_none()
            if site is None:
                raise NetcomplyError(
                    f"Site '{filters.site}' does not exist.",
                    code=ErrorCode.TARGET_NOT_FOUND,
                    http_status=422,
                    details={"site": filters.site},
                )
            stmt = stmt.where(Device.site_id == site.id)
        if filters.role:
            stmt = stmt.where(func.lower(Device.role) == filters.role.lower())
        if filters.tag:
            stmt = stmt.join(Device.tags).where(func.lower(Tag.name) == filters.tag.lower())
        result = await self.session.execute(stmt.order_by(Device.hostname))
        devices = list(result.scalars().all())
        if not devices:
            raise NetcomplyError(
                "No enabled devices match the requested filters.",
                code=ErrorCode.TARGET_NOT_FOUND,
                http_status=422,
                details={"filters": filters.model_dump(exclude_none=True)},
            )
        return devices

    async def resolve_from_selector(self, selector: dict) -> list[Device]:
        """Resolve a stored target selector (runbooks/policies) to devices.

        Selector shape mirrors IntentTargets: {"devices": [...], "device_filters": {...}}.
        """
        from app.ai.schemas import IntentTargets

        targets = IntentTargets.model_validate(selector or {"devices": []})
        return await self.resolve(targets)

    async def inventory_digest(self, limit: int = 200) -> list[dict]:
        """Bounded digest passed to the AI provider for target hinting.
        Contains identifiers and grouping metadata only — never credentials.
        Disabled devices are included (flagged) so the backend can return a
        precise DEVICE_DISABLED error instead of a vague TARGET_NOT_FOUND."""
        from sqlalchemy.orm import selectinload

        result = await self.session.execute(
            select(Device).options(selectinload(Device.tags)).order_by(Device.hostname).limit(limit)
        )
        return [
            {
                "hostname": d.hostname,
                "site": d.site.name if d.site else None,
                "role": d.role,
                "device_type": d.device_type,
                "platform": d.platform,
                "enabled": d.enabled,
                "tags": [t.name for t in d.tags],
            }
            for d in result.scalars().all()
        ]
