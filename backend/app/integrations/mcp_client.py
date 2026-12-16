"""Bounded outbound Streamable HTTP MCP client using the official SDK."""

from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import asynccontextmanager
from typing import Any

import httpx2
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from app.core.errors import ErrorCode, NetcomplyError

MAX_SCHEMA_BYTES = 32768
# NetBox's full switch records can exceed the SDK's 64 KiB default even when
# the inventory preview accepts at most 100 rows. Bound transport and the JSON
# wrapper independently; generic persisted observations stay at 64 KiB.
MAX_MCP_SSE_EVENT_BYTES = 2 * 1024 * 1024
MAX_REMOTE_JSON_WRAPPER_BYTES = 768 * 1024


class ExternalTool(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=1000)
    input_schema: dict[str, Any]
    schema_hash: str


def _unavailable() -> NetcomplyError:
    return NetcomplyError(
        "The external MCP server is unavailable or returned an invalid response.",
        code=ErrorCode.MCP_SERVER_UNAVAILABLE,
        http_status=502,
    )


def _validate_schema(schema: Any, *, depth: int = 0) -> dict[str, Any]:
    if depth > 16 or not isinstance(schema, dict) or schema.get("type") != "object":
        raise _unavailable()
    if len(json.dumps(schema, default=str).encode("utf-8")) > MAX_SCHEMA_BYTES:
        raise _unavailable()
    for value in schema.values():
        if isinstance(value, dict):
            _validate_schema_metadata(value, depth + 1)
    return schema


def _validate_schema_metadata(value: Any, depth: int) -> None:
    """JSON Schema is data, never an import or executable code. Only $ref is
    forbidden: jsonschema never contacts remote resolvers, and local definitions
    are harmless data. Oversized schemas are bounded at the public boundary."""
    if depth > 16 or (isinstance(value, (dict, list)) and len(value) > 100):
        raise _unavailable()
    if isinstance(value, dict):
        reference = value.get("$ref")
        if reference is not None and (
            not isinstance(reference, str) or not reference.startswith("#/")
        ):
            raise _unavailable()
        for item in value.values():
            _validate_schema_metadata(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _validate_schema_metadata(item, depth + 1)
    elif isinstance(value, str):
        if len(value) > 4096:
            raise _unavailable()
    elif not isinstance(value, (int, float, bool, type(None))):
        raise _unavailable()


async def _catalog(client) -> list[ExternalTool]:
    from app.integrations.mcp_intent import validate_tool_schema

    tools: list[ExternalTool] = []
    cursor: str | None = None
    seen_cursors: set[str] = set()
    for _ in range(20):
        from mcp.types import PaginatedRequestParams

        page = await client.session.list_tools(
            params=PaginatedRequestParams(cursor=cursor) if cursor else None
        )
        for tool in page.tools:
            if len(tool.name) > 128 or any(item.name == tool.name for item in tools):
                raise _unavailable()
            raw_schema = (
                getattr(tool, "input_schema", None)
                or getattr(tool, "parameters", None)
                or getattr(tool, "inputSchema", None)
            )
            schema = _validate_schema(raw_schema)
            validate_tool_schema(schema)
            digest = hashlib.sha256(
                json.dumps(
                    {
                        "name": tool.name,
                        "description": tool.description or "",
                        "input_schema": schema,
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                ).encode("utf-8")
            ).hexdigest()
            tools.append(
                ExternalTool(
                    name=tool.name,
                    description=tool.description or "",
                    input_schema=schema,
                    schema_hash=digest,
                )
            )
            if len(tools) > 100:
                raise _unavailable()
        cursor = getattr(page, "next_cursor", None) or getattr(page, "nextCursor", None)
        if not cursor:
            return tools
        if cursor in seen_cursors:
            raise _unavailable()
        seen_cursors.add(cursor)
    raise _unavailable()


@asynccontextmanager
async def _connect(server, *, http_transport=None, timeout: int = 15):  # noqa: ASYNC109
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    from app.credentials.crypto import decrypt

    try:
        headers = (
            {"Authorization": f"Bearer {decrypt(server.encrypted_token)}"}
            if server.encrypted_token
            else {}
        )
        async with asyncio.timeout(timeout):
            async with httpx2.AsyncClient(
                transport=http_transport,
                headers=headers,
                verify=server.verify_tls,
                follow_redirects=False,
                timeout=httpx2.Timeout(timeout),
            ) as http:
                async with Client(
                    streamable_http_client(
                        server.url,
                        http_client=http,
                        max_sse_event_size=MAX_MCP_SSE_EVENT_BYTES,
                    ),
                    read_timeout_seconds=timeout,
                    mode="legacy",
                ) as client:
                    yield client
    except NetcomplyError:
        raise
    except Exception as exc:
        # Includes SDK task groups/protocol errors: upstream text may carry secrets.
        raise _unavailable() from exc


async def discover_tools(server) -> list[ExternalTool]:
    async with _connect(server) as client:
        try:
            return await _catalog(client)
        except NetcomplyError:
            raise
        except Exception as exc:
            raise _unavailable() from exc


def _decode_remote_json(value: Any) -> Any:
    if not isinstance(value, str) or len(value.encode("utf-8")) > MAX_REMOTE_JSON_WRAPPER_BYTES:
        return None
    try:
        decoded = json.loads(value)
    except (json.JSONDecodeError, ValueError):
        return None
    return decoded if isinstance(decoded, (dict, list)) else None


def _serialize_result(result, *, inventory_read: bool = False) -> dict[str, JsonValue]:
    from app.tasks.external_mcp import bounded_remote_value

    content = [
        {"type": "text", "text": item.text}
        for item in (result.content or [])[:50]
        if getattr(item, "type", None) == "text"
    ]
    structured = result.structured_content
    if isinstance(structured, dict) and set(structured) == {"result"}:
        # Some MCP servers put a JSON document in structuredContent.result.
        # Decode that representation as data; never evaluate it as instructions.
        structured = _decode_remote_json(structured["result"])
    if structured is None and len(content) == 1:
        structured = _decode_remote_json(content[0]["text"])
    return {
        "data": bounded_remote_value(
            {
                # Full source rows stay server-side in the dedicated import
                # preview; they are never persisted as a generic observation.
                "structured": structured if isinstance(structured, (dict, list)) else None,
                "content": content,
            },
            byte_cap=(768 * 1024 if inventory_read else 65536),
        ),
        "truncated": {
            "text": len(content) >= 50,
            "byte_cap": 65536,
            "transport_event_cap": MAX_MCP_SSE_EVENT_BYTES,
            "json_wrapper_cap": MAX_REMOTE_JSON_WRAPPER_BYTES,
        },
    }


def observation_summary(tool_name: str, structured: Any) -> str:
    """Deterministic, bounded display text; remote strings are never instructions."""
    if not isinstance(structured, dict):
        return "External observation received. Open the result to inspect its sanitized response."
    if tool_name == "netbox_rack_inventory":
        rack_value = structured.get("rack")
        rack: dict[str, Any] = rack_value if isinstance(rack_value, dict) else {}
        devices_value = structured.get("devices")
        devices: list[Any] = devices_value if isinstance(devices_value, list) else []
        feeds_value = structured.get("power_feeds")
        feeds: list[Any] = feeds_value if isinstance(feeds_value, list) else []
        lines = [
            f"Rack {rack.get('name', 'unknown')} at {rack.get('site', 'unknown site')}: "
            f"{len(devices)} recorded items, {rack.get('u_height', 'unknown')}U."
        ]
        for feed in feeds[:4]:
            if isinstance(feed, dict) and feed.get("description"):
                lines.append(f"Power {feed.get('name', 'feed')}: {feed['description']}")
        return "\n".join(lines)[:2000]
    if tool_name == "netbox_list_sites":
        sites_value = structured.get("sites")
        sites: list[Any] = sites_value if isinstance(sites_value, list) else []
        count = structured.get("count", len(sites))
        return f"NetBox returned {count} sites. Open the result to inspect the site inventory."
    if tool_name in {"netbox_get_device", "netbox_device_full"}:
        device_value = structured.get("device")
        device: dict[str, Any] = device_value if isinstance(device_value, dict) else structured
        name = device.get("name", "requested device")
        model = device.get("model", device.get("device_type", "unknown model"))
        return f"NetBox device {name}: {model}. Open the result for interfaces, site, and details."
    return "NetBox observation received. Open the result to inspect its sanitized response."


async def invoke_tool(server, tool: ExternalTool, arguments: dict[str, Any]) -> dict:
    from mcp.types import CallToolResult

    from app.integrations.mcp_intent import validate_tool_arguments

    async with _connect(server) as client:
        current = next((item for item in await _catalog(client) if item.name == tool.name), None)
        if current is None or current.schema_hash != tool.schema_hash:
            raise NetcomplyError(
                "The external tool schema changed. Discover tools and request it again.",
                code=ErrorCode.MCP_TOOL_CHANGED,
                http_status=409,
            )
        validate_tool_arguments(current, arguments)
        try:
            result = await client.session.call_tool(
                tool.name, arguments, allow_input_required=False, allow_claimed=False
            )
        except Exception as exc:
            raise _unavailable() from exc
        if not isinstance(result, CallToolResult):
            raise _unavailable()
        serialized = _serialize_result(
            result,
            inventory_read=tool.name in {"netbox_device_by_role", "netbox_device_full"},
        )
        data = serialized["data"]
        structured = data.get("structured") if isinstance(data, dict) else None
        return {
            "success": not result.is_error,
            "summary": observation_summary(tool.name, structured),
            **serialized,
        }
