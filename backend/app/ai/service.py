"""AI service: the only entry point for intent interpretation.

Pipeline (ADR-0001): provider output → strict schema validation →
capability allow-list → parameter validation. The provider never decides
approval, permissions, or capability existence.
"""

from __future__ import annotations

import inspect
from typing import Any

from app.ai.providers.base import AIProvider
from app.ai.providers.mock import MockAIProvider
from app.ai.schemas import (
    ChatAnswer,
    FollowupDone,
    Intent,
    parse_chat_answer,
    parse_followup_decision,
    parse_intent,
)
from app.capabilities import registry as capability_registry
from app.core.config import get_settings
from app.core.enums import TaskType
from app.core.security import redact_text

_NAME_RE_CACHE: dict[str, Any] = {}


def _hostname_mentioned(hostname: str, message: str) -> bool:
    """Case-insensitive mention with hostname-safe boundaries (hyphens are
    part of names like FW-HQ-01, so word boundaries must exclude them)."""
    import re

    pattern = _NAME_RE_CACHE.get(hostname)
    if pattern is None:
        pattern = re.compile(
            rf"(?<![A-Za-z0-9\-]){re.escape(hostname)}(?![A-Za-z0-9\-])", re.IGNORECASE
        )
        _NAME_RE_CACHE[hostname] = pattern
    return pattern.search(message) is not None


def get_provider() -> AIProvider:
    """Provider selection via environment (PRD §44 decision 1)."""
    name = get_settings().ai_provider
    if name == "mock":
        return MockAIProvider()
    if name == "openai":
        from app.ai.providers.openai import OpenAIProvider

        return OpenAIProvider()
    from app.core.errors import ErrorCode, NetcomplyError

    raise NetcomplyError(
        f"AI provider '{name}' is not configured in this build.",
        code=ErrorCode.AI_PROVIDER_ERROR,
        http_status=503,
    )


class AIService:
    def __init__(self, provider: AIProvider | None = None) -> None:
        self.provider = provider or get_provider()

    async def interpret(
        self,
        message: str,
        *,
        context: list[dict[str, Any]],
        inventory_digest: list[dict[str, Any]],
        knowledge_context: list[dict[str, Any]] | None = None,
        allow_done: bool = False,
        followup_payload: dict[str, Any] | None = None,
    ) -> Any:
        """Interpret with one automatic schema-repair retry (Item 7).

        If the first provider reply is malformed JSON or fails strict intent
        validation, retry once with a repair instruction appended. A second
        failure surfaces the original error unchanged.
        """
        from app.core.errors import NetcomplyError

        repair_hint: str | None = None
        for attempt in (1, 2):
            try:
                if (
                    allow_done
                    and followup_payload is not None
                    and hasattr(self.provider, "interpret_followup")
                ):
                    raw = await self.provider.interpret_followup(  # type: ignore[attr-defined]
                        message,
                        evidence_rounds=followup_payload.get("evidence_rounds", []),
                        inventory_digest=inventory_digest,
                        executed_steps=followup_payload.get("executed_steps", []),
                        repair_hint=repair_hint,
                    )
                else:
                    raw = await self._call_interpret(
                        message,
                        context=context,
                        inventory_digest=inventory_digest,
                        knowledge_context=knowledge_context,
                        repair_hint=repair_hint,
                    )
            except NetcomplyError as exc:
                if attempt == 1 and not repair_hint:
                    repair_hint = f"{exc.code.value}: {exc.message}"
                    continue
                raise
            try:
                if allow_done and isinstance(raw, dict) and raw.get("done") is True:
                    decision = parse_followup_decision(raw)
                    assert isinstance(decision, FollowupDone)
                    return decision
                return await self._finish_interpret(
                    raw,
                    message=message,
                    inventory_digest=inventory_digest,
                    prune_targets=not allow_done,
                )
            except NetcomplyError as exc:
                if attempt == 1:
                    repair_hint = f"{exc.code.value}: {exc.message}"
                    continue
                raise
        raise AssertionError("unreachable")  # pragma: no cover

    async def interpret_chat_turn(
        self,
        message: str,
        *,
        context: list[dict[str, Any]],
        inventory_digest: list[dict[str, Any]],
        session_results: list[dict[str, Any]] | None = None,
        knowledge_context: list[dict[str, Any]] | None = None,
    ) -> Intent | ChatAnswer:
        """Interpret a user chat message into either a validated Intent or a
        read-only conversational ChatAnswer over existing session context."""
        from app.core.errors import NetcomplyError

        if not hasattr(self.provider, "interpret_chat_turn"):
            return await self.interpret(
                message,
                context=context,
                inventory_digest=inventory_digest,
                knowledge_context=knowledge_context,
            )

        repair_hint: str | None = None
        for attempt in (1, 2):
            try:
                fn = self.provider.interpret_chat_turn  # type: ignore[attr-defined]
                params = inspect.signature(fn).parameters
                accepts_var = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
                kwargs: dict[str, Any] = {
                    "context": context,
                    "inventory_digest": inventory_digest,
                    "session_results": session_results,
                }
                if accepts_var or "knowledge_context" in params:
                    kwargs["knowledge_context"] = knowledge_context
                if accepts_var or "repair_hint" in params:
                    kwargs["repair_hint"] = repair_hint
                raw = await fn(message, **kwargs)
            except NetcomplyError as exc:
                if attempt == 1 and not repair_hint:
                    repair_hint = f"{exc.code.value}: {exc.message}"
                    continue
                raise
            try:
                if isinstance(raw, dict) and raw.get("operation") == "answer":
                    answer = parse_chat_answer(raw)
                    return ChatAnswer(
                        intent_version=answer.intent_version,
                        operation=answer.operation,
                        answer=redact_text(answer.answer),
                        referenced_task_ids=answer.referenced_task_ids,
                        reason=answer.reason,
                    )
                return await self._finish_interpret(
                    raw, message=message, inventory_digest=inventory_digest
                )
            except NetcomplyError as exc:
                if attempt == 1:
                    repair_hint = f"{exc.code.value}: {exc.message}"
                    continue
                raise
        raise AssertionError("unreachable")  # pragma: no cover

    async def _call_interpret(
        self,
        message: str,
        *,
        context: list[dict[str, Any]],
        inventory_digest: list[dict[str, Any]],
        knowledge_context: list[dict[str, Any]] | None = None,
        repair_hint: str | None = None,
    ):
        method = self.provider.interpret
        params = inspect.signature(method).parameters
        accepts_var = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        kwargs: dict[str, Any] = {
            "context": context,
            "inventory_digest": inventory_digest,
        }
        if (accepts_var or "knowledge_context" in params) and knowledge_context is not None:
            kwargs["knowledge_context"] = knowledge_context
        if (accepts_var or "repair_hint" in params) and repair_hint is not None:
            kwargs["repair_hint"] = repair_hint
        return await method(message, **kwargs)  # type: ignore[call-arg]

    async def _finish_interpret(
        self, raw, *, message, inventory_digest, prune_targets: bool = True
    ) -> Intent:
        actions = raw.get("actions") if isinstance(raw, dict) else None
        if actions and actions[0].get("capability", "").startswith("mcp:"):
            resolver = getattr(self.provider, "_resolve", None)
            if resolver is None:
                from app.core.errors import ErrorCode, NetcomplyError

                raise NetcomplyError(
                    "The external MCP catalog is not configured for this request.",
                    code=ErrorCode.MCP_TOOL_NOT_ALLOWED,
                    http_status=403,
                )
            raw = await resolver(raw)
        intent = parse_intent(raw)  # raises INTENT_SCHEMA_INVALID on bad shape
        self.validate_capabilities(intent)  # AI-003: allow-list + parameters
        self._normalize(intent)  # canonical enums after validation
        if prune_targets:
            self._prune_unnamed_targets(intent, message, inventory_digest)
        return intent

    @staticmethod
    def _prune_unnamed_targets(
        intent: Intent, message: str, inventory_digest: list[dict[str, Any]]
    ) -> None:
        """Deterministic target-scope guard (ARCHITECTURE.md §3 invariants).

        LLMs sometimes widen scope — e.g. "empty ports on FW-HQ-01" returning
        targets for every device in the digest. When the message explicitly
        names inventory hostnames, the intent's explicit target list may
        contain ONLY those names; model-added devices and grouping filters are
        dropped. Messages naming nothing ("all switches") are untouched.
        """
        named = [
            d["hostname"] for d in inventory_digest if _hostname_mentioned(d["hostname"], message)
        ]
        if not named:
            return
        named_lower = {n.lower() for n in named}
        kept = [d for d in intent.targets.devices if d.lower() in named_lower]
        if not kept:
            # Model named nothing usable — the message did. Scope to exactly
            # the named devices (filters dropped: they would widen scope).
            kept = named
        dropped = set(intent.targets.devices) - set(kept)
        if dropped or intent.targets.device_filters or kept != intent.targets.devices:
            intent.targets.devices = kept
            intent.targets.device_filters = None
            intent.reason += (
                " [backend: scope restricted to "
                + ", ".join(kept)
                + (f"; dropped: {', '.join(sorted(dropped))}" if dropped else "")
                + "]"
            )

    @staticmethod
    def _normalize(intent: Intent) -> None:
        """Normalize common LLM label variants onto canonical values.

        Models occasionally emit near-misses ("status" for "oper_status",
        trailing periods in reasons). Normalization is a post-validation
        convenience, never a trust boundary: unknown capabilities and bad
        shapes are already rejected.
        """
        for action in intent.actions:
            if action.capability == "interface.list":
                params = action.parameters
                if "status" in params and "oper_status" not in params:
                    params["oper_status"] = params.pop("status")

    @staticmethod
    def validate_capabilities(intent: Intent) -> None:
        """Capability allow-list + parameter validation (AI-003)."""
        for action in intent.actions:
            capability_registry.validate_parameters(action.capability, action.parameters)

    async def title_for(self, first_message: str) -> str:
        """Short session title from the first message (deterministic fallback
        is the caller's job)."""
        return await self.provider.title_for(first_message)

    async def summarize(self, question: str, results_summary: dict[str, Any]) -> str:
        """Summarize normalized results for chat display.

        The caller builds a bounded, redacted digest; the provider never sees
        raw device output or credentials. Callers must have a deterministic
        fallback — chat display never depends on the LLM.
        """
        return await self.provider.summarize(question, results_summary)

    @staticmethod
    def task_type_for(intent: Intent) -> TaskType:
        return {
            "observe": TaskType.OBSERVE,
            "plan": TaskType.PLAN,
            "change": TaskType.CHANGE,
            "verify": TaskType.VERIFY,
        }[intent.operation]
