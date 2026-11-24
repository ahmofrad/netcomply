"""Manual collection request through the shared asynchronous owner."""

from __future__ import annotations

from app.inventory.collection_service import CollectionService
from app.mcp.tools.serialization import serialize_collection_run


async def request_run(*, session, actor) -> dict[str, object]:
    actor.require("device.test")
    run = await CollectionService(session, _runner()).request_run(trigger="manual", actor=actor)
    return serialize_collection_run(run)


def _runner():
    from app.execution.runner import get_runner

    return get_runner()
