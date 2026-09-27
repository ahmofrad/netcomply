"""Policy scheduler (v0.10): fires due policy evaluations on their configured
schedule. Owned by the runner lifecycle like the collection scheduler
(ADR-0007); each evaluation runs in its own session and failures are recorded
on the run row instead of killing the loop.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.policies import Policy, PolicyRun

log = get_logger(__name__)

_TICK_SECONDS = 60


class PolicyScheduler:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sessionmaker = sessionmaker
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        if not get_settings().policy_schedule_enabled:
            log.info("policy_scheduler_disabled")
            return
        self._task = asyncio.create_task(self._loop(), name="policy-scheduler")
        log.info("policy_scheduler_started", tick_seconds=_TICK_SECONDS)

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _loop(self) -> None:
        while True:
            await self.tick()
            await asyncio.sleep(_TICK_SECONDS)

    async def tick(self) -> int:
        """Evaluate every due policy once. Returns the number of runs fired."""
        now = datetime.now(UTC)
        fired = 0
        for policy_id in await self._due_policy_ids(now):
            fired += 1
            await self._evaluate_one(policy_id)
        return fired

    async def _due_policy_ids(self, now: datetime) -> list:
        async with self._sessionmaker() as session:
            policies = (
                (
                    await session.execute(
                        select(Policy).where(Policy.enabled.is_(True), Policy.archived_at.is_(None))
                    )
                )
                .scalars()
                .all()
            )
            due: list = []
            for policy in policies:
                last_started = (
                    await session.execute(
                        select(func.max(PolicyRun.started_at)).where(
                            PolicyRun.policy_id == policy.id
                        )
                    )
                ).scalar_one_or_none()
                if last_started is None:
                    due.append(policy.id)  # never evaluated
                    continue
                if last_started.tzinfo is None:
                    last_started = last_started.replace(tzinfo=UTC)
                if now - last_started >= timedelta(seconds=policy.schedule_seconds):
                    due.append(policy.id)
            return due

    async def _evaluate_one(self, policy_id) -> None:
        from app.policies.service import PolicyService

        async with self._sessionmaker() as session:
            try:
                run = await PolicyService(session).evaluate(
                    policy_id, trigger="scheduled", actor=None
                )
                log.info(
                    "policy_scheduled_run",
                    policy_id=str(policy_id),
                    run_id=str(run.id),
                    findings=run.findings_count,
                )
            except Exception as exc:  # the scheduler must survive bad policies
                log.error(
                    "policy_scheduled_run_failed", policy_id=str(policy_id), error=str(exc)[:300]
                )
                # Mark the orphaned RUNNING row failed so history is honest.
                try:
                    orphan = (
                        await session.execute(
                            select(PolicyRun)
                            .where(PolicyRun.policy_id == policy_id, PolicyRun.status == "RUNNING")
                            .order_by(PolicyRun.started_at.desc())
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    if orphan is not None:
                        orphan.status = "FAILED"
                        orphan.finished_at = datetime.now(UTC)
                        await session.commit()
                except Exception:
                    log.error("policy_run_mark_failed_error", policy_id=str(policy_id))
