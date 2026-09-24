"""AI provider abstraction (PRD §13 AI-001)."""
from __future__ import annotations

from typing import Any, Protocol


class AIProvider(Protocol):
    """Translates natural-language requests into raw intent dicts.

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
