"""Single application entry point for scheduled and manual collection runs."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser
from app.core.config import get_settings
from app.core.errors import ErrorCode, NetcomplyError, NotFoundError
from app.models.collection_coordination import CollectionLease
from app.models.history import CollectionRun


class CollectionService:
    def __init__(self, session: AsyncSession, runner) -> None:
        self.session = session
        self.runner = runner

    async def request_run(
        self, *, trigger: str, actor: CurrentUser, filters: dict | None = None
    ) -> CollectionRun:
        actor.require("device.test")
        active = await self._active_lease()
        if active is not None:
            if active.expires_at > datetime.now(UTC):
                raise NetcomplyError(
                    "A collection run is already active.",
                    code=ErrorCode.COLLECTION_ALREADY_RUNNING,
                    http_status=409,
                    details={"collection_run_id": str(active.run_id)},
                )
            await self._recover_lease(active)
        run = await self._create_run(trigger=trigger, actor_user_id=actor.id, filters=filters)
        await self._enqueue_run(run.id)
        return run

    async def _enqueue_run(self, run_id: uuid.UUID) -> None:
        try:
            self.runner.submit_collection(run_id)
        except RuntimeError as exc:
            # The accepted row is pending; expire its lease so recovery can
            # retry instead of treating the rejected request as active.
            now = datetime.now(UTC)
            await self.session.execute(
                update(CollectionLease)
                .where(CollectionLease.run_id == run_id)
                .values(expires_at=now, heartbeat_at=now)
            )
            await self.session.commit()
            raise NetcomplyError(
                "Collection runner is unavailable; retry after startup completes.",
                code=ErrorCode.COLLECTION_QUEUE_UNAVAILABLE,
                http_status=503,
            ) from exc

    async def _create_run(
        self,
        *,
        trigger: str,
        actor_user_id: uuid.UUID | None,
        filters: dict | None = None,
    ) -> CollectionRun:
        now = datetime.now(UTC)
        lease_id = uuid.uuid4()
        run = CollectionRun(
            id=lease_id, started_at=now, trigger=trigger, filters_json=filters or None
        )
        self.session.add(run)
        # The lease references this run; flush it before table-ordered inserts.
        await self.session.flush()
        self.session.add(
            CollectionLease(
                run_id=run.id,
                owner=str(actor_user_id or "scheduler"),
                acquired_at=now,
                heartbeat_at=now,
                expires_at=now + timedelta(seconds=get_settings().collection_lease_seconds),
            )
        )
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            active = await self._active_lease()
            raise NetcomplyError(
                "A collection run is already active.",
                code=ErrorCode.COLLECTION_ALREADY_RUNNING,
                http_status=409,
                details={"collection_run_id": str(active.run_id) if active else None},
            ) from None
        return run

    async def assert_owner(self, run_id: uuid.UUID, *, owner: str) -> None:
        """Lock current ownership through the caller's evidence transaction."""
        lease = (
            await self.session.execute(
                select(CollectionLease).where(CollectionLease.run_id == run_id).with_for_update()
            )
        ).scalar_one_or_none()
        now = datetime.now(UTC)
        if lease is None or lease.owner != owner or lease.expires_at <= now:
            await self.session.rollback()
            raise NetcomplyError(
                "Collection ownership is no longer current; stop this sweep.",
                code=ErrorCode.COLLECTION_ALREADY_RUNNING,
                http_status=409,
            )

    async def heartbeat(self, run_id: uuid.UUID, *, owner: str) -> None:
        """Renew a live sweep, refusing to resurrect recovered ownership."""
        await self.assert_owner(run_id, owner=owner)
        now = datetime.now(UTC)
        result = await self.session.execute(
            update(CollectionLease)
            .where(CollectionLease.run_id == run_id, CollectionLease.owner == owner)
            .values(
                heartbeat_at=now,
                expires_at=now + timedelta(seconds=get_settings().collection_lease_seconds),
            )
        )
        if getattr(result, "rowcount", None) != 1:
            await self.session.rollback()
            raise NetcomplyError(
                "Collection ownership changed; stop this sweep.",
                code=ErrorCode.COLLECTION_ALREADY_RUNNING,
                http_status=409,
            )
        await self.session.commit()

    async def _active_lease(self) -> CollectionLease | None:
        # Only one unexpired/current lease can exist; expiry permits recovery.
        return (
            await self.session.execute(
                select(CollectionLease).order_by(CollectionLease.acquired_at.desc()).limit(1)
            )
        ).scalar_one_or_none()

    async def _recover_lease(self, lease: CollectionLease) -> None:
        current = await self.session.get(CollectionLease, lease.id, with_for_update=True)
        if current is None or current.owner != lease.owner:
            await self.session.rollback()
            raise NetcomplyError(
                "Collection ownership changed; retry the request.",
                code=ErrorCode.COLLECTION_ALREADY_RUNNING,
                http_status=409,
            )
        await self.session.delete(current)
        await self.session.commit()

    async def get_run(self, run_id: uuid.UUID) -> CollectionRun:
        run = await self.session.get(CollectionRun, run_id)
        if run is None:
            raise NotFoundError("Collection run not found.")
        return run

    async def latest(self) -> CollectionRun | None:
        return (
            await self.session.execute(
                select(CollectionRun)
                .where(CollectionRun.trigger != "observe_task")
                .order_by(CollectionRun.started_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    async def active(self) -> CollectionRun | None:
        return (
            await self.session.execute(
                select(CollectionRun)
                .join(CollectionLease, CollectionLease.run_id == CollectionRun.id)
                .where(
                    CollectionRun.trigger != "observe_task",
                    CollectionRun.finished_at.is_(None),
                    CollectionLease.expires_at > datetime.now(UTC),
                )
                .order_by(CollectionRun.started_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    async def release(self, run_id: uuid.UUID) -> None:
        lease = (
            await self.session.execute(
                select(CollectionLease).where(CollectionLease.run_id == run_id)
            )
        ).scalar_one_or_none()
        if lease is not None:
            await self.session.delete(lease)
            await self.session.commit()
