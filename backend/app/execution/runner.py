"""In-process async TaskRunner (ADR-0007).

HTTP handlers create/transition tasks and submit IDs; the runner owns all
long-running network work. Runs inside the backend process behind this
abstraction so a queue/worker model can replace it later without API changes.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.audit.service import AuditService
from app.core.config import get_settings
from app.core.enums import (
    TERMINAL_TASK_STATES,
    AuditEventType,
    CapabilityResultStatus,
    TaskStatus,
    TaskType,
)
from app.core.errors import NetcomplyError
from app.core.logging import get_logger
from app.database.session import get_sessionmaker
from app.devices.connect import open_device_driver
from app.execution.executor import execute_read_capability
from app.models.chat import TaskResult
from app.models.history import CollectionRun
from app.models.inventory import Device
from app.models.tasks import Task, TaskAction, TaskTarget
from app.tasks.state import validate_transition

if TYPE_CHECKING:
    from app.execution.site_locks import SiteLockRegistry
    from app.inventory.collector import CollectionScheduler
    from app.policies.scheduler import PolicyScheduler

log = get_logger(__name__)

# Result types whose payloads are lists of normalized records; the summarizer
# digest caps them and adds counts.
_DIGEST_LIST_TYPES = {
    "neighbors",
    "vlans",
    "mac_entries",
    "arp_entries",
    "spanning_tree",
    "logs",
    "inventory",
    "stack",
    "err_disabled",
    "power",
    "interfaces",
    "routes",
    "routing_neighbors",
    "dhcp_bindings",
    "redundancy",
    "port_security",
    "policies",
    "span_sessions",
    "dot1x_sessions",
    "transceivers",
    "bundles",
    "acls",
    "vrfs",
    "firewall_policies",
}


def _digest_result_item(result_type: str, status: str, payload: dict) -> dict:
    """Compact one task-result payload for the chat summarizer.

    Aggregates are computed over the FULL result (answers "how many"/"which
    lack X" precisely); lists are then capped so the summarizer's input budget
    holds. Pure function — unit-tested in tests/unit/test_result_digest.py.
    """
    item: dict = {"result_type": result_type, "status": status}
    if result_type == "interface_errors":
        interfaces = payload.get("interfaces") or []
        item["interfaces"] = {
            "count": len(interfaces),
            "with_errors": sum(1 for i in interfaces if (i.get("total_errors") or 0) > 0),
            # Sorted desc by total_errors already; top offenders fit the budget.
            "top": interfaces[:10],
        }
    elif result_type == "interfaces":
        interfaces = payload.get("interfaces") or []
        by_oper: dict[str, int] = {}
        by_admin: dict[str, int] = {}
        for i in interfaces:
            if i.get("oper_status"):
                by_oper[i["oper_status"]] = by_oper.get(i["oper_status"], 0) + 1
            if i.get("admin_status"):
                by_admin[i["admin_status"]] = by_admin.get(i["admin_status"], 0) + 1
        item["interfaces"] = {
            "count": len(interfaces),
            "by_oper_status": by_oper,
            "by_admin_status": by_admin,
            "sample": [
                {
                    "short_name": i.get("short_name"),
                    "admin_status": i.get("admin_status"),
                    "oper_status": i.get("oper_status"),
                    "access_vlan": i.get("access_vlan"),
                    "description": i.get("description"),
                }
                for i in interfaces[:15]
            ],
        }
    elif result_type == "firewall_policies":
        policies = payload.get("firewall_policies") or []
        by_utm: dict[str, int] = {}
        by_av: dict[str, int] = {}
        missing_av: list[int] = []
        missing_av_rows: list[dict] = []
        for p in policies:
            utm = p.get("utm_status") or ""
            if utm:
                by_utm[utm] = by_utm.get(utm, 0) + 1
            av = p.get("av_profile") or ""
            if av:
                by_av[av] = by_av.get(av, 0) + 1
            else:
                pid = p.get("policy_id")
                if pid is not None:
                    missing_av.append(pid)
                if len(missing_av_rows) < 100:
                    missing_av_rows.append(
                        {
                            "policy_id": pid,
                            "name": p.get("name"),
                            "action": p.get("action"),
                            "status": p.get("status"),
                            "utm_status": p.get("utm_status"),
                        }
                    )
        # No unfiltered sample: aggregates + missing_av_policies answer both
        # "how many" and "which", and duplicating 25 raw rows would blow the
        # summarizer's input budget (real digests hit the char cap mid-JSON).
        item["firewall_policies"] = {
            "count": len(policies),
            "by_utm_status": by_utm,
            "by_av_profile": by_av,
            # Exact: policies with NO Antivirus profile attached.
            "missing_av_profile": len(missing_av),
            "missing_av_policy_ids": missing_av,
            # Full detail for exactly those policies (capped at 100) so
            # "show them in a table" is built from filtered rows, never
            # from an unfiltered sample.
            "missing_av_policies": missing_av_rows,
        }
    elif result_type == "users":
        item["users"] = payload.get("users") or []
    elif result_type == "facts":
        item["facts"] = payload.get("facts") or {}
    elif result_type in {"cli_output", "config"}:
        key = "output" if result_type == "cli_output" else "config"
        item[key] = str(payload.get(key, ""))[:800]
    elif result_type == "diagnostic_session":
        # Keep the per-command transcript but bound each output block.
        commands = payload.get("commands") or []
        for c in commands:
            if isinstance(c, dict) and isinstance(c.get("output"), str):
                c["output"] = c["output"][:400]
        item["commands"] = {
            "command_count": payload.get("command_count", len(commands)),
            "failed_commands": payload.get("failed_commands", 0),
            "truncated": payload.get("truncated", False),
            "list": commands[:10],
        }
    elif result_type == "backup":
        item.update(payload)
    elif result_type in _DIGEST_LIST_TYPES:
        # Wave-1 reads: cap lists to 25 rows so the summarizer's input
        # budget holds; counts always reflect the full result.
        for key, value in payload.items():
            if isinstance(value, list):
                item[f"{key}_count"] = len(value)
                item[key] = value[:25]
            else:
                item[key] = value
    else:
        item.update({k: v for k, v in payload.items() if k in {"error_code", "message"}})
    return item


class TaskRunner:
    def __init__(self) -> None:
        # Sessionmaker and asyncio primitives are bound in start(), never in
        # __init__: tests run one event loop + database per test.
        self._sessionmaker: async_sessionmaker[AsyncSession] | None = None
        # Queue items: (task_id, execution_id). execution_id=None → pipeline
        # work (read execution / change planning); otherwise execution of an
        # approved plan.
        self._queue: asyncio.Queue[tuple[uuid.UUID, uuid.UUID | None]] | None = None
        self._workers: list[asyncio.Task] = []
        self._device_semaphore: asyncio.Semaphore | None = None
        self._site_locks: SiteLockRegistry | None = None
        # Bound in start(); Optional because tests create runners without start().
        self._collector: CollectionScheduler | None = None
        self._policy_scheduler: PolicyScheduler | None = None
        self._collection_queue: asyncio.Queue[uuid.UUID] | None = None
        self._collection_worker: asyncio.Task | None = None
        self._sweep_task: asyncio.Task | None = None
        # Monitoring snapshot (Item 7).
        self._last_sweep_at: datetime | None = None
        self._last_sweep_error: str | None = None
        self._started = False
        # Background loops for delivery retries, audit retention, metrics.
        self._delivery_task: asyncio.Task | None = None
        self._retention_task: asyncio.Task | None = None
        self._metrics_task: asyncio.Task | None = None

    def health_snapshot(self) -> dict:
        """Worker state for /api/health and /api/metrics (Item 7)."""
        from app.core.metrics import set_gauge

        queue_depth = self._queue.qsize() if self._queue is not None else 0
        set_gauge("netcomply_worker_queue_depth", float(queue_depth))
        return {
            "started": self._started,
            "worker_count": len(self._workers),
            "queue_depth": queue_depth,
            "last_sweep_at": self._last_sweep_at.isoformat() if self._last_sweep_at else None,
            "last_sweep_error": self._last_sweep_error,
        }

    async def start(self) -> None:
        self._sessionmaker = get_sessionmaker()
        self._started = True
        self._queue = asyncio.Queue()
        self._collection_queue = asyncio.Queue()
        self._device_semaphore = asyncio.Semaphore(get_settings().max_global_concurrency)
        from app.execution.site_locks import SiteLockRegistry
        from app.inventory.collector import CollectionScheduler
        from app.policies.scheduler import PolicyScheduler

        self._site_locks = SiteLockRegistry(get_settings().max_per_site_concurrency)
        self._collector = CollectionScheduler(self._sessionmaker)
        await self.reconcile_interrupted()
        await self._collector.start()
        self._policy_scheduler = PolicyScheduler(self._sessionmaker)
        await self._policy_scheduler.start()
        worker_count = max(1, min(4, get_settings().max_global_concurrency))
        queue = self._queue
        for i in range(worker_count):
            self._workers.append(asyncio.create_task(self._worker(queue), name=f"task-runner-{i}"))
        self._collection_worker = asyncio.create_task(
            self._run_collection_queue(), name="collection-runner"
        )
        self._sweep_task = asyncio.create_task(self._stuck_sweep_loop(), name="stuck-task-sweep")
        self._delivery_task = asyncio.create_task(
            self._delivery_loop(), name="notification-delivery-loop"
        )
        self._retention_task = asyncio.create_task(
            self._retention_loop(), name="audit-retention-loop"
        )
        self._metrics_task = asyncio.create_task(self._metrics_loop(), name="metrics-persist-loop")
        try:
            from app.core.metrics import restore as restore_metrics

            async with self._sessionmaker() as session:
                await restore_metrics(session)
        except Exception:
            log.warning("metrics_restore_failed", exc_info=True)
        log.info("task_runner_started", workers=worker_count)

    async def persist_metrics(self) -> None:
        """Save metric counters to the database so they survive a restart (Item 10)."""
        if self._sessionmaker is None:
            return
        from app.core.metrics import persist as persist_metrics

        async with self._sessionmaker() as session:
            await persist_metrics(session)

    async def _delivery_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(get_settings().notification_retry_interval_seconds)
                from app.notifications.delivery import process_pending_once

                await process_pending_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.warning("notification_delivery_loop_error", exc_info=True)

    async def _retention_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(get_settings().retention_sweep_interval_seconds)
                from app.audit.retention import purge_expired_audit_events

                if self._sessionmaker is None:
                    continue
                async with self._sessionmaker() as session:
                    await purge_expired_audit_events(session)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.warning("audit_retention_loop_error", exc_info=True)

    async def _metrics_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(max(1, get_settings().metrics_persist_interval_seconds))
                await self.persist_metrics()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.warning("metrics_persist_failed", exc_info=True)

    async def stop(self) -> None:
        if self._collector is not None:
            await self._collector.stop()
            self._collector = None
        if self._policy_scheduler is not None:
            await self._policy_scheduler.stop()
            self._policy_scheduler = None
        for w in self._workers:
            w.cancel()
        await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()
        if self._collection_worker is not None:
            self._collection_worker.cancel()
            await asyncio.gather(self._collection_worker, return_exceptions=True)
            self._collection_worker = None
        for task_attr in ("_sweep_task", "_delivery_task", "_retention_task", "_metrics_task"):
            task = getattr(self, task_attr)
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                setattr(self, task_attr, None)
        try:
            await asyncio.wait_for(self.persist_metrics(), timeout=10)
        except Exception:
            log.warning("metrics_persist_on_stop_failed")
        self._collection_queue = None
        self._queue = None
        self._device_semaphore = None
        self._sessionmaker = None
        self._started = False

    def submit(self, task_id: uuid.UUID, execution_id: uuid.UUID | None = None) -> None:
        if self._queue is None:
            raise RuntimeError("Task runner has not started.")
        self._queue.put_nowait((task_id, execution_id))

    def submit_collection(self, run_id: uuid.UUID) -> None:
        if self._collection_queue is None:
            raise RuntimeError("Collection runner has not started.")
        self._collection_queue.put_nowait(run_id)

    async def _run_collection_queue(self) -> None:
        assert self._collection_queue is not None
        assert self._sessionmaker is not None
        from app.core.security import redact_text
        from app.inventory.collection_service import CollectionService
        from app.inventory.collector import StateCollector

        while True:
            run_id = await self._collection_queue.get()
            error = None
            try:
                async with self._sessionmaker() as session:
                    run = await session.get(CollectionRun, run_id)
                    if run is not None:
                        await StateCollector(session).collect_all(
                            trigger=run.trigger, run_id=run_id
                        )
            except Exception as exc:
                error = exc
                log.error(
                    "collection_worker_error",
                    run_id=str(run_id),
                    error=redact_text(str(exc))[:300],
                )
            finally:
                if error is not None:
                    try:
                        async with self._sessionmaker() as failure_session:
                            await StateCollector(failure_session).fail_run(run_id, error)
                    except Exception as failure_exc:
                        log.error(
                            "collection_failure_finalization_error",
                            run_id=str(run_id),
                            error=redact_text(str(failure_exc))[:300],
                        )
                try:
                    async with self._sessionmaker() as release_session:
                        await CollectionService(release_session, self).release(run_id)
                except Exception as release_exc:
                    log.error(
                        "collection_lease_release_error",
                        run_id=str(run_id),
                        error=redact_text(str(release_exc))[:300],
                    )
                self._collection_queue.task_done()

    # ------------------------------------------------------------ internals

    async def _worker(self, queue: asyncio.Queue[tuple[uuid.UUID, uuid.UUID | None]]) -> None:
        while True:
            task_id, execution_id = await queue.get()
            try:
                await self._run_task(task_id, execution_id)
            except Exception as exc:  # runner must never die on a bad task
                from app.core.security import redact_text

                log.error(
                    "task_runner_unhandled",
                    task_id=str(task_id),
                    execution_id=str(execution_id) if execution_id else None,
                    error=redact_text(str(exc))[:300],
                    exc_info=True,
                )
                # Never leave the task stuck at EXECUTING (REL-006).
                try:
                    await self._fail_stuck_task(task_id, str(exc))
                except Exception:
                    log.error("fail_stuck_task_error", task_id=str(task_id))
            finally:
                queue.task_done()

    async def _fail_stuck_task(self, task_id: uuid.UUID, error: str) -> None:
        from app.core.security import redact_text

        assert self._sessionmaker is not None
        async with self._sessionmaker() as session:
            task = await session.get(Task, task_id)
            if task is None:
                return
            task.status = TaskStatus.FAILED.value
            task.error_code = "INTERNAL_ERROR"
            task.error_message = f"Unhandled execution error: {redact_text(error)[:300]}"
            task.completed_at = datetime.now(UTC)
            await session.commit()

    async def fail_stuck_tasks(self) -> int:
        """Fail non-terminal tasks older than the configured timeout.

        AWAITING_APPROVAL tasks are excluded: they wait for a human on
        purpose and expire through the plan TTL instead. Returns count.
        """
        from datetime import timedelta

        assert self._sessionmaker is not None
        settings = get_settings()
        cutoff = datetime.now(UTC) - timedelta(minutes=settings.stuck_task_timeout_minutes)
        async with self._sessionmaker() as session:
            rows = (
                (
                    await session.execute(
                        select(Task).where(
                            Task.created_at < cutoff,
                            Task.status.notin_(
                                [s.value for s in TERMINAL_TASK_STATES]
                                + [TaskStatus.AWAITING_APPROVAL.value, TaskStatus.APPROVED.value]
                            ),
                        )
                    )
                )
                .scalars()
                .all()
            )
            for task in rows:
                task.status = TaskStatus.FAILED.value
                task.error_code = "TASK_STUCK_TIMEOUT"
                task.error_message = (
                    f"Task did not finish within {settings.stuck_task_timeout_minutes} minutes "
                    "and was failed by the stuck-task sweep."
                )
                task.completed_at = datetime.now(UTC)
                await AuditService(session).record(
                    AuditEventType.EXECUTION_COMPLETED,
                    task_id=task.id,
                    metadata={"error_code": "TASK_STUCK_TIMEOUT"},
                )
            # Item 5: warn approvers about plans expiring within 5 minutes.
            try:
                from app.notifications.service import notify_expiring_soon

                await notify_expiring_soon(session)
            except Exception:
                log.warning("expiry_notification_sweep_failed", exc_info=True)
            await session.commit()
            try:
                from app.notifications.delivery import kick as kick_delivery

                kick_delivery()
            except Exception:
                log.warning("delivery_kick_failed", exc_info=True)
            if rows:
                log.warning("stuck_tasks_failed", count=len(rows))
            from app.core.metrics import inc, now, set_gauge

            if rows:
                inc("netcomply_stuck_tasks_failed_total", len(rows))
            set_gauge("netcomply_tasks_stuck_total", float(len(rows)))
            threshold = settings.stuck_task_alert_threshold
            if threshold > 0 and len(rows) >= threshold:
                log.error(
                    "stuck_tasks_alert",
                    count=len(rows),
                    threshold=threshold,
                    hint="Many tasks are stuck. Check the task runner and its logs.",
                )
            set_gauge("netcomply_sweep_last_success_timestamp", now())
            return len(rows)

    async def _stuck_sweep_loop(self) -> None:
        from app.core import alerts
        from app.core.metrics import inc, now, set_gauge

        while True:
            try:
                await asyncio.sleep(get_settings().stuck_sweep_interval_seconds)
                await self.fail_stuck_tasks()
                self._last_sweep_at = datetime.now(UTC)
                self._last_sweep_error = None
                alerts.clear_streak("stuck_sweep")
                set_gauge("netcomply_worker_heartbeat_timestamp", now())
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._last_sweep_error = type(exc).__name__
                inc("netcomply_sweep_errors_total")
                log.warning("stuck_sweep_error", exc_info=True)
                alerts.record_streak(
                    "stuck_sweep",
                    threshold=get_settings().sweep_error_alert_threshold,
                    event="alert_sweep_errors",
                )

    async def _run_task(self, task_id: uuid.UUID, execution_id: uuid.UUID | None) -> None:
        assert self._sessionmaker is not None
        async with self._sessionmaker() as session:
            if execution_id is not None:
                from app.core.enums import ExecutionStatus
                from app.execution.service import ExecutionEngine
                from app.models.execution import Execution

                execution = await session.get(Execution, execution_id)
                if execution is not None:
                    try:
                        await ExecutionEngine(session, site_locks=self._site_locks).run(execution)
                    except Exception as exc:
                        # Never leave task/execution stuck on an unexpected
                        # engine error (REL-004/partial-failure model).
                        from app.core.security import redact_text

                        log.error(
                            "execution_unhandled_error",
                            execution_id=str(execution_id),
                            error=redact_text(str(exc))[:300],
                        )
                        execution.status = ExecutionStatus.FAILED.value
                        execution.error_code = "INTERNAL_ERROR"
                        execution.error_message = "Unexpected execution engine error."
                        execution.finished_at = datetime.now(UTC)
                        task = await session.get(Task, execution.task_id)
                        if task is not None:
                            task.status = TaskStatus.FAILED.value
                            task.error_code = "INTERNAL_ERROR"
                            task.error_message = "Unexpected execution engine error."
                            task.completed_at = datetime.now(UTC)
                        await session.commit()
                return
            task = await session.get(Task, task_id)
            if task is None:
                return
            if task.status in TERMINAL_TASK_STATES:
                return
            if task.task_type == TaskType.OBSERVE.value:
                if any(
                    action.get("capability")
                    in {
                        "netbox.inventory_import",
                        "netbox.inventory_import_confirm",
                    }
                    for action in (task.intent_json or {}).get("actions", [])
                ):
                    from app.inventory.netbox_import_tasks import execute_netbox_import_task

                    await execute_netbox_import_task(session, task, self)
                    return
                if any(
                    action.get("capability") == "external.mcp.invoke"
                    for action in (task.intent_json or {}).get("actions", [])
                ):
                    from app.tasks.external_mcp import execute_external_task

                    await execute_external_task(session, task, self)
                    return
                await self._run_observe_task(session, task)
                return
            if task.task_type == TaskType.CHANGE.value:
                await self._run_change_planning(session, task)
                return
            # PLAN/VERIFY are filtered out by TaskService; defensive fallback.
            log.error("unsupported_task_submitted", task_id=str(task.id), task_type=task.task_type)
            task.status = TaskStatus.FAILED.value
            task.error_code = "UNSUPPORTED"
            task.error_message = "Unsupported task type submitted to the runner."
            task.completed_at = datetime.now(UTC)
            await session.commit()

    async def _run_observe_task(self, session: AsyncSession, task: Task) -> None:
        task_id = task.id
        audit = AuditService(session)
        await self._transition(session, task, TaskStatus.EXECUTING)
        await audit.record(AuditEventType.EXECUTION_STARTED, task_id=task.id)
        await session.commit()

        targets = (
            (await session.execute(select(TaskTarget).where(TaskTarget.task_id == task.id)))
            .scalars()
            .all()
        )
        actions = (
            (
                await session.execute(
                    select(TaskAction)
                    .where(TaskAction.task_id == task.id)
                    .order_by(TaskAction.sequence)
                )
            )
            .scalars()
            .all()
        )

        successes = 0
        failures = 0
        for target in targets:
            if await self._cancel_requested(session, task):
                break
            assert self._device_semaphore is not None
            async with self._device_semaphore:
                ok = await self._run_device(session, task, target, actions)
            if ok:
                successes += 1
            else:
                failures += 1
            await session.commit()  # persist per-device progress immediately (REL-004)

        # Scoped evidence lock conflicts roll back and expire the shared task.
        # Reload it before cancellation/status validation can lazy-load fields.
        refreshed_task = await session.get(Task, task_id)
        if refreshed_task is not None:
            task = refreshed_task
        cancelled = await self._cancel_requested(session, task)
        if cancelled:
            await self._transition(session, task, TaskStatus.CANCELLED)
        elif failures == 0:
            await self._transition(session, task, TaskStatus.SUCCESS)
        elif successes > 0:
            await self._transition(session, task, TaskStatus.PARTIAL)
        else:
            await self._transition(session, task, TaskStatus.FAILED)
        task.completed_at = datetime.now(UTC)
        await audit.record(
            AuditEventType.EXECUTION_COMPLETED,
            task_id=task.id,
            metadata={"succeeded": successes, "failed": failures},
        )
        await session.commit()
        log.info(
            "task_completed",
            task_id=str(task.id),
            status=task.status,
            succeeded=successes,
            failed=failures,
        )
        await self._update_chat_summary(session, task)

        # Agent loop (PRD §13a): bounded backend-owned follow-up reads.
        # Best-effort — a loop failure must never fail the completed task.
        try:
            from app.ai.agent import run_followup_rounds

            rounds = await run_followup_rounds(session, task, self)
            if rounds:
                for r in rounds:
                    log.info(
                        "agent_loop_round_created",
                        task_id=str(r.task_id),
                        parent=str(task.id),
                        capabilities=r.capabilities,
                    )
        except Exception as exc:
            from app.core.security import redact_text

            log.warning(
                "agent_loop_error",
                task_id=str(task.id),
                error=redact_text(str(exc))[:200],
            )

    async def _update_chat_summary(self, session: AsyncSession, task: Task) -> None:
        """After a read task completes, write an operator-facing summary into
        the assistant chat message (DEVICE_DRIVERS.md §9: the AI may summarize
        already-parsed results). Deterministic fallback always applies."""
        if not task.chat_session_id:
            return
        from sqlalchemy import select

        from app.ai.providers.mock import MockAIProvider
        from app.ai.service import AIService
        from app.core.security import redact_deep
        from app.models.chat import ChatMessage, TaskResult
        from app.models.inventory import Device

        message = (
            await session.execute(
                select(ChatMessage).where(
                    ChatMessage.session_id == task.chat_session_id,
                    ChatMessage.task_id == task.id,
                    ChatMessage.role == "assistant",
                )
            )
        ).scalar_one_or_none()
        if message is None:
            return

        rows = (
            (await session.execute(select(TaskResult).where(TaskResult.task_id == task.id)))
            .scalars()
            .all()
        )
        is_netbox_import = any(
            action.get("capability")
            in {
                "netbox.inventory_import",
                "netbox.inventory_import_confirm",
            }
            for action in (task.intent_json or {}).get("actions", [])
        )
        if is_netbox_import:
            from app.inventory.netbox_import import import_summary

            observation = (rows[0].result_json or {}) if rows else {}
            if task.status == TaskStatus.FAILED.value:
                summary = (
                    "NetBox inventory import failed: "
                    + str(observation.get("message", task.error_message or "Unknown error"))[:1000]
                )
            else:
                summary = import_summary(
                    observation, confirmed=bool(observation.get("created_count") is not None)
                )
            message.content = summary
            message.metadata_json = {**(message.metadata_json or {}), "task_status": task.status}
            await session.commit()
            return
        is_external = any(
            action.get("capability") == "external.mcp.invoke"
            for action in (task.intent_json or {}).get("actions", [])
        )
        if is_external:
            # Remote content remains delimited, bounded, and untrusted. It does
            # not enter the device summarizer's prompt or gain instructions/tools.
            observation = (rows[0].result_json or {}) if rows else {}
            if observation.get("success") is True:
                summary = str(observation.get("summary") or "External MCP observation received.")[
                    :4000
                ]
                server_name = str(observation.get("server_name", "MCP"))
                tool_name = str(observation.get("tool", "tool"))
                summary = f"**{server_name} / {tool_name}**\n\n{summary}"
            else:
                detail = observation.get("message", observation.get("data", {}))
                summary = "External MCP observation failed: " + str(detail)[:1000]
            summary += "\n\nUntrusted external evidence; not executed as device instructions."
            message.content = summary
            message.metadata_json = {**(message.metadata_json or {}), "task_status": task.status}
            await session.commit()
            return

        digest: dict = {"devices": []}
        by_device: dict = {}
        for row in rows:
            device = await session.get(Device, row.device_id) if row.device_id else None
            payload = row.result_json or {}
            if (
                device is None
                and row.device_id is None
                and payload.get("target_type") == "mcp_server"
            ):
                label = f"{payload.get('server_name', 'MCP')} / {payload.get('tool', 'tool')}"
            else:
                label = device.hostname if device else "unknown"
            entry = by_device.setdefault(
                row.device_id or label,
                {"hostname": label, "results": []},
            )
            payload = row.result_json or {}
            item = _digest_result_item(row.result_type, row.status, payload)
            entry["results"].append(item)
            digest["devices"] = list(by_device.values())

        question = task.original_prompt or "network request"
        try:
            summary = await AIService().summarize(question, redact_deep(digest))
        except Exception:  # chat display never depends on the LLM
            summary = await MockAIProvider().summarize(question, redact_deep(digest))

        # External summaries returned above; this is the device-only fallback.
        message.content = summary
        message.metadata_json = {**(message.metadata_json or {}), "task_status": task.status}
        await session.commit()

    async def _run_device(
        self,
        session: AsyncSession,
        task: Task,
        target: TaskTarget,
        actions: Sequence[TaskAction],
    ) -> bool:
        audit = AuditService(session)
        task_id = task.id
        target_id = target.id
        device_id = target.device_id
        device = await session.get(Device, device_id)
        if device is None or not device.enabled:
            target.status = "FAILED"
            return False
        device_id = device.id

        await audit.record(
            AuditEventType.EXECUTION_DEVICE_STARTED, task_id=task_id, device_id=device_id
        )
        try:
            driver, _ = await open_device_driver(session, device)
        except NetcomplyError as exc:
            await self._record_device_failure(session, task, target, device, actions[0], exc)
            return False

        device_ok = True
        # Evidence contention may roll back the shared session, expiring ORM
        # attributes. Audit and finalization use stable identifiers afterward.
        device_id = device.id
        observe_run = None
        observe_partial = False
        try:
            # Evidence contention can roll back and expire every ORM object in
            # this shared session. These immutable fields remain safe to use.
            action_data = [
                (action.id, action.capability_name, action.parameters_json) for action in actions
            ]
            for action_id, capability_name, parameters in action_data:
                # Evidence persistence commits and can roll back this session.
                # Always reload the rows used by the next action.
                loaded_task = await session.get(Task, task_id)
                loaded_device = await session.get(Device, device_id)
                loaded_action = await session.get(TaskAction, action_id)
                if loaded_task is None or loaded_device is None or loaded_action is None:
                    device_ok = False
                    continue
                task, device, action = loaded_task, loaded_device, loaded_action
                try:
                    result = await execute_read_capability(
                        driver,
                        device,
                        capability_name,
                        parameters,
                        session=session,
                        task_id=task_id,
                    )
                except NetcomplyError as exc:
                    self._persist_result(
                        session,
                        task,
                        device,
                        action,
                        status="FAILED",
                        result_type="error",
                        payload={"error_code": exc.code.value, "message": exc.message},
                    )
                    device_ok = False
                    continue

                status = result.status
                error_payload = None
                if result.error_code:
                    error_payload = {
                        "error_code": result.error_code,
                        "message": result.error_message,
                    }
                self._persist_result(
                    session,
                    task,
                    device,
                    action,
                    status=status.value,
                    result_type=self._result_type_for(capability_name),
                    payload=result.data or error_payload or {},
                )
                if status == CapabilityResultStatus.SUCCESS and capability_name in {
                    "device.get_facts",
                    "interface.list",
                }:
                    from app.inventory.collector import StateCollector

                    if observe_run is None:
                        observe_run = await StateCollector(session).begin_observation(
                            device, trigger="observe_task"
                        )
                    # Persist the successful read and its scoped run before
                    # shared-evidence locking. A lock conflict rolls back only
                    # the evidence transaction, never the completed read result.
                    await session.commit()
                    observe_run_id = observe_run.id
                    partial = await StateCollector(session).record_observation(
                        device,
                        observe_run,
                        capability=capability_name,
                        data=result.data or {},
                    )
                    observe_partial = observe_partial or partial
                    # A lock-conflict rollback expires the caller's objects.
                    # The read result was successful; continue with fresh rows.
                    if await session.get(Device, device_id) is None:
                        device_ok = False
                    if await session.get(Task, task_id) is None:
                        device_ok = False
                    observe_run = await session.get(CollectionRun, observe_run_id)
                if status not in (CapabilityResultStatus.SUCCESS, CapabilityResultStatus.NO_CHANGE):
                    device_ok = False
                if capability_name == "cli.diagnostic":
                    # Every diagnostic session is audited with the command list
                    # (outputs live in the TaskResult; audit stays bounded).
                    await audit.record(
                        AuditEventType.DEVICE_DIAGNOSTIC_SESSION,
                        task_id=task_id,
                        device_id=device_id,
                        metadata={
                            "commands": (result.data or {}).get("commands", []),
                            "failed_commands": (result.data or {}).get("failed_commands", 0),
                        },
                    )
            if observe_run is not None:
                await StateCollector(session).finish_observation(
                    observe_run, partial=observe_partial
                )
        finally:
            await driver.close()

        loaded_target = await session.get(TaskTarget, target_id)
        if loaded_target is not None:
            loaded_target.status = "SUCCESS" if device_ok else "FAILED"
        event = (
            AuditEventType.EXECUTION_DEVICE_SUCCEEDED
            if device_ok
            else AuditEventType.EXECUTION_DEVICE_FAILED
        )
        await audit.record(event, task_id=task_id, device_id=device_id)
        return device_ok

    async def _record_device_failure(self, session, task, target, device, action, exc) -> None:
        target.status = "FAILED"
        self._persist_result(
            session,
            task,
            device,
            action,
            status="FAILED",
            result_type="error",
            payload={"error_code": exc.code.value, "message": exc.message},
        )
        await AuditService(session).record(
            AuditEventType.EXECUTION_DEVICE_FAILED, task_id=task.id, device_id=device.id
        )

    @staticmethod
    def _result_type_for(capability: str) -> str:
        return {
            "device.get_facts": "facts",
            "device.get_config": "config",
            "device.get_users": "users",
            "config.backup": "backup",
            "interface.list": "interfaces",
            "interface.get": "interface",
            "interface.unused_ports": "interfaces",
            "interface.errors": "interface_errors",
            "cli.show": "cli_output",
            "cli.diagnostic": "diagnostic_session",
            "neighbor.list": "neighbors",
            "vlan.list": "vlans",
            "mac.list": "mac_entries",
            "arp.list": "arp_entries",
            "spanningtree.list": "spanning_tree",
            "system.get_resources": "resources",
            "system.get_environment": "environment",
            "system.get_logs": "logs",
            "system.get_inventory": "inventory",
            "stack.list": "stack",
            "interface.err_disabled": "err_disabled",
            "interface.get_power": "power",
            "interface.summary": "interfaces",
            "system.get_clock": "clock",
            "routing.get_routes": "routes",
            "routing.get_neighbors": "routing_neighbors",
            "dhcp.get_bindings": "dhcp_bindings",
            "redundancy.list": "redundancy",
            "config.diff": "config_diff",
            "ntp.get": "services",
            "dns.get": "services",
            "syslog.get_servers": "services",
            "snmp.get_community": "services",
            "port_security.list": "port_security",
            "qos.list": "policies",
            "security.get_aaa": "aaa",
            "span.list": "span_sessions",
            "dot1x.list": "dot1x_sessions",
            "interface.get_transceiver": "transceivers",
            "vtp.get": "vtp",
            "etherchannel.list": "bundles",
            "acl.list": "acls",
            "vrf.list": "vrfs",
            "license.get": "license",
            "firewall.policy.list": "firewall_policies",
        }.get(capability, "data")

    @staticmethod
    def _persist_result(session, task, device, action, *, status, result_type, payload) -> None:
        session.add(
            TaskResult(
                task_id=task.id,
                device_id=device.id if device else None,
                action_id=action.id if action else None,
                result_type=result_type,
                status=status,
                result_json=payload,
            )
        )

    async def _run_change_planning(self, session: AsyncSession, task: Task) -> None:
        """CHANGE tasks: PLANNING → READY → AWAITING_APPROVAL.

        Planning collects fresh device state and builds a persisted, versioned
        plan. No mutation happens here. If every item is already in the
        desired state, the task completes as SUCCESS (idempotency, PLAN-008).
        """
        from app.planning.service import PlanningService

        try:
            plan = await PlanningService(session).build_plan(task)
        except NetcomplyError as exc:
            task.status = TaskStatus.FAILED.value
            task.error_code = exc.code.value
            task.error_message = exc.message
            task.completed_at = datetime.now(UTC)
            await session.commit()
            return

        await self._transition(session, task, TaskStatus.READY)
        changes = plan.summary_json.get("changes", 0)
        all_no_change = bool(changes) and changes == plan.summary_json.get("no_change")
        if all_no_change:
            await self._transition(session, task, TaskStatus.EXECUTING)
            await self._transition(session, task, TaskStatus.VERIFYING)
            await self._transition(session, task, TaskStatus.SUCCESS)
            task.completed_at = datetime.now(UTC)
        else:
            # Auto-approval policy (ADR-0008): deterministic, config-driven.
            # Only flips the plan to APPROVED when every rule in
            # AutoApprovalPolicy holds; otherwise the normal human gate
            # applies. Task stays READY→AWAITING_APPROVAL either way the
            # operator can inspect the plan.
            from app.approvals.auto_policy import AutoApprovalPolicy

            await self._transition(session, task, TaskStatus.AWAITING_APPROVAL)
            auto = AutoApprovalPolicy(session, get_settings().auto_approve_capabilities)
            if await auto.apply(task, plan):
                await self._submit_approved(session, task, plan)
            else:
                try:
                    from app.notifications.service import notify_approval_waiting

                    await notify_approval_waiting(
                        session,
                        task_id=task.id,
                        prompt=task.original_prompt,
                        expires_at=plan.expires_at,
                    )
                    await self._notify_webhook(task, plan)
                except Exception:
                    log.warning("approval_notification_failed", exc_info=True)
        await session.commit()
        try:
            from app.notifications.delivery import kick as kick_delivery

            kick_delivery()
        except Exception:
            log.warning("delivery_kick_failed", exc_info=True)
        log.info(
            "plan_created",
            task_id=str(task.id),
            plan_id=str(plan.id),
            version=plan.version,
            risk=plan.risk,
        )

    async def _notify_webhook(self, task, plan) -> None:
        """Optional outbound webhook for approval waits (fire-and-forget)."""
        url = get_settings().approval_webhook_url
        if not url:
            return
        try:
            import httpx

            async with httpx.AsyncClient(timeout=5) as client:
                await client.post(
                    url,
                    json={
                        "kind": "approval_waiting",
                        "task_id": str(task.id),
                        "plan_version": plan.version,
                        "expires_at": plan.expires_at.isoformat(),
                        "prompt": task.original_prompt,
                    },
                )
        except Exception:
            log.warning("approval_webhook_failed", exc_info=True)

    async def _submit_approved(self, session: AsyncSession, task: Task, plan) -> None:
        """Queue execution of a freshly auto-approved plan (ADR-0008).

        Mirrors ExecutionSubmissionService.submit_approved's invariants —
        task APPROVED, plan APPROVED, no active execution — without needing
        an HTTP actor. The plan was already committed as APPROVED by
        AutoApprovalPolicy.apply; the execution row is created here and
        submitted on the next runner cycle.
        """
        from app.core.enums import ExecutionStatus
        from app.models.execution import Execution

        active = (
            await session.execute(
                select(Execution).where(
                    Execution.task_id == task.id,
                    Execution.status.in_(
                        [
                            ExecutionStatus.QUEUED.value,
                            ExecutionStatus.PRECHECK.value,
                            ExecutionStatus.EXECUTING.value,
                            ExecutionStatus.VERIFYING.value,
                        ]
                    ),
                )
            )
        ).scalar_one_or_none()
        if active is not None:
            return
        attempt = (
            await session.execute(
                select(func.max(Execution.attempt_number)).where(Execution.task_id == task.id)
            )
        ).scalar_one_or_none() or 0
        execution = Execution(
            task_id=task.id,
            change_plan_id=plan.id,
            attempt_number=attempt + 1,
        )
        session.add(execution)
        await session.flush()
        self.submit(task.id, execution.id)
        log.info(
            "auto_approved_execution_submitted",
            task_id=str(task.id),
            execution_id=str(execution.id),
        )

    async def _cancel_requested(self, session: AsyncSession, task: Task) -> bool:
        await session.refresh(task, attribute_names=["cancel_requested_at"])
        return task.cancel_requested_at is not None

    async def _transition(self, session: AsyncSession, task: Task, to: TaskStatus) -> None:
        validate_transition(TaskStatus(task.status), to)
        task.status = to.value
        await session.flush()

    async def _fail(
        self,
        session: AsyncSession,
        task: Task,
        code: str,
        message: str,
        *,
        to: TaskStatus,
    ) -> None:
        await self._transition(session, task, to)
        task.error_code = code
        task.error_message = message
        task.completed_at = datetime.now(UTC)
        await session.commit()

    # ------------------------------------------------------- reconciliation

    async def reconcile_interrupted(self) -> None:
        """Startup pass (TASK_LIFECYCLE.md §22.1): release expired device locks,
        fail interrupted executions/items, and fail non-terminal tasks."""
        assert self._sessionmaker is not None
        async with self._sessionmaker() as session:
            from app.core.enums import ChangeItemStatus, ExecutionStatus
            from app.execution.locks import DeviceLockService
            from app.models.execution import Execution
            from app.models.planning import ChangeItem

            released = await DeviceLockService(session).release_expired()

            now = datetime.now(UTC)
            from app.inventory.collector import StateCollector
            from app.models.collection_coordination import CollectionLease

            interrupted_runs = list(
                (
                    await session.execute(
                        select(CollectionRun).where(CollectionRun.finished_at.is_(None))
                    )
                )
                .scalars()
                .all()
            )
            for run in interrupted_runs:
                # This process owns the only in-process workers. At startup no
                # previous worker can still be writing, so fail rather than retry
                # an operation whose device outcome is unknown.
                await StateCollector(session).fail_run(
                    run.id, RuntimeError("Collection was interrupted by a process restart.")
                )
            await session.execute(delete(CollectionLease))

            non_terminal_executions = (
                (
                    await session.execute(
                        select(Execution).where(
                            Execution.status.in_(
                                [
                                    ExecutionStatus.QUEUED.value,
                                    ExecutionStatus.PRECHECK.value,
                                    ExecutionStatus.EXECUTING.value,
                                    ExecutionStatus.VERIFYING.value,
                                    ExecutionStatus.ROLLING_BACK.value,
                                ]
                            )
                        )
                    )
                )
                .scalars()
                .all()
            )
            for execution in non_terminal_executions:
                execution.status = ExecutionStatus.FAILED.value
                execution.error_code = "EXECUTION_INTERRUPTED"
                execution.error_message = "Execution was interrupted by a process restart."
                execution.finished_at = now

            interrupted_items = (
                (
                    await session.execute(
                        select(ChangeItem).where(
                            ChangeItem.status.in_(
                                [
                                    ChangeItemStatus.EXECUTING.value,
                                    ChangeItemStatus.APPLIED.value,
                                    ChangeItemStatus.ROLLING_BACK.value,
                                ]
                            )
                        )
                    )
                )
                .scalars()
                .all()
            )
            for item in interrupted_items:
                item.status = ChangeItemStatus.FAILED.value
                item.reason = "EXECUTION_INTERRUPTED: requires reconciliation"

            result = await session.execute(select(Task))
            interrupted_tasks = [
                t
                for t in result.scalars().all()
                if TaskStatus(t.status) not in TERMINAL_TASK_STATES
            ]
            audit = AuditService(session)
            for task in interrupted_tasks:
                task.status = TaskStatus.FAILED.value
                task.error_code = "EXECUTION_INTERRUPTED"
                task.error_message = (
                    "Execution was interrupted by a process restart; no further device "
                    "mutations will occur for this task."
                )
                task.completed_at = now
                await audit.record(
                    AuditEventType.EXECUTION_COMPLETED,
                    task_id=task.id,
                    metadata={"reconciled": True, "error_code": "EXECUTION_INTERRUPTED"},
                )
            await session.commit()
            if interrupted_tasks or non_terminal_executions or released:
                log.warning(
                    "startup_reconciliation",
                    tasks=len(interrupted_tasks),
                    executions=len(non_terminal_executions),
                    items=len(interrupted_items),
                    locks_released=released,
                )


_runner: TaskRunner | None = None


def get_runner() -> TaskRunner:
    global _runner
    if _runner is None:
        _runner = TaskRunner()
    return _runner


def reset_runner() -> None:
    """Tests call this between event loops so no loop-bound state leaks."""
    global _runner
    _runner = None
