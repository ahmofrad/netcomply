"""Intent schema validation (PRD §13, TESTING.md §5).

LLM output is untrusted: malformed shapes and smuggled fields are rejected.
"""

import pytest
from pydantic import ValidationError

from app.ai.schemas import parse_intent
from app.core.errors import ErrorCode, NetcomplyError


def _valid() -> dict:
    return {
        "intent_version": "1.0",
        "operation": "observe",
        "targets": {"devices": ["SW-HQ-01"]},
        "actions": [{"capability": "interface.list", "parameters": {"oper_status": "down"}}],
        "reason": "test",
    }


def test_valid_intent_parses():
    intent = parse_intent(_valid())
    assert intent.operation == "observe"
    assert intent.targets.devices == ["SW-HQ-01"]


def test_requires_approval_field_is_rejected():
    payload = _valid()
    payload["requires_approval"] = False  # AI must never decide approval
    with pytest.raises(NetcomplyError) as exc:
        parse_intent(payload)
    assert exc.value.code == ErrorCode.INTENT_SCHEMA_INVALID


def test_unknown_extra_field_rejected():
    payload = _valid()
    payload["evil"] = "DROP TABLE devices;"
    with pytest.raises(NetcomplyError):
        parse_intent(payload)


def test_wrong_version_rejected():
    payload = _valid()
    payload["intent_version"] = "2.0"
    with pytest.raises(NetcomplyError) as exc:
        parse_intent(payload)
    assert exc.value.code == ErrorCode.INTENT_SCHEMA_INVALID


def test_empty_actions_rejected():
    payload = _valid()
    payload["actions"] = []
    with pytest.raises(NetcomplyError):
        parse_intent(payload)


def test_bad_operation_rejected():
    payload = _valid()
    payload["operation"] = "destroy"
    with pytest.raises(NetcomplyError):
        parse_intent(payload)


def test_bare_model_validation_error():
    """Direct model validation (unwrapped) raises pydantic's own error."""
    from app.ai.schemas import Intent

    with pytest.raises(ValidationError):
        Intent.model_validate({})
