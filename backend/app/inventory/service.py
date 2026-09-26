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

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.audit.service import AuditService
from app.core.enums import AuditEventType, ConnectivityStatus, TaskStatus, TaskType
from app.core.errors import (
    DeviceAlreadyExistsError,
    NetcomplyError,
    NotFoundError,
    ValidationFailedError,
)
from app.core.logging import get_logger
from app.credentials.provider import LocalEncryptedSecretProvider
from app.devices import registry
from app.devices.base.driver import ConnectionTarget
from app.devices.base.hostkeys import HostKeyPolicy
from app.models.inventory import CredentialProfile, Device, Tag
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

        device = Device(
            hostname=hostname,
            management_ip=management_ip,
            vendor=data["vendor"].lower(),
            platform=data["platform"].lower(),
            device_type=data.get("device_type", "switch"),
            role=data.get("role"),
            site=data.get("site"),
            location=data.get("location"),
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
            filters.append(Device.site == site)
        if role:
            filters.append(Device.role == role)
        if enabled is not None:
            filters.append(Device.enabled == enabled)
        if search:
            filters.append(Device.hostname.ilike(f"%{search}%"))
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
        simple_fields = [
            "hostname",
            "vendor",
            "platform",
            "device_type",
            "role",
            "site",
            "location",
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
        return device

    async def disable_device(self, device_id: uuid.UUID) -> Device:
        device = await self.get_device(device_id)
        device.enabled = False
        await self.audit.record(AuditEventType.DEVICE_DISABLED, device_id=device.id)
        await self.session.commit()
        return device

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

        secret = await LocalEncryptedSecretProvider().get_device_secret(profile)
        driver = registry.create(device)
        target = ConnectionTarget(
            host=str(device.management_ip),
            port=device.transport_port,
            platform=device.platform,
            device_id=str(device.id),
            hostname=device.hostname,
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
