"""AI service: the only entry point for intent interpretation.

Pipeline (ADR-0001): provider output → strict schema validation →
capability allow-list → parameter validation. The provider never decides
approval, permissions, or capability existence.
"""
from __future__ import annotations

from typing import Any

from app.ai.providers.base import AIProvider
from app.ai.providers.mock import MockAIProvider
from app.ai.schemas import Intent, parse_intent
from app.capabilities import registry as capability_registry
from app.core.config import get_settings
from app.core.enums import TaskType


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
    ) -> Intent:
        raw = await self.provider.interpret(
            message, context=context, inventory_digest=inventory_digest
        )
        intent = parse_intent(raw)  # raises INTENT_SCHEMA_INVALID on bad shape
        self.validate_capabilities(intent)  # AI-003: allow-list + parameters
        self._normalize(intent)  # canonical enums after validation
        return intent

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
            capability_registry.validate_parameters(
                action.capability, action.parameters
            )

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
