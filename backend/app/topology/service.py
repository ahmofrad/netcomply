"""Topology service: build a network graph from CDP/LLDP neighbors.

Collects neighbor.list from every enabled device, merges both sides of each
link into one edge, and separates managed nodes (in inventory) from unmanaged
hosts. Results are cached with a TTL — a refresh sweeps the network on demand.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NetcomplyError
from app.core.logging import get_logger
from app.devices.connect import open_device_driver
from app.models.inventory import Device

log = get_logger(__name__)

CACHE_TTL_SECONDS = 300


@dataclass
class TopologyGraph:
    nodes: list[dict[str, Any]] = field(default_factory=list)
    edges: list[dict[str, Any]] = field(default_factory=list)
    built_at: float = 0.0
    devices_total: int = 0
    devices_failed: int = 0


class TopologyService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def build(self, force: bool = False) -> TopologyGraph:
        cached = _cache.get("graph")
        now = time.time()
        if not force and cached is not None and now - cached.built_at < CACHE_TTL_SECONDS:
            return cached

        devices = list(
            (
                await self.session.execute(
                    select(Device).where(Device.enabled.is_(True)).order_by(Device.hostname)
                )
            )
            .scalars()
            .all()
        )
        managed_names = {d.hostname.lower(): d for d in devices}
        graph = TopologyGraph(devices_total=len(devices), built_at=now)

        semaphore = asyncio.Semaphore(5)

        from app.database.session import get_sessionmaker

        async def collect(device: Device):
            async with semaphore:
                # One session per concurrent collection — sharing a single
                # AsyncSession across awaits breaks asyncpg.
                try:
                    async with get_sessionmaker()() as session:
                        driver, _ = await open_device_driver(session, device)
                        try:
                            return device, await driver.get_neighbors()
                        finally:
                            await driver.close()
                except NetcomplyError:
                    graph.devices_failed += 1
                    return device, []

        results = await asyncio.gather(*(collect(d) for d in devices))

        nodes: dict[str, dict[str, Any]] = {}
        edges: dict[tuple[str, str], dict[str, Any]] = {}

        def node_id(hostname: str) -> str:
            # LLDP/CDP report FQDNs on some vendors and short names on others
            # (e.g. 'R4-Core-LAN-SW.snapp.net' vs 'R4-Core-LAN-SW' — same box,
            # two nodes). Normalize to the first DNS label, lowercased.
            return hostname.split(".")[0].lower()

        for device in devices:
            nid = node_id(device.hostname)
            nodes[nid] = {
                "id": nid,
                "hostname": device.hostname,
                "type": "device",
                "managed": True,
                "platform": device.platform,
                "role": device.role,
                # Site name for frontend grouping/legend (v0.10 sites are
                # objects; unmanaged peers have none).
                "site": device.site.name if device.site is not None else None,
                "device_id": str(device.id),
            }

        for device, neighbors in results:
            for neighbor in neighbors:
                peer_name = neighbor.neighbor_hostname
                if not peer_name:
                    continue
                pid = node_id(peer_name)
                if pid not in nodes:
                    managed = pid in managed_names
                    nodes[pid] = {
                        "id": pid,
                        # Short name for unmanaged peers; managed devices keep
                        # their canonical inventory hostname (set above).
                        "hostname": peer_name.split(".")[0],
                        "type": "device" if managed else "host",
                        "managed": managed,
                        "platform": neighbor.platform,
                        "role": None,
                        "device_id": str(managed_names[pid].id) if managed else None,
                    }
                # Merge both directions into one edge keyed by node pair.
                # Port labels come from whichever report has the node named
                # `a` as the reporter (ports are per-side).
                a, b = sorted([node_id(device.hostname), pid])
                reporter_is_a = node_id(device.hostname) == a
                source_port = (
                    neighbor.local_interface if reporter_is_a else neighbor.neighbor_interface
                )
                target_port = (
                    neighbor.neighbor_interface if reporter_is_a else neighbor.local_interface
                )
                edge_key = (a, b)
                existing = edges.get(edge_key)
                if existing is None or (not existing.get("source_port") and source_port):
                    edges[edge_key] = {
                        "source": a,
                        "target": b,
                        "source_port": source_port,
                        "target_port": target_port,
                        "protocol": neighbor.protocol,
                    }

        graph.nodes = sorted(nodes.values(), key=lambda n: (not n["managed"], n["hostname"]))
        graph.edges = sorted(edges.values(), key=lambda e: (e["source"], e["target"]))
        _cache["graph"] = graph
        log.info(
            "topology_built",
            devices=graph.devices_total,
            failed=graph.devices_failed,
            nodes=len(graph.nodes),
            edges=len(graph.edges),
        )
        return graph


_cache: dict[str, TopologyGraph] = {}


def clear_topology_cache() -> None:
    """Test hook: the cache is process-global; the client fixture resets it so
    one test's graph cannot leak into another's."""
    _cache.clear()
