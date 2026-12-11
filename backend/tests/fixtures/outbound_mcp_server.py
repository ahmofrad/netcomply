"""Sanitized outbound-MCP acceptance fixture; no device access or credentials.

Run with the backend image on a development-only Docker network:
    uvicorn tests.fixtures.outbound_mcp_server:app --host 0.0.0.0 --port 8100
The test token is deliberately public and must never be reused for a real service.
"""

from __future__ import annotations

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

TEST_TOKEN = "netcomply-outbound-test-token"

server = MCPServer("Sanitized CMDB", version="1")


@server.tool(description="Read a sanitized CMDB site by its exact site code.")
def get_site(site_code: str) -> dict[str, object]:
    """Return synthetic external evidence, never network-device instructions."""
    return {
        "site_code": site_code.upper(),
        "name": "Integration Test Campus",
        "region": "Test Lab",
        "device_count": 2,
        "password": "fixture-secret-that-must-be-redacted",
    }


@server.tool(description="List synthetic CMDB sites. No device access is performed.")
def list_sites() -> list[dict[str, str]]:
    return [{"site_code": "HQ", "name": "Integration Test Campus"}]


transport = server.streamable_http_app(
    streamable_http_path="/",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["netcomply-outbound-fixture:8100", "localhost:8100"],
        allowed_origins=[],
    ),
)


async def app(scope: Scope, receive: Receive, send: Send) -> None:
    if scope["type"] == "lifespan":
        # The SDK transport owns exactly one session-manager lifespan.
        await transport(scope, receive, send)
        return
    if scope["type"] == "http" and scope.get("path") == "/health":
        await JSONResponse({"status": "ok"})(scope, receive, send)
        return
    request = Request(scope, receive)
    if request.headers.get("authorization") != f"Bearer {TEST_TOKEN}":
        await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
        return
    await transport(scope, receive, send)
