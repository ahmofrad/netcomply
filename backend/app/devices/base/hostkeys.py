"""TOFU host key policy (SECURITY.md §10.1, DATA_MODEL.md §9.1).

First successful connection enrolls the fingerprint; later mismatches fail
loudly and are never auto-overwritten.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import delete, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import AuditEventType
from app.core.errors import HostKeyMismatchError
from app.devices.base.models import HostKeyInfo
from app.models.inventory import Device, DeviceHostKey


class HostKeyPolicy:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def verify_or_enroll(
        self,
        device: Device,
        presented: HostKeyInfo,
        *,
        actor_user_id=None,
    ) -> None:
        stored = await self._stored(device, presented.key_type)
        now = datetime.now(UTC)

        if stored is None:
            # Core INSERT inside a savepoint: a concurrent connection can win
            # the enrollment race between our SELECT and INSERT. Losing must
            # not roll back the caller's transaction — and a core INSERT
            # leaves no pending ORM object behind, so a later flush cannot
            # re-attempt it and kill the session.
            try:
                async with self.session.begin_nested():
                    await self.session.execute(
                        insert(DeviceHostKey).values(
                            device_id=device.id,
                            key_type=presented.key_type,
                            fingerprint=presented.fingerprint,
                            first_seen_at=now,
                            last_verified_at=now,
                            enrolled_by_user_id=actor_user_id,
                        )
                    )
                return
            except IntegrityError:
                stored = await self._stored(device, presented.key_type)
                if stored is None:
                    raise

        if stored.fingerprint != presented.fingerprint:
            raise HostKeyMismatchError(
                f"Host key for device '{device.hostname}' does not match the enrolled fingerprint. "
                "Verify the device identity, then re-enroll explicitly.",
                details={"device_id": str(device.id)},
            )
        stored.last_verified_at = now
        await self.session.flush()

    async def _stored(self, device: Device, key_type: str) -> DeviceHostKey | None:
        result = await self.session.execute(
            select(DeviceHostKey).where(
                DeviceHostKey.device_id == device.id,
                DeviceHostKey.key_type == key_type,
            )
        )
        return result.scalar_one_or_none()

    async def reset(self, device: Device, *, actor_user_id=None) -> int:
        """Explicit, audited re-enrollment preparation (API.md §9.7)."""
        from sqlalchemy.engine import CursorResult

        result = await self.session.execute(
            delete(DeviceHostKey).where(DeviceHostKey.device_id == device.id)
        )
        assert isinstance(result, CursorResult)
        return result.rowcount or 0


HOST_KEY_ENROLLED_EVENT = AuditEventType.DEVICE_HOST_KEY_ENROLLED
