"""Governed outbound MCP registry, group access, and invocation service."""

from __future__ import annotations

import uuid
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.core.enums import AuditEventType
from app.core.errors import ErrorCode, NetcomplyError, NotFoundError, ValidationFailedError
from app.credentials.crypto import encrypt
from app.integrations.mcp_client import ExternalTool, discover_tools
from app.integrations.mcp_lifecycle import lock_mcp_server_lifecycle
from app.models.mcp import (
    McpGroup,
    McpGroupMember,
    McpServer,
    McpServerGroupGrant,
    McpUserPreference,
)


def validate_url(url: str) -> str:
    from app.core.config import get_settings

    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValidationFailedError("MCP server URL must be an absolute HTTP(S) URL.")
    if parsed.username or parsed.password or parsed.fragment or parsed.query:
        raise ValidationFailedError(
            "MCP URL cannot contain credentials, query parameters, or fragments."
        )
    if not get_settings().is_development and parsed.scheme != "https":
        raise ValidationFailedError("Outbound MCP requires HTTPS outside development.")
    if len(url) > 512:
        raise ValidationFailedError("MCP server URL is too long.")
    return url


class McpIntegrationService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.audit = AuditService(session)

    @staticmethod
    def serialize(
        server: McpServer,
        *,
        group_ids: list[uuid.UUID] | None = None,
        user_enabled: bool = True,
        accessible: bool = True,
        is_manager: bool = False,
    ) -> dict[str, Any]:
        return {
            "id": str(server.id),
            "name": server.name,
            "url": server.url,
            "enabled": server.enabled,
            "verify_tls": server.verify_tls,
            "has_token": bool(server.encrypted_token),
            "allowed_tools": list(server.allowed_tools_json or []),
            "group_ids": [str(group_id) for group_id in group_ids or []],
            "user_enabled": user_enabled,
            "accessible": is_manager or accessible,
        }

    async def get(self, server_id: uuid.UUID) -> McpServer:
        server = await self.session.get(McpServer, server_id)
        if server is None:
            raise NotFoundError("MCP server not found.")
        return server

    @staticmethod
    def is_manager(actor) -> bool:
        # The development auth bypass has no User identity, but it is still the
        # configured all-permissions manager. Actual calls always require a real
        # authenticated user in create_external_task/create_from_message.
        return "mcp.manage" in actor.permissions

    async def has_access(self, user_id: uuid.UUID, server_id: uuid.UUID) -> bool:
        return await self.any_group_access(user_id, [server_id]) != set()

    async def any_group_access(
        self, user_id: uuid.UUID, server_ids: list[uuid.UUID]
    ) -> set[uuid.UUID]:
        result = await self.session.execute(
            select(McpServerGroupGrant.server_id)
            .join(McpGroupMember, McpGroupMember.group_id == McpServerGroupGrant.group_id)
            .where(
                McpGroupMember.user_id == user_id,
                McpServerGroupGrant.server_id.in_(server_ids),
            )
        )
        return set(result.scalars())

    async def require_access(self, actor, server_id: uuid.UUID) -> McpServer:
        actor.require("mcp.use")
        server = await self.get(server_id)
        if actor.id is None or not await self.has_access(actor.id, server_id):
            raise NetcomplyError(
                "Your groups do not have access to this MCP server.",
                code=ErrorCode.PERMISSION_DENIED,
                http_status=403,
            )
        return server

    async def server_group_ids(self, server_id: uuid.UUID) -> list[uuid.UUID]:
        return list(
            (
                await self.session.execute(
                    select(McpServerGroupGrant.group_id).where(
                        McpServerGroupGrant.server_id == server_id
                    )
                )
            ).scalars()
        )

    async def preference_enabled(self, user_id: uuid.UUID, server_id: uuid.UUID) -> bool:
        return (
            await self.session.execute(
                select(McpUserPreference.enabled).where(
                    McpUserPreference.user_id == user_id,
                    McpUserPreference.server_id == server_id,
                )
            )
        ).scalar_one_or_none() is not False

    async def list_for_user(self, actor) -> list[dict[str, Any]]:
        manager = self.is_manager(actor)
        result: list[dict[str, Any]] = []
        servers = await self.list()
        authorized_ids = (
            await self.any_group_access(actor.id, [server.id for server in servers])
            if not manager and actor.id is not None
            else set()
        )
        grants = await self.group_grants() if manager else {}
        preferences = await self.preference_map(actor.id) if actor.id else {}
        for server in servers:
            if not manager and server.id not in authorized_ids:
                continue
            result.append(
                self.serialize(
                    server,
                    group_ids=grants.get(server.id, []) if manager else [],
                    user_enabled=preferences.get(server.id, True),
                    is_manager=manager,
                )
            )
        return result

    async def by_name(self, name: str) -> McpServer:
        server = (
            await self.session.execute(
                select(McpServer).where(func.lower(McpServer.name) == name.lower())
            )
        ).scalar_one_or_none()
        if server is None:
            raise NotFoundError("MCP server not found.")
        return server

    async def by_name_for_user(self, name: str, actor) -> McpServer:
        return await self.require_access(actor, (await self.by_name(name)).id)

    async def list(self) -> list[McpServer]:
        return list(
            (await self.session.execute(select(McpServer).order_by(McpServer.name))).scalars()
        )

    async def create(
        self,
        *,
        name: str,
        url: str,
        enabled: bool,
        verify_tls: bool,
        token: str | None,
        allowed_tools: list[str],
        group_ids: list[uuid.UUID],
        actor,
    ) -> McpServer:
        try:
            await self.by_name(name)
        except NotFoundError:
            pass
        else:
            raise ValidationFailedError("An MCP server with this name already exists.")
        server = McpServer(
            name=name,
            url=validate_url(url),
            enabled=enabled,
            verify_tls=verify_tls,
            encrypted_token=encrypt(token) if token else None,
            allowed_tools_json=allowed_tools,
        )
        self.session.add(server)
        await self.session.flush()
        await self.set_groups(server.id, group_ids, actor)
        await self.audit.record(
            AuditEventType.MCP_SERVER_CREATED,
            actor_user_id=actor.id,
            metadata={"server_id": str(server.id), "name": name},
        )
        return server

    async def group_grants(self) -> dict[uuid.UUID, list[uuid.UUID]]:
        grants: dict[uuid.UUID, list[uuid.UUID]] = {}
        rows = (
            await self.session.execute(
                select(McpServerGroupGrant.server_id, McpServerGroupGrant.group_id)
            )
        ).all()
        for server_id, group_id in rows:
            grants.setdefault(server_id, []).append(group_id)
        return grants

    async def preference_map(self, user_id: uuid.UUID) -> dict[uuid.UUID, bool]:
        rows = (
            await self.session.execute(
                select(McpUserPreference).where(McpUserPreference.user_id == user_id)
            )
        ).scalars()
        return {row.server_id: row.enabled for row in rows}

    async def set_groups(self, server_id: uuid.UUID, group_ids: list[uuid.UUID], actor) -> None:
        unique_ids = list(dict.fromkeys(group_ids))
        groups = list(
            (
                await self.session.execute(select(McpGroup).where(McpGroup.id.in_(unique_ids)))
            ).scalars()
        )
        if len(groups) != len(unique_ids):
            raise ValidationFailedError("One or more MCP access groups do not exist.")
        await self.session.execute(
            delete(McpServerGroupGrant).where(McpServerGroupGrant.server_id == server_id)
        )
        self.session.add_all(
            [McpServerGroupGrant(server_id=server_id, group_id=group_id) for group_id in unique_ids]
        )
        await self.audit.record(
            AuditEventType.MCP_SERVER_UPDATED,
            actor_user_id=actor.id,
            metadata={"server_id": str(server_id), "group_ids": [str(item) for item in unique_ids]},
        )

    async def update(
        self,
        server_id: uuid.UUID,
        *,
        url: str | None,
        enabled: bool | None,
        verify_tls: bool | None,
        token: str | None,
        clear_token: bool,
        allowed_tools: list[str] | None,
        group_ids: list[uuid.UUID] | None,
        actor,
    ) -> McpServer:
        server = await self.get(server_id)
        if url is not None:
            server.url = validate_url(url)
        if enabled is not None:
            server.enabled = enabled
        if verify_tls is not None:
            server.verify_tls = verify_tls
        if token:
            server.encrypted_token = encrypt(token)
        elif clear_token:
            server.encrypted_token = None
        if allowed_tools is not None:
            server.allowed_tools_json = allowed_tools
        if group_ids is not None:
            await self.set_groups(server_id, group_ids, actor)
        await self.audit.record(
            AuditEventType.MCP_SERVER_UPDATED,
            actor_user_id=actor.id,
            metadata={
                "server_id": str(server_id),
                "allowed_tools": allowed_tools,
                "enabled": enabled,
                "url": url,
            },
        )
        return server

    async def set_user_preference(
        self, server_id: uuid.UUID, enabled: bool, actor
    ) -> dict[str, Any]:
        server = await self.require_access(actor, server_id)
        if actor.id is not None:
            from app.core.auth import load_permissions

            if "mcp.use" not in await load_permissions(self.session, actor.id):
                raise NetcomplyError(
                    "MCP use permission is required to change a personal preference.",
                    code=ErrorCode.PERMISSION_DENIED,
                    http_status=403,
                )
            await self.session.merge(
                McpUserPreference(user_id=actor.id, server_id=server_id, enabled=enabled)
            )
        return self.serialize(
            server,
            group_ids=await self.server_group_ids(server.id) if self.is_manager(actor) else [],
            user_enabled=enabled,
        )

    async def delete(self, server_id: uuid.UUID, actor) -> None:
        try:
            from app.models.netbox_import import NetboxImportPreview
        except ImportError:  # NetBox import lands in a later commit (0016).
            NetboxImportPreview = None  # type: ignore[assignment]
        from app.models.tasks import TaskTarget

        async with lock_mcp_server_lifecycle(self.session, server_id):
            # Locking/lookup/history/delete and target creation all commit before release.
            server = await self.get(server_id)
            await self.session.refresh(server)
            history = (
                await self.session.execute(
                    select(TaskTarget)
                    .where(
                        TaskTarget.selector_metadata["target_type"].as_string() == "mcp_server",
                        TaskTarget.selector_metadata["server_id"].as_string() == str(server_id),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            import_history = None
            if NetboxImportPreview is not None:
                import_history = (
                    await self.session.execute(
                        select(NetboxImportPreview)
                        .where(NetboxImportPreview.source_server_id == server_id)
                        .limit(1)
                    )
                ).scalar_one_or_none()
            if history is not None or import_history is not None:
                raise NetcomplyError(
                    "This server has task history. Disable it instead of deleting history.",
                    code=ErrorCode.MCP_SERVER_HAS_HISTORY,
                    http_status=409,
                )
            await self.audit.record(
                AuditEventType.MCP_SERVER_DELETED,
                actor_user_id=actor.id,
                metadata={"server_id": str(server_id), "name": server.name},
            )
            await self.session.delete(server)

    async def all_allowed(self, user_id: uuid.UUID) -> list[dict[str, Any]]:
        """Only enabled, group-granted, personally enabled tools enter AI."""
        tools: list[dict[str, Any]] = []
        servers = await self.list()
        preferences = await self.preference_map(user_id)
        authorized_ids = await self.any_group_access(user_id, [server.id for server in servers])
        for server in servers:
            if (
                server.id not in authorized_ids
                or not server.enabled
                or preferences.get(server.id) is False
            ):
                continue
            try:
                available = await discover_tools(server)
            except NetcomplyError:
                continue
            for tool in available:
                if tool.name in (server.allowed_tools_json or []):
                    tools.append(
                        {
                            "server_id": str(server.id),
                            "server_name": server.name,
                            **tool.model_dump(),
                            "capability": f"mcp:{server.name}/{tool.name}",
                        }
                    )
        return tools

    async def authorized_descriptors(
        self, actor, server_id: uuid.UUID
    ) -> tuple[McpServer, list[ExternalTool]]:
        """Return only group-authorized and saved-allowlisted tool descriptors."""
        server = await self.require_access(actor, server_id)
        if not server.enabled:
            raise NetcomplyError(
                "The MCP server is disabled.",
                code=ErrorCode.MCP_SERVER_DISABLED,
                http_status=409,
            )
        if not await self.preference_enabled(actor.id, server_id):
            raise NetcomplyError(
                "You disabled this MCP server in your personal MCP menu.",
                code=ErrorCode.MCP_SERVER_DISABLED,
                http_status=409,
            )
        allowed = set(server.allowed_tools_json or [])
        tools = await discover_tools(server)
        return server, [tool for tool in tools if tool.name in allowed]

    async def resolve(
        self,
        *,
        server_id: uuid.UUID,
        name: str,
        schema_hash: str,
        user_id: uuid.UUID | None = None,
    ) -> tuple[McpServer, ExternalTool]:
        server = await self.get(server_id)
        if not server.enabled:
            raise NetcomplyError(
                "The MCP server is disabled.",
                code=ErrorCode.MCP_SERVER_DISABLED,
                http_status=409,
            )
        if user_id is None or not await self.has_access(user_id, server_id):
            raise NetcomplyError(
                "Your groups do not have access to this MCP server.",
                code=ErrorCode.PERMISSION_DENIED,
                http_status=403,
            )
        if not await self.preference_enabled(user_id, server_id):
            raise NetcomplyError(
                "You disabled this MCP server in your personal MCP menu.",
                code=ErrorCode.MCP_SERVER_DISABLED,
                http_status=409,
            )
        if name not in (server.allowed_tools_json or []):
            raise NetcomplyError(
                "This MCP tool is not allowlisted.",
                code=ErrorCode.MCP_TOOL_NOT_ALLOWED,
                http_status=403,
            )
        tools = await discover_tools(server)
        tool = next((item for item in tools if item.name == name), None)
        if tool is None:
            raise NetcomplyError(
                "The allowlisted MCP tool no longer exists.",
                code=ErrorCode.MCP_TOOL_CHANGED,
                http_status=409,
            )
        if schema_hash != tool.schema_hash:
            raise NetcomplyError(
                "The MCP tool schema changed. Discover it again.",
                code=ErrorCode.MCP_TOOL_CHANGED,
                http_status=409,
            )
        return server, tool
