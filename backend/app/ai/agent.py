"""Agent loop (PRD §13a): backend-owned multi-step read investigation.

After an OBSERVE task completes its primary pass, the backend runs up to
MAX_ROUNDS bounded read-only follow-up rounds when additional evidence from the
same or adjacent managed devices can answer the operator's request better:

1. builds a bounded, redacted, value-bearing digest of results gathered so far;
2. asks the AI whether more reads would resolve the question or `"done": true`;
3. validates any proposed follow-up through the identical control-plane pipeline
   (parse_intent → capability allow-list → parameter validation → RBAC check →
   TargetResolver over enabled inventory → deduplication);
4. refuses any write, PLAN/VERIFY, external MCP/NetBox, or blind wildcard scope;
5. executes each follow-up round as a first-class persisted OBSERVE task
   (`source="agent_loop"`, `parent_task_id=task.id`) with full audit trail.

Recursion safety: `task.source == "agent_loop"` ALWAYS returns [] immediately.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.digests import build_followup_evidence
from app.ai.schemas import FollowupDone, Intent
from app.ai.service import AIService
from app.audit.service import AuditService
from app.capabilities import registry as capability_registry
from app.core.enums import AuditEventType, TaskStatus
from app.core.errors import ErrorCode, NetcomplyError
from app.core.logging import get_logger
from app.models.chat import TaskResult
from app.models.inventory import Device
from app.models.tasks import Task, TaskAction, TaskTarget

log = get_logger(__name__)

MAX_ROUNDS = 3
MAX_FOLLOWUP_TARGETS = 10

_EXCLUDED_CAPABILITIES = frozenset(
    {
        "external.mcp.invoke",
        "netbox.inventory_import",
        "netbox.inventory_import_confirm",
    }
)


class FollowUpRound:
    """One completed follow-up round's metadata for chat digest and UI."""

    __slots__ = ("task_id", "round_number", "reason", "capabilities", "status", "devices")

    def __init__(
        self,
        task_id: uuid.UUID,
        reason: str,
        capabilities: list[str],
        *,
        round_number: int = 1,
        status: str = TaskStatus.READY.value,
        devices: list[str] | None = None,
    ) -> None:
        self.task_id = task_id
        self.round_number = round_number
        self.reason = reason
        self.capabilities = capabilities
        self.status = status
        self.devices = devices or []


def _all_read_observe(intent: Intent) -> bool:
    if intent.operation != "observe":
        return False
    for action in intent.actions:
        if action.capability in _EXCLUDED_CAPABILITIES:
            return False
        capability = capability_registry.get(action.capability)
        if capability.access != "read":
            return False
    return True


async def _load_requester_permissions(
    session: AsyncSession, requester_id: uuid.UUID | None
) -> set[str] | None:
    """Resolve the originating user's effective permissions for RBAC fencing."""
    if requester_id is None:
        return None
    from sqlalchemy.orm import selectinload

    from app.models.rbac import Role, User

    try:
        result = await session.execute(
            select(User)
            .where(User.id == requester_id)
            .options(selectinload(User.roles).selectinload(Role.permissions))
        )
        user = result.scalars().all()
    except Exception:
        return None
    if not user:
        return None
    u = user[0]
    if not getattr(u, "enabled", True):
        return set()
    return {p.name for role in u.roles for p in role.permissions}


async def _load_device_names(
    session: AsyncSession, device_ids: set[uuid.UUID]
) -> dict[uuid.UUID, str]:
    if not device_ids:
        return {}
    try:
        rows = (
            (await session.execute(select(Device).where(Device.id.in_(device_ids)))).scalars().all()
        )
        return {d.id: d.hostname for d in rows}
    except Exception:
        return {}


def _signature(
    capability: str, device_ids: list[uuid.UUID], parameters: dict[str, Any]
) -> tuple[str, tuple[str, ...], str]:
    return (
        capability,
        tuple(sorted(str(did) for did in device_ids)),
        json.dumps(parameters or {}, sort_keys=True, default=str),
    )


async def run_followup_rounds(
    session: AsyncSession,
    task: Task,
    runner: Any,
    *,
    max_rounds: int = MAX_ROUNDS,
) -> list[FollowUpRound]:
    """Run up to `max_rounds` bounded read-only follow-up rounds for an OBSERVE task.

    Every follow-up is persisted as a first-class OBSERVE task (`source="agent_loop"`,
    `parent_task_id=task.id`) with identical validation and audit trail.
    """
    if task.source == "agent_loop" or bool(
        task.intent_json
        and any(
            action.get("capability") in _EXCLUDED_CAPABILITIES
            for action in task.intent_json.get("actions", [])
        )
    ):
        return []
    if task.task_type != "OBSERVE" or task.status not in (
        TaskStatus.VERIFYING.value,
        TaskStatus.SUCCESS.value,
        TaskStatus.PARTIAL.value,
    ):
        return []
    if not task.chat_session_id or not task.original_prompt:
        return []

    original_ids: set[uuid.UUID] = {
        t.device_id
        for t in (await session.execute(select(TaskTarget).where(TaskTarget.task_id == task.id)))
        .scalars()
        .all()
        if t.device_id is not None
    }
    if not original_ids:
        return []

    rows = (
        (await session.execute(select(TaskResult).where(TaskResult.task_id == task.id)))
        .scalars()
        .all()
    )
    if not rows:
        return []

    from app.inventory.resolver import TargetResolver

    resolver = TargetResolver(session)
    inventory_digest = await resolver.inventory_digest()
    device_names = await _load_device_names(session, original_ids)
    for item in inventory_digest:
        # Digest carries hostnames; device_names maps UUID -> hostname from DB.
        _ = item

    requester_permissions = await _load_requester_permissions(session, task.requester_id)
    if requester_permissions is not None and len(requester_permissions) == 0:
        return []

    evidence_rounds: list[dict[str, Any]] = [
        build_followup_evidence(rows, device_names, round_index=0)
    ]
    seen_signatures: set[tuple[str, tuple[str, ...], str]] = set()
    executed_steps: list[dict[str, Any]] = []
    orig_device_list = sorted(original_ids, key=str)
    for act in (task.intent_json or {}).get("actions", []):
        cap_name = str(act.get("capability", ""))
        params = act.get("parameters") or {}
        if cap_name:
            seen_signatures.add(_signature(cap_name, orig_device_list, params))
            executed_steps.append(
                {
                    "round": 0,
                    "capability": cap_name,
                    "targets": [device_names.get(d, str(d)) for d in orig_device_list],
                    "parameters": params,
                }
            )

    orig_targets_json = (task.intent_json or {}).get("targets") or {}
    original_unscoped = not orig_targets_json.get("devices") and not orig_targets_json.get(
        "device_filters"
    )

    ai = AIService()
    audit = AuditService(session)
    rounds: list[FollowUpRound] = []

    for round_index in range(max_rounds):
        round_num = round_index + 1
        context = [
            {
                "role": "assistant",
                "content": (
                    f"Round {round_index} evidence: "
                    + json.dumps(evidence_rounds[-1], default=str)[:3000]
                ),
            }
        ]
        followup_payload = {
            "evidence_rounds": evidence_rounds,
            "executed_steps": executed_steps,
        }
        try:
            decision = await ai.interpret(
                task.original_prompt,
                context=context,
                inventory_digest=inventory_digest,
                allow_done=True,
                followup_payload=followup_payload,
            )
        except Exception:
            break

        if decision is None or isinstance(decision, FollowupDone):
            break
        if not isinstance(decision, Intent) or not _all_read_observe(decision):
            break

        # Enforce originating user's RBAC on every follow-up capability.
        if requester_permissions is not None:
            if any(
                capability_registry.get(a.capability).permission not in requester_permissions
                for a in decision.actions
            ):
                break

        # Scope fence: refuse blind wildcard widening when primary request was scoped.
        has_explicit_devices = bool(decision.targets.devices)
        has_filters = bool(
            decision.targets.device_filters
            and decision.targets.device_filters.model_dump(exclude_none=True)
        )
        if not has_explicit_devices and not has_filters and not original_unscoped:
            break

        try:
            devices = await resolver.resolve(decision.targets)
        except Exception:
            break
        if not devices or len(devices) > MAX_FOLLOWUP_TARGETS:
            break

        resolved_ids = [d.id for d in devices]
        new_sigs = [_signature(a.capability, resolved_ids, a.parameters) for a in decision.actions]
        if all(sig in seen_signatures for sig in new_sigs):
            break
        seen_signatures.update(new_sigs)

        for d in devices:
            device_names[d.id] = d.hostname

        follow_task = Task(
            task_type="OBSERVE",
            status=TaskStatus.CREATED.value,
            chat_session_id=task.chat_session_id,
            parent_task_id=task.id,
            original_prompt=task.original_prompt,
            source="agent_loop",
            requester_id=task.requester_id,
            intent_version=decision.intent_version,
            intent_json=decision.model_dump(),
        )
        session.add(follow_task)
        await session.flush()
        await audit.record(
            AuditEventType.TASK_CREATED,
            task_id=follow_task.id,
            metadata={"agent_loop_round": round_num, "parent_task": str(task.id)},
        )
        for device in devices:
            session.add(TaskTarget(task_id=follow_task.id, device_id=device.id))
        for sequence, action in enumerate(decision.actions):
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

        if hasattr(runner, "execute_observe_inline"):
            await runner.execute_observe_inline(session, follow_task)
            follow_rows = (
                (
                    await session.execute(
                        select(TaskResult).where(TaskResult.task_id == follow_task.id)
                    )
                )
                .scalars()
                .all()
            )
            rounds.append(
                FollowUpRound(
                    follow_task.id,
                    decision.reason,
                    [a.capability for a in decision.actions],
                    round_number=round_num,
                    status=follow_task.status,
                    devices=[d.hostname for d in devices],
                )
            )
            if follow_rows:
                evidence_rounds.append(
                    build_followup_evidence(follow_rows, device_names, round_index=round_num)
                )
            for act in decision.actions:
                executed_steps.append(
                    {
                        "round": round_num,
                        "capability": act.capability,
                        "targets": [d.hostname for d in devices],
                        "parameters": act.parameters,
                    }
                )
            if follow_task.status not in (
                TaskStatus.SUCCESS.value,
                TaskStatus.PARTIAL.value,
            ):
                break
        else:
            try:
                runner.submit(follow_task.id)
            except RuntimeError:
                follow_task.status = TaskStatus.FAILED.value
                follow_task.error_code = "COLLECTION_QUEUE_UNAVAILABLE"
                follow_task.error_message = "Task runner is unavailable; retry after startup."
                follow_task.completed_at = datetime.now(UTC)
                await session.commit()
                break
            rounds.append(
                FollowUpRound(
                    follow_task.id,
                    decision.reason,
                    [a.capability for a in decision.actions],
                    round_number=round_num,
                    status=follow_task.status,
                    devices=[d.hostname for d in devices],
                )
            )
            break

    return rounds


async def _resolve_restricted(session: AsyncSession, intent: Intent, original_ids: set[uuid.UUID]):
    """Resolve targets restricted to the original task's device IDs."""
    from app.inventory.resolver import TargetResolver

    devices = await TargetResolver(session).resolve(intent.targets)
    restricted = [d for d in devices if d.id in original_ids]
    if len(restricted) < len(devices):
        raise NetcomplyError(
            "Follow-up targets fall outside the original task's scope.",
            code=ErrorCode.PERMISSION_DENIED,
            http_status=403,
        )
    return restricted
