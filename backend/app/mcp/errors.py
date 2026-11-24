"""Bounded, secret-free errors for MCP tools and the transport boundary."""

from __future__ import annotations

import json
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent

from app.core.errors import ErrorCode, NetcomplyError
from app.core.security import redact_deep


def _bounded(value: Any, *, limit: int) -> Any:
    """Redact recursively, then bound device-originated strings and collections."""
    value = redact_deep(value)
    if isinstance(value, str):
        return value[:512]
    if isinstance(value, dict):
        return {
            str(key)[:128]: _bounded(item, limit=limit) for key, item in list(value.items())[:32]
        }
    if isinstance(value, list):
        return [_bounded(item, limit=limit) for item in value[:100]]
    encoded = json.dumps(value, default=str)
    if len(encoded) > limit:
        return {"truncated": True}
    return value


def error_payload(exc: NetcomplyError) -> dict[str, Any]:
    return {
        "error": {
            "code": exc.code.value,
            "message": _bounded(exc.message, limit=4096),
            "details": _bounded(exc.details, limit=4096),
        }
    }


def tool_error(exc: NetcomplyError) -> CallToolResult:
    payload = error_payload(exc)
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload, default=str))],
        structured_content=payload,
        is_error=True,
    )


def as_tool_error(exc: NetcomplyError) -> ToolError:
    # The SDK converts anticipated ToolError instances to isError results.
    return ToolError(json.dumps(error_payload(exc), default=str))


def unexpected_tool_error() -> ToolError:
    return ToolError(
        json.dumps({"error": {"code": ErrorCode.INTERNAL_ERROR.value, "message": "Tool failed."}})
    )
