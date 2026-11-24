"""Official MCP client transport and disabled/authenticated endpoint contracts."""

from datetime import UTC, datetime, timedelta

import httpx2
import jwt
from mcp import Client
from mcp.client.streamable_http import streamable_http_client


async def _token(user_id: str) -> str:
    return jwt.encode(
        {"sub": user_id, "exp": datetime.now(UTC) + timedelta(minutes=5)},
        "test-jwt-secret-not-for-production",
        algorithm="HS256",
    )


async def test_disabled_mcp_has_no_route(client):
    assert (await client.post("/mcp", json={})).status_code == 404


async def test_missing_and_invalid_tokens_are_rejected(client, monkeypatch):
    monkeypatch.setenv("NETCOMPLY_MCP_ENABLED", "true")
    from app.core.config import get_settings
    from app.main import create_app

    get_settings.cache_clear()
    app = create_app()
    async with httpx2.ASGITransport(app=app) as transport:
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
            assert (await http.post("/mcp", json={})).status_code == 401
            response = await http.post("/mcp", json={}, headers={"Authorization": "Bearer invalid"})
            assert response.status_code == 401
            assert "invalid" not in response.text
            assert "Traceback" not in response.text


async def test_official_client_initializes_and_discovers_nine_tools(client, monkeypatch):
    monkeypatch.setenv("NETCOMPLY_MCP_ENABLED", "true")
    from sqlalchemy import select

    from app.core.config import get_settings
    from app.database.session import get_sessionmaker
    from app.main import create_app
    from app.models.rbac import User

    get_settings.cache_clear()
    app = create_app()
    async with get_sessionmaker()() as session:
        user_id = (
            await session.execute(select(User.id).where(User.username == "admin"))
        ).scalar_one()
    token = await _token(str(user_id))
    async with app.state.mcp_server.session_manager.run():
        async with httpx2.ASGITransport(app=app) as transport:
            async with httpx2.AsyncClient(
                transport=transport,
                base_url="http://localhost:8000",
                headers={"Authorization": f"Bearer {token}"},
            ) as http:
                async with Client(
                    streamable_http_client("http://localhost:8000/mcp", http_client=http),
                    mode="legacy",
                ) as mcp:
                    tools = await mcp.list_tools()
                    assert {tool.name for tool in tools.tools} == {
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
                    assert "approve" not in {tool.name for tool in tools.tools}
