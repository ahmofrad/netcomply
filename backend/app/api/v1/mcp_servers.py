"""Admin registration/discovery and authorized outbound MCP invocation (API §18b)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, require
from app.core.ratelimit import rate_limit
from app.database.session import get_db
from app.execution.runner import get_runner
from app.integrations.mcp_service import McpIntegrationService
from app.tasks.external_mcp import create_external_task

router = APIRouter(prefix="/mcp-servers", tags=["outbound-mcp"])


class McpServerCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=r"^[a-z][a-z0-9_\-]{0,63}$")
    url: str = Field(min_length=8, max_length=512)
    enabled: bool = True
    verify_tls: bool = True
    bearer_token: str | None = Field(default=None, max_length=4096)
    allowed_tools: list[str] = Field(default_factory=list, max_length=100)
    group_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)


class McpServerUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str | None = Field(default=None, min_length=8, max_length=512)
    enabled: bool | None = None
    verify_tls: bool | None = None
    bearer_token: str | None = Field(default=None, max_length=4096)
    clear_token: bool = False
    allowed_tools: list[str] | None = Field(default=None, max_length=100)
    group_ids: list[uuid.UUID] | None = Field(default=None, max_length=100)


class McpUserPreference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


class McpInvoke(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool: str = Field(min_length=1, max_length=128)
    arguments: dict = Field(default_factory=dict)
    schema_hash: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


@router.get("/templates")
async def list_templates(
    _current: CurrentUser = Depends(require("mcp.read")),
):
    from app.integrations.mcp_templates import MCP_CONNECTOR_TEMPLATES

    return {"items": MCP_CONNECTOR_TEMPLATES}


@router.get("")
async def list_servers(
    session: AsyncSession = Depends(get_db), current: CurrentUser = Depends(require("mcp.read"))
):
    return {"items": await McpIntegrationService(session).list_for_user(current)}


@router.post("", status_code=201)
async def create_server(
    payload: McpServerCreate,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("mcp.manage")),
):
    service = McpIntegrationService(session)
    server = await service.create(
        name=payload.name,
        url=payload.url,
        enabled=payload.enabled,
        verify_tls=payload.verify_tls,
        token=payload.bearer_token,
        allowed_tools=payload.allowed_tools,
        group_ids=payload.group_ids,
        actor=current,
    )
    result = service.serialize(server, group_ids=await service.server_group_ids(server.id))
    await session.commit()
    return result


@router.patch("/{server_id}")
async def update_server(
    server_id: uuid.UUID,
    payload: McpServerUpdate,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("mcp.manage")),
):
    service = McpIntegrationService(session)
    server = await service.update(
        server_id,
        url=payload.url,
        enabled=payload.enabled,
        verify_tls=payload.verify_tls,
        token=payload.bearer_token,
        clear_token=payload.clear_token,
        allowed_tools=payload.allowed_tools,
        group_ids=payload.group_ids,
        actor=current,
    )
    result = service.serialize(server, group_ids=await service.server_group_ids(server.id))
    await session.commit()
    return result


@router.patch("/{server_id}/preference")
async def set_preference(
    server_id: uuid.UUID,
    payload: McpUserPreference,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("mcp.use")),
):
    result = await McpIntegrationService(session).set_user_preference(
        server_id, payload.enabled, current
    )
    await session.commit()
    return result


@router.delete("/{server_id}", status_code=204)
async def delete_server(
    server_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("mcp.manage")),
):
    await McpIntegrationService(session).delete(server_id, current)
    await session.commit()


@router.post(
    "/{server_id}/discover", dependencies=[Depends(rate_limit("mcp.discover", per_minute=20))]
)
async def discover(
    server_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("mcp.manage")),
):
    from app.integrations.mcp_client import discover_tools

    server = await McpIntegrationService(session).get(server_id)
    try:
        tools = await discover_tools(server)
    finally:
        from app.audit.service import AuditService
        from app.core.enums import AuditEventType

        await AuditService(session).record(
            AuditEventType.MCP_SERVER_DISCOVERED,
            actor_user_id=current.id,
            metadata={"server_id": str(server_id)},
        )
        await session.commit()
    return {
        "items": [
            {**tool.model_dump(), "allowlisted": tool.name in (server.allowed_tools_json or [])}
            for tool in tools
        ],
        "discovered_total": len(tools),
    }


@router.post(
    "/{server_id}/tools",
    dependencies=[Depends(rate_limit("mcp.discover", per_minute=20))],
)
async def authorized_tools(
    server_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("mcp.invoke")),
):
    # Explicitly check the separate menu/use permission too; invocation and
    # administrative discovery remain independent role grants.
    current.require("mcp.use")
    _, discovered = await McpIntegrationService(session).authorized_descriptors(current, server_id)
    # The MCP SDK stub types this list as non-iterable; it is a normal list.
    from typing import cast

    from app.integrations.mcp_client import ExternalTool

    tools = cast("list[ExternalTool]", discovered)
    return {
        "items": [{**tool.model_dump(), "allowlisted": True} for tool in tools],
        "discovered_total": len(tools),
    }


@router.post(
    "/{server_id}/invoke",
    status_code=202,
    dependencies=[Depends(rate_limit("mcp.invoke", per_minute=20))],
)
async def invoke(
    server_id: uuid.UUID,
    payload: McpInvoke,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("mcp.invoke")),
):
    task = await create_external_task(
        session,
        get_runner(),
        server_id=server_id,
        tool_name=payload.tool,
        arguments=payload.arguments,
        schema_hash=payload.schema_hash,
        actor=current,
    )
    return {"task_id": str(task.id), "status": task.status}
