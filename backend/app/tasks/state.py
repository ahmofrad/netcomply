"""Task state machine guard (TASK_LIFECYCLE.md §3, STATES.md §3).

All transitions go through this module; invalid transitions raise
TASK_STATE_CONFLICT. Centralizing the map keeps services honest.
"""
from __future__ import annotations

from app.core.enums import TaskStatus
from app.core.errors import ErrorCode, NetcomplyError

ALLOWED_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.CREATED: frozenset({TaskStatus.INTERPRETING, TaskStatus.CANCELLED}),
    TaskStatus.INTERPRETING: frozenset(
        {
            TaskStatus.RESOLVING_TARGETS,
            TaskStatus.UNSUPPORTED,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.RESOLVING_TARGETS: frozenset(
        {TaskStatus.PLANNING, TaskStatus.FAILED, TaskStatus.CANCELLED}
    ),
    TaskStatus.PLANNING: frozenset(
        {
            TaskStatus.READY,
            TaskStatus.BLOCKED,
            TaskStatus.UNSUPPORTED,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.READY: frozenset(
        {TaskStatus.AWAITING_APPROVAL, TaskStatus.EXECUTING, TaskStatus.CANCELLED}
    ),
    TaskStatus.AWAITING_APPROVAL: frozenset(
        {TaskStatus.APPROVED, TaskStatus.REJECTED, TaskStatus.EXPIRED, TaskStatus.CANCELLED}
    ),
    TaskStatus.APPROVED: frozenset({TaskStatus.PRECHECK, TaskStatus.EXPIRED, TaskStatus.CANCELLED}),
    TaskStatus.PRECHECK: frozenset(
        {TaskStatus.EXECUTING, TaskStatus.FAILED, TaskStatus.CANCELLED}
    ),
    TaskStatus.EXECUTING: frozenset(
        {
            TaskStatus.VERIFYING,
            TaskStatus.SUCCESS,
            TaskStatus.PARTIAL,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.VERIFYING: frozenset(
        {TaskStatus.SUCCESS, TaskStatus.PARTIAL, TaskStatus.FAILED}
    ),
}


class InvalidTransitionError(NetcomplyError):
    def __init__(self, from_state: TaskStatus, to_state: TaskStatus) -> None:
        super().__init__(
            f"Invalid task state transition: {from_state.value} -> {to_state.value}",
            code=ErrorCode.TASK_STATE_CONFLICT,
            http_status=409,
            details={"from": from_state.value, "to": to_state.value},
        )


def validate_transition(from_state: TaskStatus, to_state: TaskStatus) -> None:
    """No-op if allowed; raises TASK_STATE_CONFLICT otherwise.

    Terminal states have no outgoing transitions by construction (they are
    absent from ALLOWED_TRANSITIONS keys).
    """
    if to_state not in ALLOWED_TRANSITIONS.get(from_state, frozenset()):
        raise InvalidTransitionError(from_state, to_state)
