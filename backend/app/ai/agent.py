"""Agent loop (PRD §13a): backend-owned multi-step read refinement.

After an OBSERVE task completes, the backend may decide — deterministically —
to run bounded follow-up read rounds when the operator's request implies
follow-up questions ("and which of those are err-disabled?"). The loop:

1. re-interprets the operator's ORIGINAL message with the completed results
   in bounded context;
2. validates the follow-up intent through the identical pipeline
   (parse_intent → capability allow-list → parameter validation);
3. refuses any follow-up intent that is not pure OBSERVE with read-only
   capabilities — the loop can NEVER widen into a write, an approval, or a
   device outside the original task's resolved targets;
4. runs at most MAX_ROUNDS rounds per session turn.

The LLM proposes; the backend disposes. A hostile or confused model output
fails validation and simply ends the loop with the results already collected.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.service import AIService
from app.audit.service import AuditService
from app.capabilities import registry as capability_registry
from app.core.enums import AuditEventType, TaskStatus
from app.core.errors import ErrorCode, NetcomplyError
from app.core.logging import get_logger
from app.models.chat import TaskResult
from app.models.tasks import Task, TaskAction, TaskTarget

log = get_logger(__name__)

MAX_ROUNDS = 3


class FollowUpRound:
    """One completed follow-up round's summary for the chat digest."""

    __slots__ = ("task_id", "reason", "capabilities")

    def __init__(self, task_id: uuid.UUID, reason: str, capabilities: list[str]) -> None:
        self.task_id = task_id
        self.reason = reason
        self.capabilities = capabilities


def _all_read_observe(intent) -> bool:
    if intent.operation != "observe":
        return False
    for action in intent.actions:
        capability = capability_registry.get(action.capability)
        if capability.access != "read":
            return False
    return True


async def run_followup_rounds(
    session: AsyncSession,
    task: Task,
    runner,
    *,
    max_rounds: int = MAX_ROUNDS,
) -> list[FollowUpRound]:
    """Run bounded follow-up read rounds after an OBSERVE task completed.

    Returns the rounds that were actually spawned (possibly empty). Every
    round is a full first-class task: same validation, same audit trail,
    same runner. Any validation failure, non-observe intent, or scope
    widening ends the loop silently — the operator still has the first
    round's results.

    The runner hook calls this on EVERY completed OBSERVE task, including
    this loop's own follow-ups. Re-entry is the recursion hazard: a
    follow-up completing would spawn another follow-up, forever. The
    `source != "agent_loop"` guard is the loop boundary — only
    user-initiated tasks may spawn one round.
    """
    if task.source == "agent_loop" or bool(
        task.intent_json
        and any(
            action.get("capability")
            in {
                "external.mcp.invoke",
                "netbox.inventory_import",
                "netbox.inventory_import_confirm",
            }
            for action in task.intent_json.get("actions", [])
        )
    ):
        # A follow-up completed. Its results refine the answer for the
        # operator; it must never spawn another round.
        return []
    if task.task_type != "OBSERVE" or task.status not in (
        TaskStatus.SUCCESS.value,
        TaskStatus.PARTIAL.value,
    ):
        return []
    if not task.chat_session_id or not task.original_prompt:
        return []

    # Original scope: the devices this task actually resolved to.
    original_ids: set[uuid.UUID] = {
        t.device_id
        for t in (await session.execute(select(TaskTarget).where(TaskTarget.task_id == task.id)))
        .scalars()
        .all()
        if t.device_id is not None
    }
    if not original_ids:
        return []

    # Results digest (bounded, redacted) becomes the loop's context.
    rows = (
        (await session.execute(select(TaskResult).where(TaskResult.task_id == task.id)))
        .scalars()
        .all()
    )
    if not rows:
        return []

    from app.core.security import redact_deep

    digest = [
        {
            "result_type": r.result_type,
            "status": r.status,
            "data_keys": sorted((r.result_json or {}).keys()),
        }
        for r in rows[:10]
    ]

    ai = AIService()
    audit = AuditService(session)
    rounds: list[FollowUpRound] = []

    for round_index in range(max_rounds):
        # The follow-up question is the operator's original prompt plus the
        # first round's results; subsequent rounds refine further. The model
        # is asked whether more reads would answer the request better; a
        # "done" answer ends the loop.
        context = [
            {
                "role": "assistant",
                "content": f"Round {round_index} results digest: "
                + str(redact_deep(digest))[:1200],
            }
        ]
        try:
            intent = await ai.interpret(task.original_prompt, context=context, inventory_digest=[])
        except Exception:
            # Malformed intent, provider outage, anything: the loop ends and
            # the first task's results stand. Never crash the runner hook.
            break

        if not _all_read_observe(intent):
            break

        # Scope fence: every explicitly named device must be within the
        # original task's resolved targets. The resolver rejects unknown
        # hostnames outright; disabled devices too. Resolution against the
        # digest-less inventory uses the full DB, so intersect here.
        try:
            devices = await _resolve_restricted(session, intent, original_ids)
        except Exception:
            break
        if not devices:
            break

        follow_task = Task(
            task_type="OBSERVE",
            status=TaskStatus.CREATED.value,
            chat_session_id=task.chat_session_id,
            original_prompt=task.original_prompt,
            source="agent_loop",
            requester_id=task.requester_id,
            intent_version=intent.intent_version,
            intent_json=intent.model_dump(),
        )
        session.add(follow_task)
        await session.flush()
        await audit.record(
            AuditEventType.TASK_CREATED,
            task_id=follow_task.id,
            metadata={"agent_loop_round": round_index + 1, "parent_task": str(task.id)},
        )
        for device in devices:
            session.add(TaskTarget(task_id=follow_task.id, device_id=device.id))
        for sequence, action in enumerate(intent.actions):
            capability = capability_registry.get(action.capability)
            session.add(
                TaskAction(
                    task_id=follow_task.id,
                    sequence=sequence,
                    capability_name=capability.name,
                    capability_version=capability.version,
                    parameters_json=action.parameters,
                    access_type=capability.access,
                    risk=capability.risk.value,
                )
            )
        await audit.record(
            AuditEventType.TASK_TARGETS_RESOLVED,
            task_id=follow_task.id,
            metadata={"device_ids": [str(d.id) for d in devices]},
        )
        # Drive the task through its pre-runner states (CREATED →
        # INTERPRETING → RESOLVING_TARGETS → PLANNING → READY), mirroring
        # TaskService._run_pipeline, then submit to the runner. Without this
        # the task would sit in CREATED forever.
        from app.tasks.state import validate_transition

        validate_transition(TaskStatus.CREATED, TaskStatus.INTERPRETING)
        follow_task.status = TaskStatus.INTERPRETING.value
        validate_transition(TaskStatus.INTERPRETING, TaskStatus.RESOLVING_TARGETS)
        follow_task.status = TaskStatus.RESOLVING_TARGETS.value
        validate_transition(TaskStatus.RESOLVING_TARGETS, TaskStatus.PLANNING)
        follow_task.status = TaskStatus.PLANNING.value
        validate_transition(TaskStatus.PLANNING, TaskStatus.READY)
        follow_task.status = TaskStatus.READY.value
        await session.commit()
        try:
            runner.submit(follow_task.id)
        except RuntimeError:
            # Runner unavailable: fail the follow-up honestly instead of
            # leaving it stuck in CREATED.
            follow_task.status = TaskStatus.FAILED.value
            follow_task.error_code = "COLLECTION_QUEUE_UNAVAILABLE"
            follow_task.error_message = "Task runner is unavailable; retry after startup."
            follow_task.completed_at = _now_utc()
            await session.commit()
            break
        rounds.append(
            FollowUpRound(follow_task.id, intent.reason, [a.capability for a in intent.actions])
        )
        # Exactly one round per user-initiated task: when this follow-up
        # completes, the runner hook will see source="agent_loop" and stop.
        break

    return rounds


def _now_utc():
    from datetime import UTC, datetime

    return datetime.now(UTC)


async def _resolve_restricted(session: AsyncSession, intent, original_ids: set[uuid.UUID]):
    """Resolve targets restricted to the original task's device IDs."""
    from app.inventory.resolver import TargetResolver

    devices = await TargetResolver(session).resolve(intent.targets)
    restricted = [d for d in devices if d.id in original_ids]
    # A named device outside the original scope is a scope widening attempt:
    # refuse rather than silently narrow.
    if len(restricted) < len(devices):
        raise NetcomplyError(
            "Follow-up targets fall outside the original task's scope.",
            code=ErrorCode.PERMISSION_DENIED,
            http_status=403,
        )
    return restricted
