"""Official SDK Streamable HTTP transport mounted inside Netcomply."""

from __future__ import annotations

from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from app.core.errors import NetcomplyError
from app.core.ratelimit import check_rate_limit
from app.mcp.auth import actor_from_request


def create_mcp_server():
    from mcp.server import MCPServer

    server = MCPServer("Netcomply", version="1")
    from app.mcp.tools import register_tools

    register_tools(server)
    return server


class AuthenticatedMCP:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope.get("path") == "/mcp" and not scope.get("root_path"):
            # A standalone route has no Mount to set the SDK's path prefix.
            scope = {**scope, "root_path": "/mcp"}
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope, receive)
        try:
            async with actor_from_request(request):
                client = request.client.host if request.client else "unknown"
                check_rate_limit(f"mcp:{request.state.mcp_actor.username}:{client}", 120)
                await self.app(scope, receive, send)
        except NetcomplyError as exc:
            response = JSONResponse(
                status_code=exc.http_status,
                content={"error": {"code": exc.code.value, "message": exc.message}},
            )
            await response(scope, receive, send)


def mount_mcp(app: FastAPI, *, enabled: bool) -> None:
    if not enabled:
        return
    server = create_mcp_server()
    transport = server.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        max_request_body_size=1_048_576,
    )
    app.state.mcp_server = server
    authenticated = AuthenticatedMCP(transport)
    # Starlette accepts any ASGI callable; its stub expects a request handler.
    app.add_route("/mcp", authenticated)  # type: ignore[arg-type]
    app.mount("/mcp", authenticated)
