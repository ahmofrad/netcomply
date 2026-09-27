"""Device write locks (DATA_MODEL.md §24, SECURITY.md §15, ADR-0007).

One write execution per device at a time. Acquisition is transactional;
leases expire so crashed runners don't lock devices forever; expired locks
are stealable by the next execution (and cleaned on startup).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ErrorCode, NetcomplyError
from app.models.execution import DeviceLock


def _conflict(device_id: uuid.UUID) -> NetcomplyError:
    return NetcomplyError(
        "Device is locked by another execution.",
        code=ErrorCode.DEVICE_LOCK_CONFLICT,
        http_status=409,
        details={"device_id": str(device_id)},
    )


class DeviceLockService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def acquire(
        self,
        device_id: uuid.UUID,
        execution_id: uuid.UUID,
        task_id: uuid.UUID,
        *,
        owner_worker_id: str | None = None,
    ) -> DeviceLock:
        now = datetime.now(UTC)
        existing = await self.session.get(DeviceLock, device_id)

        if existing is not None:
            if existing.expires_at > now and existing.execution_id != execution_id:
                raise _conflict(device_id)
            # Expired or same-execution lock: steal/refresh (crash recovery).
            await self.session.delete(existing)
            await self.session.flush()

        try:
            # Core INSERT inside a savepoint: the primary key is the real
            # arbiter when two executions race past the SELECT above. Core
            # (not ORM add) keeps no pending object behind after a savepoint
            # rollback — a later flush cannot re-attempt the INSERT and kill
            # the session.
            async with self.session.begin_nested():
                await self.session.execute(
                    insert(DeviceLock).values(
                        device_id=device_id,
                        execution_id=execution_id,
                        task_id=task_id,
                        lock_type="write",
                        acquired_at=now,
                        expires_at=now + timedelta(seconds=get_settings().device_lock_ttl_seconds),
                        owner_worker_id=owner_worker_id,
                    )
                )
        except IntegrityError:
            raise _conflict(device_id) from None
        lock = await self.session.get(DeviceLock, device_id)
        assert lock is not None  # just inserted in this transaction
        return lock

    async def release(self, device_id: uuid.UUID, execution_id: uuid.UUID) -> None:
        """Only the owning execution may release its lock."""
        await self.session.execute(
            delete(DeviceLock).where(
                DeviceLock.device_id == device_id,
                DeviceLock.execution_id == execution_id,
            )
        )
        await self.session.flush()

    async def release_expired(self) -> int:
        """Startup reconciliation (TASK_LIFECYCLE.md §22.1)."""
        from sqlalchemy.engine import CursorResult

        now = datetime.now(UTC)
        result = await self.session.execute(delete(DeviceLock).where(DeviceLock.expires_at <= now))
        assert isinstance(result, CursorResult)
        return result.rowcount or 0
