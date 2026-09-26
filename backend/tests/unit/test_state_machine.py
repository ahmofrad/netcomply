"""Task state machine tests (TASK_LIFECYCLE.md §3, TESTING.md §16)."""

import pytest

from app.core.enums import TaskStatus
from app.tasks.state import InvalidTransitionError, validate_transition


@pytest.mark.parametrize(
    "from_state,to_state",
    [
        ("CREATED", "INTERPRETING"),
        ("INTERPRETING", "RESOLVING_TARGETS"),
        ("RESOLVING_TARGETS", "PLANNING"),
        ("PLANNING", "READY"),
        ("READY", "AWAITING_APPROVAL"),
        ("READY", "EXECUTING"),
        ("AWAITING_APPROVAL", "APPROVED"),
        ("AWAITING_APPROVAL", "REJECTED"),
        ("AWAITING_APPROVAL", "EXPIRED"),
        ("APPROVED", "PRECHECK"),
        ("PRECHECK", "EXECUTING"),
        ("EXECUTING", "VERIFYING"),
        ("EXECUTING", "PARTIAL"),
        ("VERIFYING", "SUCCESS"),
        ("VERIFYING", "FAILED"),
    ],
)
def test_valid_transitions(from_state, to_state):
    validate_transition(TaskStatus(from_state), TaskStatus(to_state))


@pytest.mark.parametrize(
    "from_state,to_state",
    [
        ("CREATED", "EXECUTING"),
        ("CREATED", "APPROVED"),
        ("SUCCESS", "EXECUTING"),
        ("FAILED", "READY"),
        ("REJECTED", "APPROVED"),
        ("CANCELLED", "EXECUTING"),
        ("AWAITING_APPROVAL", "EXECUTING"),
        ("INTERPRETING", "EXECUTING"),
    ],
)
def test_invalid_transitions_rejected(from_state, to_state):
    with pytest.raises(InvalidTransitionError) as exc:
        validate_transition(TaskStatus(from_state), TaskStatus(to_state))
    assert exc.value.code.value == "TASK_STATE_CONFLICT"
