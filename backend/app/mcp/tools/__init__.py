"""The nine controlled operations exposed to authenticated internal assistants."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError

from app.core.errors import NetcomplyError
from app.database.session import get_sessionmaker
from app.mcp.errors import as_tool_error, unexpected_tool_error
from app.mcp.schemas import (
    CapabilityCatalogList,
    CollectionRunRequest,
    DeviceObservationsGet,
    ExecutionGet,
    InventorySearch,
    TaskCreate,
    TaskIdInput,
)
from app.mcp.tools import capabilities, collection, inventory, tasks


def _actor(context: Context):
    request_context = context.request_context
    if request_context is None:
        raise ToolError(
            '{"error":{"code":"PERMISSION_DENIED","message":"Authentication required."}}'
        )
    request = request_context.request
    if request is None:
        raise ToolError(
            '{"error":{"code":"PERMISSION_DENIED","message":"Authentication required."}}'
        )
    actor = getattr(request.state, "mcp_actor", None)
    if actor is None:
        raise ToolError(
            '{"error":{"code":"PERMISSION_DENIED","message":"Authentication required."}}'
        )
    return actor


def _register(server, *, name: str, input_type: type, handler) -> None:
    """Bind public input to per-call actor/session without leaking either into JSON schema."""

    async def operation(input: Any, context: Context) -> dict[str, object]:
        try:
            async with get_sessionmaker()() as session:
                return await handler(**input.model_dump(), session=session, actor=_actor(context))
        except NetcomplyError as exc:
            raise as_tool_error(exc) from exc
        except ToolError:
            raise
        except Exception as exc:
            # Clients receive no traceback or secret-bearing exception details.
            raise unexpected_tool_error() from exc

    operation.__name__ = name
    operation.__annotations__["input"] = input_type
    server.tool(name=name, structured_output=True)(operation)


def register_tools(server) -> None:
    definitions = [
        ("inventory_search", InventorySearch, inventory.search),
        ("device_observations_get", DeviceObservationsGet, inventory.observations),
        ("capability_catalog_list", CapabilityCatalogList, capabilities.catalog),
        ("task_create", TaskCreate, tasks.create),
        ("task_get", TaskIdInput, tasks.get),
        ("plan_get", TaskIdInput, tasks.plan),
        ("approved_task_execute", TaskIdInput, tasks.execute),
        ("execution_get", ExecutionGet, tasks.execution),
        ("collection_run_request", CollectionRunRequest, collection.request_run),
    ]
    for name, input_type, handler in definitions:
        _register(server, name=name, input_type=input_type, handler=handler)

    # The SDK-generated outer model defaults to allowing extras; Netcomply's
    # nested input models are strict and the public outer schema must match.
    for info in server._tool_manager.list_tools():
        info.parameters["additionalProperties"] = False
