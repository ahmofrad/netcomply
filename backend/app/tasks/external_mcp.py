"""Outbound MCP execution and bounded, redacted result serialization."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.core.auth import CurrentUser
from app.core.enums import AuditEventType, TaskStatus
from app.core.errors import ErrorCode, NetcomplyError
from app.core.security import redact_deep
from app.integrations.mcp_client import invoke_tool
from app.integrations.mcp_intent import validate_tool_arguments
from app.integrations.mcp_service import McpIntegrationService
from app.models.chat import TaskResult
from app.models.tasks import Task, TaskTarget


async def create_external_task(
    session: AsyncSession,
    runner,
    *,
    server_id: uuid.UUID,
    tool_name: str,
    arguments: dict[str, Any],
    schema_hash: str | None,
    actor: CurrentUser,
) -> Task:
    """Use the exact same task pipeline as a validated chat MCP intent."""
    if not actor.is_authenticated:
        raise NetcomplyError(
            "An authenticated user is required for external MCP tools.",
            code=ErrorCode.PERMISSION_DENIED,
            http_status=403,
        )
    actor.require("mcp.invoke")
    actor_id = actor.id
    if actor_id is None:
        raise NetcomplyError(
            "An authenticated user is required for external MCP tools.",
            code=ErrorCode.PERMISSION_DENIED,
            http_status=403,
        )
    service = McpIntegrationService(session)
    if schema_hash is None:
        # Explicit operator requests bind to the schema discovered for this
        # request. The shared pipeline re-resolves it before execution.
        server = await service.require_access(actor, server_id)
        if not await service.preference_enabled(actor_id, server_id):
            raise NetcomplyError(
                "You disabled this MCP server in your personal MCP menu.",
                code=ErrorCode.MCP_SERVER_DISABLED,
                http_status=409,
            )
        if not server.enabled or tool_name not in (server.allowed_tools_json or []):
            raise NetcomplyError(
                "This MCP tool is not allowlisted and enabled.",
                code=ErrorCode.MCP_TOOL_NOT_ALLOWED,
                http_status=403,
            )
        from app.integrations.mcp_client import discover_tools

        tools = await discover_tools(server)
        tool = next((item for item in tools if item.name == tool_name), None)
        if tool is None:
            raise NetcomplyError(
                "The allowlisted MCP tool no longer exists.",
                code=ErrorCode.MCP_TOOL_CHANGED,
                http_status=409,
            )
        schema_hash = tool.schema_hash
    else:
        _, tool = await service.resolve(
            server_id=server_id, name=tool_name, schema_hash=schema_hash, user_id=actor.id
        )
    validate_tool_arguments(tool, arguments)
    params = {
        "server_id": str(server_id),
        "server_name": "",
        "tool": tool_name,
        "schema_hash": schema_hash,
        "arguments": arguments,
    }
    from app.tasks.service import TaskService

    return await TaskService(session, runner).create_explicit(
        task_type="OBSERVE",
        targets={"devices": []},
        actions=[{"capability": "external.mcp.invoke", "parameters": params}],
        requester_id=actor.id,
        current_user=actor,
        source="api",
        source_metadata={"target_type": "mcp_server", "server_id": str(server_id)},
    )


async def execute_external_task(session: AsyncSession, task: Task, runner) -> None:
    """Call one registered tool once; no device driver or agent-loop entry."""
    actions = list((task.intent_json or {}).get("actions", []))
    if len(actions) != 1 or actions[0].get("capability") != "external.mcp.invoke":
        raise ValueError("External MCP task must have exactly one fixed action")
    params = actions[0]["parameters"]
    await runner._transition(session, task, TaskStatus.EXECUTING)
    target = (
        await session.execute(select(TaskTarget).where(TaskTarget.task_id == task.id))
    ).scalar_one()
    await AuditService(session).record(AuditEventType.EXECUTION_STARTED, task_id=task.id)
    await session.commit()
    try:
        from app.core.auth import load_permissions

        permissions = (
            await load_permissions(session, task.requester_id)
            if task.requester_id is not None
            else frozenset()
        )
        if not {"mcp.use", "mcp.invoke"}.issubset(permissions):
            raise NetcomplyError(
                "The requester no longer has MCP execution permission.",
                code=ErrorCode.PERMISSION_DENIED,
                http_status=403,
            )
        service = McpIntegrationService(session)
        server, tool = await service.resolve(
            server_id=uuid.UUID(params["server_id"]),
            name=params["tool"],
            schema_hash=params["schema_hash"],
            user_id=task.requester_id,
        )
        result = await invoke_tool(server, tool, params["arguments"])
        data = {
            "target_type": "mcp_server",
            "server_name": server.name,
            "tool": tool.name,
            **result,
        }
        target.status = "SUCCESS" if result["success"] else "FAILED"
        result_status = "SUCCESS" if result["success"] else "FAILED"
    except NetcomplyError as exc:
        data = {"target_type": "mcp_server", "error_code": exc.code.value, "message": exc.message}
        target.status = "FAILED"
        result_status = "FAILED"
    session.add(
        TaskResult(
            task_id=task.id,
            device_id=None,
            result_type="mcp_observation",
            status=result_status,
            result_json=data,
        )
    )
    await AuditService(session).record(
        AuditEventType.MCP_TOOL_CALLED,
        task_id=task.id,
        metadata={
            "server_id": params["server_id"],
            "tool": params["tool"],
            "status": result_status,
        },
    )
    await runner._transition(
        session, task, TaskStatus.SUCCESS if result_status == "SUCCESS" else TaskStatus.FAILED
    )
    task.completed_at = datetime.now(UTC)
    await AuditService(session).record(
        AuditEventType.EXECUTION_COMPLETED,
        task_id=task.id,
        metadata={
            "succeeded": int(result_status == "SUCCESS"),
            "failed": int(result_status == "FAILED"),
        },
    )
    await session.commit()
    await runner._update_chat_summary(session, task)


def bounded_remote_value(
    value: Any,
    *,
    depth: int = 0,
    budget: list[int] | None = None,
    byte_cap: int = 65536,
) -> Any:
    """Redact and shape remote data, then bound its actual JSON representation."""
    limit = max(0, min(1024 * 1024, byte_cap, budget[0] if budget is not None else byte_cap))
    sanitized = _sanitize_remote_value(value, depth=depth)
    if isinstance(value, str):
        sanitized = _fit_remote_text(sanitized, min(limit, 16386))
    fitted = _fit_remote_value(sanitized, limit)[0]
    return fitted if _remote_json_size(fitted) <= limit else "[TRUNCATED]"


def _sanitize_remote_value(value: Any, *, depth: int) -> Any:
    if depth > 8:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        return {
            redact_deep(str(key)[:128]): _sanitize_remote_value(item, depth=depth + 1)
            for key, item in list(redact_deep(value).items())[:100]
        }
    if isinstance(value, list):
        return [_sanitize_remote_value(item, depth=depth + 1) for item in value[:100]]
    if isinstance(value, str):
        # Never split a UTF-8 codepoint while bounding a string to 16 KiB.
        return redact_deep(value).encode("utf-8")[:16384].decode("utf-8", errors="ignore")
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value if -(2**53) <= value <= 2**53 else "[TRUNCATED NUMBER]"
    if isinstance(value, float):
        import math

        return value if math.isfinite(value) else "[TRUNCATED NUMBER]"
    return f"[UNSUPPORTED {type(value).__name__}]"


def _fit_remote_value(value: Any, limit: int) -> tuple[Any, bool]:
    """Fit JSON bytes; stop siblings after any item has been shortened."""
    if isinstance(value, str):
        if _remote_json_size(value) <= min(limit, 16386):
            return value, False
        return _fit_remote_text(value, min(limit, 16386)), True
    if _remote_json_size(value) <= limit:
        return value, False
    if isinstance(value, dict):
        output: dict[str, Any] = {}
        for key, item in value.items():
            overhead = _remote_json_size({**output, key: None}) - 4
            fitted, changed = _fit_remote_value(item, max(0, limit - overhead))
            candidate = {**output, key: fitted}
            if changed or _remote_json_size(candidate) > limit:
                break
            output[key] = fitted
        return output, True
    if isinstance(value, list):
        items: list[Any] = []
        for item in value:
            overhead = _remote_json_size([*items, None]) - 4
            fitted, changed = _fit_remote_value(item, max(0, limit - overhead))
            candidate_list = [*items, fitted]
            if changed or _remote_json_size(candidate_list) > limit:
                break
            items.append(fitted)
        return items, True
    if isinstance(value, str):
        return _fit_remote_text(value, limit), True
    return "[TRUNCATED]", True


def _fit_remote_text(value: str, limit: int) -> str:
    text = value.encode("utf-8")[: max(0, limit - 2)].decode("utf-8", errors="ignore")
    while text and _remote_json_size(text) > limit:
        size = _remote_json_size(text)
        text = text[: max(0, min(len(text) - 1, len(text) * limit // size))]
    return text


def _remote_json_size(value: Any) -> int:
    """Measure both API escaping choices, including container syntax."""
    import json

    try:
        return max(
            len(json.dumps(value).encode("utf-8")),
            len(json.dumps(value, ensure_ascii=False).encode("utf-8")),
        )
    except (TypeError, ValueError, OverflowError):
        return 65537
