"""Inventory service (PRD §15). Owns device lifecycle rules:
- hostname unique (case-insensitive), management_ip unique
- disabled devices are not targetable
- protected devices cannot be modified by write capabilities
- connectivity tests run through the driver registry with TOFU host keys
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.audit.service import AuditService
from app.core.enums import AuditEventType, ConnectivityStatus, TaskStatus, TaskType
from app.core.errors import (
    DeviceAlreadyExistsError,
    DeviceHasHistoryError,
    ErrorCode,
    NetcomplyError,
    NotFoundError,
    ValidationFailedError,
)
from app.core.logging import get_logger
from app.credentials.provider import get_secret_provider
from app.devices import registry
from app.devices.base.driver import ConnectionTarget
from app.devices.base.hostkeys import HostKeyPolicy
from app.models.inventory import CredentialProfile, Device, Site, Tag
from app.models.tasks import Task, TaskAction, TaskTarget

log = get_logger(__name__)


class InventoryService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.audit = AuditService(session)
        self.host_keys = HostKeyPolicy(session)

    # ------------------------------------------------------------------ CRUD

    async def create_device(self, data: dict[str, Any]) -> Device:
        hostname = data["hostname"].strip()
        management_ip = str(data["management_ip"])

        await self._assert_unique(hostname=hostname, management_ip=management_ip)

        site_id = await self._resolve_site(data.get("site"))

        device = Device(
            hostname=hostname,
            management_ip=management_ip,
            vendor=data["vendor"].lower(),
            platform=data["platform"].lower(),
            device_type=data.get("device_type", "switch"),
            role=data.get("role"),
            site_id=site_id,
            location=data.get("location"),
            vdom=data.get("vdom"),
            transport_type=data.get("transport", {}).get("type", "ssh"),
            transport_port=data.get("transport", {}).get("port", 22),
            credential_profile_id=data.get("credential_profile_id"),
            enabled=data.get("enabled", True),
            protected=data.get("protected", False),
            protected_reason=data.get("protected_reason"),
        )
        self.session.add(device)
        # Assign tags before the first flush: assigning a relationship on an
        # already-persistent instance would lazy-load the collection, which is
        # illegal in async context.
        await self._sync_tags(device, data.get("tags") or [])
        await self.session.flush()
        await self.audit.record(
            AuditEventType.DEVICE_ADDED,
            device_id=device.id,
            metadata={"hostname": device.hostname, "management_ip": str(device.management_ip)},
        )
        await self.session.commit()
        # Refresh only column defaults; refreshing everything would expire the
        # eagerly-loaded tags relationship and trigger lazy IO in async context.
        await self.session.refresh(device, attribute_names=["created_at", "updated_at"])
        # lazy="selectin" only fires on queries, not inserts — the serializer
        # reads device.site, so load it explicitly (async lazy-load raises).
        if device.site_id is not None:
            await self.session.refresh(device, attribute_names=["site"])
        return device

    async def list_devices(
        self,
        *,
        vendor: str | None = None,
        platform: str | None = None,
        site: str | None = None,
        role: str | None = None,
        enabled: bool | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Device], int]:
        stmt = select(Device).options(selectinload(Device.tags))
        count_stmt = select(func.count(Device.id))
        filters = []
        if vendor:
            filters.append(Device.vendor == vendor.lower())
        if platform:
            filters.append(Device.platform == platform.lower())
        if site:
            # Sites are objects: resolve the name case-insensitively to the
            # site row, then filter by FK. Unknown site = empty result set.
            site_result = await self.session.execute(
                select(Site).where(func.lower(Site.name) == site.lower())
            )
            site_row = site_result.scalar_one_or_none()
            if site_row is None:
                return [], 0
            filters.append(Device.site_id == site_row.id)
        if role:
            filters.append(Device.role == role.lower())
        if enabled is not None:
            filters.append(Device.enabled == enabled)
        if search:
            # Hostname or address: the UI promises both. management_ip is INET,
            # so compare its text form.
            needle = f"%{search}%"
            filters.append(
                or_(
                    Device.hostname.ilike(needle),
                    cast(Device.management_ip, String).ilike(needle),
                )
            )
        for f in filters:
            stmt = stmt.where(f)
            count_stmt = count_stmt.where(f)
        total = (await self.session.execute(count_stmt)).scalar_one()
        result = await self.session.execute(
            stmt.order_by(Device.hostname).limit(limit).offset(offset)
        )
        return list(result.scalars().all()), total

    async def get_device(self, device_id: uuid.UUID) -> Device:
        result = await self.session.execute(
            select(Device)
            .options(selectinload(Device.tags), selectinload(Device.host_keys))
            .where(Device.id == device_id)
        )
        device = result.scalar_one_or_none()
        if device is None:
            raise NotFoundError("Device not found.")
        return device

    async def update_device(self, device_id: uuid.UUID, data: dict[str, Any]) -> Device:
        device = await self.get_device(device_id)
        if "hostname" in data or "management_ip" in data:
            await self._assert_unique(
                hostname=data.get("hostname", device.hostname),
                management_ip=str(data.get("management_ip", device.management_ip)),
                exclude_id=device.id,
            )
        if "site" in data:
            # Site is an object reference resolved (or created) server-side.
            site_ref = data.pop("site")
            device.site_id = await self._resolve_site(site_ref)
        simple_fields = [
            "hostname",
            "vendor",
            "platform",
            "device_type",
            "role",
            "location",
            "vdom",
            "enabled",
            "protected",
            "protected_reason",
            "credential_profile_id",
        ]
        for field in simple_fields:
            if field in data:
                value = data[field]
                if field in ("vendor", "platform") and value is not None:
                    value = value.lower()
                setattr(device, field, value)
        if "management_ip" in data:
            device.management_ip = str(data["management_ip"])
        if "transport" in data:
            device.transport_type = data["transport"].get("type", device.transport_type)
            device.transport_port = data["transport"].get("port", device.transport_port)
        if "tags" in data:
            await self._sync_tags(device, data["tags"] or [])
        await self.audit.record(
            AuditEventType.DEVICE_UPDATED,
            device_id=device.id,
            metadata={"fields": sorted(data.keys())},
        )
        await self.session.commit()
        await self.session.refresh(device, attribute_names=["created_at", "updated_at"])
        # Same as create_device: site is only loaded on queries; if the update
        # repointed site_id the stale relationship must be reloaded explicitly.
        if device.site_id is not None:
            await self.session.refresh(device, attribute_names=["site"])
        return device

    async def disable_device(self, device_id: uuid.UUID) -> Device:
        device = await self.get_device(device_id)
        device.enabled = False
        await self.audit.record(AuditEventType.DEVICE_DISABLED, device_id=device.id)
        await self.session.commit()
        return device

    async def delete_device(self, device_id: uuid.UUID) -> None:
        """Guarded hard delete (PRD DEV-003a): only history-free devices.

        Task targets and change items are RESTRICT by FK (DATA_MODEL.md §16/§20)
        — any task or plan that ever named this device pins it. Such a device
        must be disabled instead; history is the audit spine and is never
        erased to make deletion convenient.
        """
        device = await self.get_device(device_id)
        from sqlalchemy import func

        from app.models.planning import ChangeItem

        tasks_named = (
            await self.session.execute(
                select(func.count(TaskTarget.id)).where(TaskTarget.device_id == device.id)
            )
        ).scalar_one() or 0
        plans_named = (
            await self.session.execute(
                select(func.count(ChangeItem.id)).where(ChangeItem.device_id == device.id)
            )
        ).scalar_one() or 0
        if tasks_named or plans_named:
            raise DeviceHasHistoryError(
                "Device has task or plan history and cannot be deleted. "
                "Disable it instead — history must remain reconstructable.",
                details={
                    "device_id": str(device.id),
                    "tasks_named": tasks_named,
                    "plans_named": plans_named,
                },
            )
        if device.enabled:
            raise ValidationFailedError(
                "Device is enabled. Disable it before deleting.",
                details={"device_id": str(device.id)},
            )
        await self.session.delete(device)
        await self.audit.record(
            AuditEventType.DEVICE_DELETED,
            metadata={
                "hostname": device.hostname,
                "management_ip": str(device.management_ip),
                "device_id": str(device.id),
            },
        )
        await self.session.commit()

    # -------------------------------------------------------- connectivity

    async def test_connectivity(self, device_id: uuid.UUID) -> Task:
        """Run a one-time OBSERVE task that connects and collects facts.

        Milestone 1 executes inline; the async TaskRunner takes over in
        Milestone 2 without changing this API (ADR-0007).
        """
        device = await self.get_device(device_id)
        if not device.enabled:
            raise ValidationFailedError(
                "Device is disabled and cannot be targeted.", details={"device_id": str(device.id)}
            )
        if device.credential_profile_id is None:
            raise ValidationFailedError(
                "Assign a credential profile before testing connectivity.",
                details={"device_id": str(device.id)},
            )

        task = Task(
            task_type=TaskType.OBSERVE.value,
            status=TaskStatus.EXECUTING.value,
            source="api",
            original_prompt=f"Connectivity test for {device.hostname}",
        )
        self.session.add(task)
        await self.session.flush()
        self.session.add(
            TaskTarget(task_id=task.id, device_id=device.id, selector_metadata={"by": "device_id"})
        )
        self.session.add(
            TaskAction(task_id=task.id, capability_name="device.get_facts", parameters_json={})
        )
        await self.session.flush()

        try:
            facts, _ = await self._connect_and_collect(device)
        except NetcomplyError as exc:
            task.status = TaskStatus.FAILED.value
            task.error_code = exc.code.value
            task.error_message = exc.message
            task.completed_at = datetime.now(UTC)
            device.connectivity_status = (
                ConnectivityStatus.AUTH_FAILED.value
                if exc.code.value == "AUTHENTICATION_FAILED"
                else ConnectivityStatus.UNREACHABLE.value
            )
            await self.audit.record(
                AuditEventType.DEVICE_CONNECTION_TESTED,
                device_id=device.id,
                task_id=task.id,
                metadata={"result": "failed", "error_code": exc.code.value},
            )
            await self.session.commit()
            return task

        now = datetime.now(UTC)
        device.model = facts.model or device.model
        device.serial_number = facts.serial_number or device.serial_number
        device.os_version = facts.os_version or device.os_version
        device.connectivity_status = ConnectivityStatus.REACHABLE.value
        device.last_seen_at = now
        device.facts_updated_at = now

        task.status = TaskStatus.SUCCESS.value
        task.completed_at = now
        await self.audit.record(
            AuditEventType.DEVICE_CONNECTION_TESTED,
            device_id=device.id,
            task_id=task.id,
            metadata={"result": "success"},
        )
        await self.session.commit()
        return task

    async def _connect_and_collect(self, device: Device):
        if device.credential_profile_id is None:
            raise ValidationFailedError("Device has no credential profile assigned.")
        profile = await self.session.get(CredentialProfile, device.credential_profile_id)
        if profile is None or not profile.enabled:
            raise ValidationFailedError("Credential profile is missing or disabled.")

        secret = await get_secret_provider(profile.provider_type).get_device_secret(profile)
        driver = registry.create(device)
        target = ConnectionTarget(
            host=str(device.management_ip),
            port=device.transport_port,
            platform=device.platform,
            device_id=str(device.id),
            hostname=device.hostname,
            vdom=getattr(device, "vdom", None),
        )
        await driver.open(target, secret)
        try:
            host_key = await driver.get_host_key()
            if host_key is not None:
                await self.host_keys.verify_or_enroll(device, host_key)
            facts = await driver.get_facts()
            return facts, host_key
        finally:
            await driver.close()

    # ------------------------------------------------------------- helpers

    async def _resolve_site(self, site_ref: dict[str, Any] | None) -> uuid.UUID | None:
        """Resolve a site reference ({name, create}) to a site id.

        A missing site is created only when the reference explicitly asks
        for it (`create: true`); otherwise an unknown site name is a
        validation error. Name matching is case-insensitive; canonical
        casing comes from the first-created row.
        """
        if not site_ref:
            return None
        name = str(site_ref.get("name") or "").strip()
        if not name:
            return None
        result = await self.session.execute(
            select(Site).where(func.lower(Site.name) == name.lower())
        )
        site = result.scalar_one_or_none()
        if site is not None:
            return site.id
        if not site_ref.get("create"):
            raise ValidationFailedError(
                f"Site '{name}' does not exist. Create it first or pass site.create=true.",
                details={"site": name},
            )
        site = Site(name=name, description=site_ref.get("description"))
        self.session.add(site)
        await self.session.flush()
        await self.audit.record(
            AuditEventType.SITE_CREATED,
            metadata={"name": site.name, "provisioned_inline": True},
        )
        return site.id

    async def create_site(self, name: str, description: str | None = None) -> Site:
        result = await self.session.execute(
            select(Site).where(func.lower(Site.name) == name.strip().lower())
        )
        existing = result.scalar_one_or_none()
        if existing is not None:
            raise NetcomplyError(
                f"Site '{name}' already exists.",
                code=ErrorCode.DEVICE_ALREADY_EXISTS,
                http_status=409,
                details={"site": name},
            )
        site = Site(name=name.strip(), description=description)
        self.session.add(site)
        await self.session.flush()
        await self.audit.record(AuditEventType.SITE_CREATED, metadata={"name": site.name})
        await self.session.commit()
        return site

    async def list_sites(self) -> list[dict[str, Any]]:
        """Sites with device counts (devices joined via site_id)."""
        result = await self.session.execute(
            select(
                Site,
                func.count(func.coalesce(Device.id, None)).label("device_count"),
            )
            .outerjoin(Device, Device.site_id == Site.id)
            .group_by(Site.id)
            .order_by(Site.name)
        )
        return [
            {
                "id": str(site.id),
                "name": site.name,
                "description": site.description,
                "device_count": count or 0,
            }
            for site, count in result.all()
        ]

    async def update_site(self, site_id: uuid.UUID, name: str, description: str | None) -> Site:
        site = await self.session.get(Site, site_id)
        if site is None:
            raise NotFoundError("Site not found.")
        result = await self.session.execute(
            select(Site).where(func.lower(Site.name) == name.strip().lower(), Site.id != site_id)
        )
        if result.scalar_one_or_none() is not None:
            raise NetcomplyError(
                f"Site '{name}' already exists.",
                code=ErrorCode.DEVICE_ALREADY_EXISTS,
                http_status=409,
                details={"site": name},
            )
        site.name = name.strip()
        site.description = description
        await self.audit.record(AuditEventType.SITE_UPDATED, metadata={"name": site.name})
        await self.session.commit()
        return site

    async def delete_site(self, site_id: uuid.UUID) -> None:
        site = await self.session.get(Site, site_id)
        if site is None:
            raise NotFoundError("Site not found.")
        # Devices survive with site_id=NULL (FK is SET NULL); history is kept.
        await self.audit.record(AuditEventType.SITE_DELETED, metadata={"name": site.name})
        await self.session.delete(site)
        await self.session.commit()

    async def _assert_unique(
        self,
        *,
        hostname: str,
        management_ip: str,
        exclude_id: uuid.UUID | None = None,
    ) -> None:
        stmt = select(Device).where(func.lower(Device.hostname) == hostname.lower())
        if exclude_id:
            stmt = stmt.where(Device.id != exclude_id)
        if (await self.session.execute(stmt)).scalar_one_or_none() is not None:
            raise DeviceAlreadyExistsError(
                "A device with this hostname already exists.",
                details={"hostname": hostname},
            )
        stmt = select(Device).where(Device.management_ip == management_ip)
        if exclude_id:
            stmt = stmt.where(Device.id != exclude_id)
        if (await self.session.execute(stmt)).scalar_one_or_none() is not None:
            raise DeviceAlreadyExistsError(
                "A device with this management IP already exists.",
                details={"management_ip": management_ip},
            )

    async def _sync_tags(self, device: Device, tag_names: list[str]) -> None:
        tags: list[Tag] = []
        # no_autoflush: a tag-lookup SELECT would otherwise flush the pending
        # device, turning the later relationship assignment into a lazy load
        # (illegal in async context).
        with self.session.no_autoflush:
            for name in dict.fromkeys(t.strip() for t in tag_names if t.strip()):
                result = await self.session.execute(select(Tag).where(Tag.name == name))
                tag = result.scalar_one_or_none()
                if tag is None:
                    tag = Tag(name=name)
                    self.session.add(tag)
                tags.append(tag)
        device.tags = tags
