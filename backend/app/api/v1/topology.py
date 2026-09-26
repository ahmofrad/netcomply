"""Topology API: network graph from CDP/LLDP neighbors."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, require
from app.database.session import get_db
from app.topology.service import TopologyService

router = APIRouter(prefix="/topology", tags=["topology"])


def _serialize(graph) -> dict:
    return {
        "nodes": graph.nodes,
        "edges": graph.edges,
        "built_at": graph.built_at,
        "devices_total": graph.devices_total,
        "devices_failed": graph.devices_failed,
    }


@router.get("")
async def get_topology(
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.read")),
):
    graph = await TopologyService(session).build()
    return _serialize(graph)


@router.post("/refresh")
async def refresh_topology(
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("device.test")),
):
    graph = await TopologyService(session).build(force=True)
    return _serialize(graph)
