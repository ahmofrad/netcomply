"""Strict intent schema (PRD §13). LLM output is untrusted input;
extra fields — including any model-supplied requires_approval — are rejected."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

INTENT_VERSION = "1.0"


class IntentTargets(BaseModel):
    model_config = ConfigDict(extra="forbid")

    devices: list[str] = Field(default_factory=list, max_length=100)
    device_filters: DeviceFilters | None = None


class DeviceFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    site: str | None = None
    role: str | None = None
    tag: str | None = None


class IntentAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capability: str = Field(min_length=1, max_length=128)
    parameters: dict = Field(default_factory=dict)


class Intent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent_version: str = Field(pattern=r"^\d+\.\d+$")
    operation: Literal["observe", "plan", "change", "verify"]
    targets: IntentTargets
    actions: list[IntentAction] = Field(min_length=1, max_length=10)
    reason: str = Field(default="", max_length=1024)


class ChatAnswer(BaseModel):
    """Read-only conversational answer over existing session context/capabilities."""

    model_config = ConfigDict(extra="forbid")

    intent_version: str = Field(pattern=r"^\d+\.\d+$")
    operation: Literal["answer"]
    answer: str = Field(min_length=1, max_length=8000)
    referenced_task_ids: list[str] = Field(default_factory=list, max_length=10)
    reason: str = Field(default="", max_length=1024)


class FollowupDone(BaseModel):
    """Explicit signal from agent_loop that collected evidence is sufficient."""

    model_config = ConfigDict(extra="forbid")

    done: Literal[True]
    reason: str = Field(default="", max_length=1024)


def parse_intent(payload: dict) -> Intent:
    from app.core.errors import ErrorCode, NetcomplyError

    try:
        intent = Intent.model_validate(payload)
    except Exception as exc:
        raise NetcomplyError(
            "AI returned a malformed intent payload.",
            code=ErrorCode.INTENT_SCHEMA_INVALID,
            http_status=422,
        ) from exc
    if intent.intent_version != INTENT_VERSION:
        raise NetcomplyError(
            f"Unsupported intent version: {intent.intent_version}",
            code=ErrorCode.INTENT_SCHEMA_INVALID,
            http_status=422,
        )
    return intent


def parse_chat_answer(payload: dict) -> ChatAnswer:
    from app.core.errors import ErrorCode, NetcomplyError

    try:
        answer = ChatAnswer.model_validate(payload)
    except Exception as exc:
        raise NetcomplyError(
            "AI returned a malformed answer payload.",
            code=ErrorCode.INTENT_SCHEMA_INVALID,
            http_status=422,
        ) from exc
    if answer.intent_version != INTENT_VERSION:
        raise NetcomplyError(
            f"Unsupported intent version: {answer.intent_version}",
            code=ErrorCode.INTENT_SCHEMA_INVALID,
            http_status=422,
        )
    return answer


def parse_followup_decision(payload: dict) -> Intent | FollowupDone:
    from app.core.errors import ErrorCode, NetcomplyError

    if isinstance(payload, dict) and payload.get("done") is True:
        try:
            return FollowupDone.model_validate(payload)
        except Exception as exc:
            raise NetcomplyError(
                "AI returned a malformed follow-up stop payload.",
                code=ErrorCode.INTENT_SCHEMA_INVALID,
                http_status=422,
            ) from exc
    return parse_intent(payload)
