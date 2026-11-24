"""Official MCP SDK handshake and typed calls without a database dependency."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app.core.auth import CurrentUser

EXPECTED_TOOLS = {
    "inventory_search",
    "device_observations_get",
    "capability_catalog_list",
    "task_create",
    "task_get",
    "plan_get",
    "approved_task_execute",
    "execution_get",
    "collection_run_request",
}


async def _client_app(monkeypatch):
    @asynccontextmanager
    async def authenticated(request):
        request.state.mcp_actor = CurrentUser(None, frozenset({"device.read"}))
        request.scope["state"] = {"mcp_actor": request.state.mcp_actor}
        yield request.state.mcp_actor

    monkeypatch.setattr("app.mcp.server.actor_from_request", authenticated)
    monkeypatch.setattr("app.mcp.server.check_rate_limit", lambda *args: None)
    from app.mcp.server import AuthenticatedMCP, create_mcp_server

    server = create_mcp_server()
    transport_app = server.streamable_http_app(
        streamable_http_path="/", stateless_http=True, json_response=True
    )
    return server, AuthenticatedMCP(transport_app)


async def test_official_client_discovers_exact_catalog_through_stateless_mount(monkeypatch):
    server, app = await _client_app(monkeypatch)
    async with server.session_manager.run():
        async with httpx2.ASGITransport(app=app) as transport:
            async with httpx2.AsyncClient(
                transport=transport, base_url="http://localhost:8000"
            ) as http:
                async with Client(
                    streamable_http_client("http://localhost:8000/", http_client=http),
                    mode="legacy",
                ) as mcp:
                    assert {tool.name for tool in (await mcp.list_tools()).tools} == EXPECTED_TOOLS


async def test_official_client_calls_typed_operation_and_rejects_unknown_fields(monkeypatch):
    server, app = await _client_app(monkeypatch)

    @asynccontextmanager
    async def fake_session():
        yield SimpleNamespace()

    monkeypatch.setattr("app.mcp.tools.get_sessionmaker", lambda: fake_session)
    monkeypatch.setattr(
        "app.inventory.service.InventoryService.list_devices",
        AsyncMock(return_value=([], 0)),
    )
    async with server.session_manager.run():
        async with httpx2.ASGITransport(app=app) as transport:
            async with httpx2.AsyncClient(
                transport=transport, base_url="http://localhost:8000"
            ) as http:
                async with Client(
                    streamable_http_client("http://localhost:8000/", http_client=http),
                    mode="legacy",
                ) as mcp:
                    result = await mcp.call_tool("inventory_search", {"input": {}})
                    assert result.is_error is False, result.content[0].text
                    assert result.structured_content["page"]["limit"] == 50
                    rejected = await mcp.call_tool(
                        "approved_task_execute", {"input": {"skip_precheck": True}}
                    )
                    assert rejected.is_error is True
                    assert "Traceback" not in rejected.content[0].text


async def test_mounted_official_client_works_at_public_mcp_url(monkeypatch):
    from fastapi import FastAPI

    from app.mcp.server import mount_mcp

    app = FastAPI()
    mount_mcp(app, enabled=True)
    server = app.state.mcp_server

    @asynccontextmanager
    async def authenticated(request):
        request.state.mcp_actor = CurrentUser(None, frozenset({"device.read"}))
        request.scope["state"] = {"mcp_actor": request.state.mcp_actor}
        yield request.state.mcp_actor

    monkeypatch.setattr("app.mcp.server.actor_from_request", authenticated)
    monkeypatch.setattr("app.mcp.server.check_rate_limit", lambda *args: None)
    async with server.session_manager.run():
        async with httpx2.ASGITransport(app=app) as transport:
            async with httpx2.AsyncClient(
                transport=transport, base_url="http://localhost:8000"
            ) as http:
                async with Client(
                    streamable_http_client("http://localhost:8000/mcp", http_client=http),
                    mode="legacy",
                ) as mcp:
                    assert {tool.name for tool in (await mcp.list_tools()).tools} == EXPECTED_TOOLS


async def test_disabled_mount_does_not_register_route():
    from fastapi import FastAPI

    from app.mcp.server import mount_mcp

    app = FastAPI()
    mount_mcp(app, enabled=False)
    assert not any(getattr(route, "path", None) == "/mcp" for route in app.routes)
