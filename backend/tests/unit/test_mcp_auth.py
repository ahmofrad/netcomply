"""MCP uses existing identity authentication and request-local actor state."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import jwt
import pytest

from app.core.errors import NetcomplyError
from app.mcp.auth import actor_from_request, authenticate_mcp
from app.models.rbac import User


def _request(token: str | None):
    return SimpleNamespace(headers={"authorization": f"Bearer {token}"} if token else {})


async def test_missing_token_is_rejected(monkeypatch):
    monkeypatch.setenv("NETCOMPLY_AUTH_REQUIRED", "true")
    with pytest.raises(NetcomplyError) as exc:
        await authenticate_mcp(_request(None), AsyncMock())
    assert exc.value.http_status == 401


async def test_disabled_user_token_is_rejected_on_every_request(monkeypatch):
    monkeypatch.setenv("NETCOMPLY_JWT_SECRET", "mcp-test-secret")
    user_id = uuid4()
    token = jwt.encode(
        {"sub": str(user_id), "exp": datetime.now(UTC) + timedelta(minutes=5)},
        "mcp-test-secret",
        algorithm="HS256",
    )
    session = SimpleNamespace(get=AsyncMock(return_value=User(id=user_id, enabled=False)))
    with pytest.raises(NetcomplyError) as exc:
        await authenticate_mcp(_request(token), session)
    assert exc.value.http_status == 401


async def test_http_development_bypass_never_authenticates_mcp(monkeypatch):
    monkeypatch.setenv("NETCOMPLY_AUTH_REQUIRED", "false")
    monkeypatch.setenv("NETCOMPLY_ENVIRONMENT", "development")
    session = AsyncMock()
    session.__aenter__.return_value = SimpleNamespace()
    monkeypatch.setattr("app.mcp.auth.get_sessionmaker", lambda: lambda: session)
    request = SimpleNamespace(headers={}, state=SimpleNamespace(), scope={})
    with pytest.raises(NetcomplyError) as exc:
        async with actor_from_request(request):
            pass
    assert exc.value.http_status == 401


async def test_actor_is_scoped_to_current_request(monkeypatch):
    actor = SimpleNamespace(username="specific-user")
    request = SimpleNamespace(state=SimpleNamespace(), scope={})
    session = AsyncMock()
    session.__aenter__.return_value = SimpleNamespace()
    monkeypatch.setattr("app.mcp.auth.get_sessionmaker", lambda: lambda: session)
    monkeypatch.setattr("app.mcp.auth.authenticate_mcp", AsyncMock(return_value=actor))

    async with actor_from_request(request) as current:
        assert current is actor
        assert request.state.mcp_actor is actor
    assert request.state.mcp_actor is None
