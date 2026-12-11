"""Existing Netcomply JWT authentication for MCP requests and tool calls."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

from starlette.requests import Request

from app.core.auth import CurrentUser, decode_token, load_permissions
from app.core.errors import ErrorCode, NetcomplyError
from app.database.session import get_sessionmaker
from app.models.rbac import User


def _unauthenticated(message: str = "Authentication required.") -> NetcomplyError:
    return NetcomplyError(message, code=ErrorCode.PERMISSION_DENIED, http_status=401)


async def authenticate_mcp(request: Request, session) -> CurrentUser:
    header = request.headers.get("authorization", "")
    token = header.removeprefix("Bearer ").strip() if header.startswith("Bearer ") else None
    if not token:
        # EventSource cannot set headers; SSE clients pass the JWT as a
        # query parameter. Only accepted when the header is absent.
        token = request.query_params.get("token") or None
    if not token:
        raise _unauthenticated()
    try:
        payload = decode_token(token)
        user_id = uuid.UUID(payload["sub"])
    except (KeyError, ValueError, NetcomplyError) as exc:
        raise _unauthenticated("Invalid or expired token.") from exc
    user = await session.get(User, user_id)
    if user is None or not user.enabled:
        raise _unauthenticated("Account not found or disabled.")
    permissions = await load_permissions(session, user.id)
    return CurrentUser(user, permissions)


@asynccontextmanager
async def actor_from_request(request: Request):
    """Resolve the actor for every invocation, never cache it on the server."""
    request.state.mcp_actor = None
    try:
        # MCP always requires an identity-specific JWT. The HTTP development
        # bypass must never become a network-reachable administrator alias.
        async with get_sessionmaker()() as session:
            request.state.mcp_actor = await authenticate_mcp(request, session)
        yield request.state.mcp_actor
    finally:
        request.state.mcp_actor = None
