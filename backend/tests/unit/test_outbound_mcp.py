"""Outbound official-MCP transport and bounded/redacted result tests."""

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx2
import pytest

from app.core.auth import CurrentUser
from app.integrations.mcp_client import discover_tools, invoke_tool


@asynccontextmanager
async def _db_context():
    yield SimpleNamespace()


@asynccontextmanager
async def actor_context(request):
    request.state.mcp_actor = CurrentUser(None, frozenset({"device.read"}))
    yield request.state.mcp_actor


async def _server_app():
    from app.mcp.server import AuthenticatedMCP, create_mcp_server

    server = create_mcp_server()
    transport = server.streamable_http_app(
        streamable_http_path="/", stateless_http=True, json_response=True
    )
    return server, AuthenticatedMCP(transport)


async def test_official_transport_discovers_and_invokes_typed_tool(monkeypatch):
    monkeypatch.setattr("app.mcp.server.actor_from_request", actor_context)
    monkeypatch.setattr("app.mcp.server.check_rate_limit", lambda *args: None)
    monkeypatch.setattr("app.mcp.tools.get_sessionmaker", lambda: _db_context)
    monkeypatch.setattr(
        "app.inventory.service.InventoryService.list_devices",
        AsyncMock(return_value=([], 0)),
    )
    server, app = await _server_app()
    backend = SimpleNamespace(url="http://localhost:8000/", encrypted_token=None, verify_tls=True)
    from app.integrations import mcp_client

    real_connect = mcp_client._connect

    @asynccontextmanager
    async def injection(server, *, http_transport=None, timeout=15):  # noqa: ASYNC109
        async with real_connect(
            server, http_transport=httpx2.ASGITransport(app=app), timeout=timeout
        ) as client:
            yield client

    monkeypatch.setattr(mcp_client, "_connect", injection)
    async with server.session_manager.run():
        tools = await discover_tools(backend)
        assert "inventory_search" in {tool.name for tool in tools}
        tool = next(tool for tool in tools if tool.name == "inventory_search")
        result = await invoke_tool(backend, tool, {"input": {"limit": 1}})
        assert result["success"] is True, result["data"]
        assert result["data"]["structured"] == {
            "items": [],
            "page": {"limit": 1, "offset": 0, "total": 0},
        }
        assert "topsecret" not in str(result["data"])


async def test_text_mirror_remains_json_after_redaction():
    import json

    from mcp.types import CallToolResult, TextContent

    from app.integrations.mcp_client import _serialize_result

    raw = json.dumps({"password": "topsecret", "status": "ok"})
    result = CallToolResult(
        content=[TextContent(type="text", text=raw)],
        structuredContent={"password": "topsecret", "status": "ok"},
        isError=False,
    )
    serialized = _serialize_result(result)
    assert serialized["data"]["structured"]["password"] == "[REDACTED]"
    text = serialized["data"]["content"][0]["text"]
    assert json.loads(text)["password"] == "[REDACTED]"
    assert "topsecret" not in text


async def test_netbox_json_string_becomes_structured_observation():
    from mcp.types import CallToolResult, TextContent

    from app.integrations.mcp_client import _serialize_result, observation_summary

    document = {
        "found": True,
        "rack": {"name": "R16", "site": "Afranet", "u_height": 38},
        "devices": [{"name": "R16-ToR-SW", "position": 32}],
        "power_feeds": [{"name": "R16", "description": "5658W drawn"}],
    }
    raw = json.dumps(document)
    result = CallToolResult(
        content=[TextContent(type="text", text=raw)],
        structuredContent={"result": raw},
        isError=False,
    )
    serialized = _serialize_result(result)
    assert serialized["data"]["structured"] == document
    summary = observation_summary("netbox_rack_inventory", serialized["data"]["structured"])
    assert "R16" in summary
    assert "Afranet" in summary
    assert "1 recorded items" in summary
    assert "5658W drawn" in summary
    assert len(summary) < 500


async def test_netbox_large_inventory_wrapper_decodes_but_content_stays_bounded():
    from mcp.types import CallToolResult, TextContent

    from app.integrations.mcp_client import _serialize_result

    raw = json.dumps(
        {
            "devices": [
                {"id": index, "name": f"SW-{index:03d}", "description": "x" * 2000}
                for index in range(100)
            ]
        }
    )
    assert len(raw.encode("utf-8")) > 65536
    result = CallToolResult(
        content=[TextContent(type="text", text=raw)],
        structuredContent={"result": raw},
        isError=False,
    )
    serialized = _serialize_result(result, inventory_read=True)
    assert len(serialized["data"]["structured"]["devices"]) == 100
    assert serialized["truncated"]["byte_cap"] == 65536
    assert serialized["truncated"]["transport_event_cap"] == 2 * 1024 * 1024
    assert serialized["truncated"]["json_wrapper_cap"] == 768 * 1024
    # The generic remote-content mirror remains at its original 64 KiB cap;
    # inventory reads use only the bounded structured records for mapping.
    assert len(serialized["data"]["content"][0]["text"]) < len(raw)


async def test_streamable_transport_uses_bounded_large_event_ceiling(monkeypatch):
    from app.integrations import mcp_client

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    class FakeHttp:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    class FakeTimeout:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    def transport(url, *, http_client, max_sse_event_size):
        assert url == "https://netbox.invalid/mcp"
        assert max_sse_event_size == 2 * 1024 * 1024
        return object()

    monkeypatch.setattr(mcp_client.asyncio, "timeout", FakeTimeout)
    monkeypatch.setattr(mcp_client.httpx2, "AsyncClient", FakeHttp)
    monkeypatch.setattr(mcp_client.httpx2, "Timeout", FakeTimeout)
    import mcp
    import mcp.client.streamable_http

    monkeypatch.setattr(mcp, "Client", FakeClient)
    monkeypatch.setattr(mcp.client.streamable_http, "streamable_http_client", transport)
    async with mcp_client._connect(
        SimpleNamespace(url="https://netbox.invalid/mcp", encrypted_token=None, verify_tls=True)
    ):
        pass


@pytest.fixture
def remote_tool():
    return SimpleNamespace(
        name="get_device",
        schema_hash="a" * 64,
        input_schema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    )


def test_arguments_reject_missing_and_unknown_fields(remote_tool):
    from app.core.errors import NetcomplyError
    from app.integrations.mcp_intent import validate_tool_arguments

    validate_tool_arguments(remote_tool, {"name": "SW-LAB-01"})
    for args in ({}, {"name": "SW-LAB-01", "command": "reload"}, {"name": 42}):
        with pytest.raises(NetcomplyError):
            validate_tool_arguments(remote_tool, args)


def test_schema_rejects_reference_and_wrong_root():
    from app.core.errors import NetcomplyError
    from app.integrations.mcp_client import _validate_schema

    for schema in (
        {"type": "object", "properties": {"value": {"$ref": "file:///etc/passwd"}}},
        {"type": "array", "items": {"type": "string"}},
    ):
        with pytest.raises(NetcomplyError):
            _validate_schema(schema)


async def test_discovery_rejects_repeating_server_cursor():
    from app.core.errors import NetcomplyError
    from app.integrations import mcp_client

    class RepeatingPageSession:
        async def list_tools(self, params=None):
            return SimpleNamespace(tools=[], next_cursor="repeat-me")

    with pytest.raises(NetcomplyError) as caught:
        await mcp_client._catalog(SimpleNamespace(session=RepeatingPageSession()))
    assert caught.value.code.value == "MCP_SERVER_UNAVAILABLE"


def test_remote_output_is_bounded_and_redacted():
    from app.tasks.external_mcp import bounded_remote_value

    data = bounded_remote_value(
        {
            "password": "topsecret",
            "nested": {"token": "abc"},
            "text": "x" * 100,
        }
    )
    assert data["password"] == "[REDACTED]"
    assert data["nested"]["token"] == "[REDACTED]"
