"""AI provider abstraction (PRD §13 AI-001)."""

from __future__ import annotations

from typing import Any, Protocol


class AIProvider(Protocol):
    """Translates natural-language requests into raw intent dicts, and
    summarizes already-parsed task results for the operator.

    Providers must return plain data; schema/capability/permission validation
    happens in the service layer, never in the provider (CAPABILITIES.md §14).
    """

    async def interpret(
        self,
        message: str,
        *,
        context: list[dict[str, Any]],
        inventory_digest: list[dict[str, Any]],
    ) -> dict[str, Any]: ...

    async def summarize(
        self,
        question: str,
        results_summary: dict[str, Any],
    ) -> str:
        """One short operator-facing summary of NORMALIZED results.

        Input is bounded and redacted by the caller. Must never receive
        credentials, raw configs, or secret-bearing payloads.
        """
        ...

    async def title_for(self, first_message: str) -> str:
        """A short (3-6 word) session title from the first message.
        Callers must provide a deterministic fallback on failure."""
        ...
