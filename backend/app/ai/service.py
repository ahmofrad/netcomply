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
        return intent

    @staticmethod
    def validate_capabilities(intent: Intent) -> None:
        """Capability allow-list + parameter validation (AI-003)."""
        for action in intent.actions:
            capability_registry.validate_parameters(
                action.capability, action.parameters
            )

    @staticmethod
    def task_type_for(intent: Intent) -> TaskType:
        return {
            "observe": TaskType.OBSERVE,
            "plan": TaskType.PLAN,
            "change": TaskType.CHANGE,
            "verify": TaskType.VERIFY,
        }[intent.operation]
