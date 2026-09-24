"""OpenAI-compatible chat-completions provider (PRD §13 AI-001).

Works with OpenAI, Azure OpenAI (compatible endpoints), and local servers
implementing /chat/completions (vLLM, Ollama, LiteLLM). Returns raw dicts;
the service layer owns all validation.
"""
from __future__ import annotations

import json
from typing import Any

import httpx

from app.ai.prompts import build_user_message, system_prompt
from app.core.config import get_settings
from app.core.errors import ErrorCode, NetcomplyError
from app.core.logging import get_logger

log = get_logger(__name__)


class OpenAIProvider:
    name = "openai"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport  # test hook

    async def interpret(
        self,
        message: str,
        *,
        context: list[dict[str, Any]],
        inventory_digest: list[dict[str, Any]],
    ) -> dict[str, Any]:
        settings = get_settings()
        if not settings.ai_api_key:
            raise NetcomplyError(
                "AI provider is not configured (NETCOMPLY_AI_API_KEY missing).",
                code=ErrorCode.AI_PROVIDER_ERROR,
                http_status=503,
            )

        payload = {
            "model": settings.ai_model,
            "messages": [
                {"role": "system", "content": system_prompt()},
                {
                    "role": "user",
                    "content": build_user_message(
                        message, context=context, inventory_digest=inventory_digest
                    ),
                },
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0,
            "max_tokens": 1024,
        }

        try:
            async with httpx.AsyncClient(
                base_url=settings.ai_base_url,
                timeout=settings.ai_timeout_seconds,
                transport=self._transport,
                headers={"Authorization": f"Bearer {settings.ai_api_key}"},
            ) as client:
                response = await client.post("/chat/completions", json=payload)
        except httpx.TimeoutException as exc:
            raise NetcomplyError(
                "The AI provider timed out.",
                code=ErrorCode.AI_PROVIDER_ERROR,
                http_status=503,
            ) from exc
        except httpx.HTTPError as exc:
            raise NetcomplyError(
                "The AI provider is unreachable.",
                code=ErrorCode.AI_PROVIDER_ERROR,
                http_status=503,
            ) from exc

        if response.status_code != 200:
            log.warning(
                "ai_provider_http_error", status=response.status_code
            )  # body may contain provider details; never log it
            raise NetcomplyError(
                "The AI provider returned an error.",
                code=ErrorCode.AI_PROVIDER_ERROR,
                http_status=503,
            )

        try:
            content = response.json()["choices"][0]["message"]["content"]
            parsed = json.loads(content)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise NetcomplyError(
                "The AI provider returned a malformed response.",
                code=ErrorCode.AI_PROVIDER_ERROR,
                http_status=503,
            ) from exc
        if not isinstance(parsed, dict):
            raise NetcomplyError(
                "The AI provider returned a non-object response.",
                code=ErrorCode.AI_PROVIDER_ERROR,
                http_status=503,
            )
        return parsed
