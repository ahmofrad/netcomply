"""Queries for camera observations, fleet health, links, history, and impact."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.cameras import CameraLink, CameraObservation
from app.models.history import InterfaceStateCurrent
from app.models.inventory import Device, Site
from app.models.topology import TopologySnapshot

_STATUS_RANK = {"ok": 0, "unknown": 1, "warning": 2, "critical": 3}
CAMERA_READ_CAPABILITIES = {
    "camera.get_health",
    "camera.list_streams",
    "camera.list_storage",
}
PLATFORM_CAPABILITIES: dict[str, set[str]] = {
    "isapi": CAMERA_READ_CAPABILITIES | {"camera.get_recording"},
    "dahua": CAMERA_READ_CAPABILITIES | {"camera.get_recording"},
    "onvif": set(CAMERA_READ_CAPABILITIES),
    "nvr": CAMERA_READ_CAPABILITIES
    | {"camera.get_recording", "camera.list_channels"},
}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


async def latest_camera_observation(
    session: AsyncSession, device_id: uuid.UUID
) -> CameraObservation | None:
    return (
        await session.execute(
            select(CameraObservation)
            .where(CameraObservation.device_id == device_id)
            .order_by(CameraObservation.observed_at.desc(), CameraObservation.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def camera_observation_history(
    session: AsyncSession, device_id: uuid.UUID, *, limit: int = 20
) -> list[CameraObservation]:
    return list(
        (
            await session.execute(
                select(CameraObservation)
                .where(CameraObservation.device_id == device_id)
                .order_by(CameraObservation.observed_at.desc(), CameraObservation.id.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )


def _device_brief(device: Device, *, site_name: str | None = None) -> dict[str, Any]:
    payload = {
        "id": str(device.id),
        "hostname": device.hostname,
        "management_ip": str(device.management_ip),
        "device_type": device.device_type,
        "role": device.role,
        "vendor": device.vendor,
        "platform": device.platform,
        "model": device.model,
        "site": site_name,
        "connectivity_status": device.connectivity_status,
        "enabled": device.enabled,
    }
    return payload


def _worst_check_status(checks: list[dict] | None) -> str:
    checks = checks or []
    if not checks:
        return "unknown"
    rank = -1
    status = "unknown"
    has_unknown = False
    for check in checks:
        value = str(check.get("status") or "unknown")
        if value == "unknown":
            has_unknown = True
        if _STATUS_RANK.get(value, 0) > rank:
            rank = _STATUS_RANK.get(value, 0)
            status = value
    if status == "ok" and has_unknown:
        return "unknown"
    return status


def _storage_summary(rows: list[dict] | None) -> tuple[int | None, int | None]:
    rows = rows or []
    known = [r for r in rows if r.get("total_bytes") is not None]
    if not known:
        return None, None
    total = sum(int(r.get("total_bytes") or 0) for r in known)
    free_rows = [r for r in known if r.get("free_bytes") is not None]
    free = sum(int(r.get("free_bytes") or 0) for r in free_rows) if free_rows else None
    return total, free


def serialize_camera_observation(
    observation: CameraObservation | None, *, include_details: bool = False
) -> dict[str, Any]:
    if observation is None:
        return {
            "available": False,
            "observed_at": None,
            "status": "unknown",
            "checks": [],
            "unread": [],
            "changes": [],
            "recording": None,
            "channels": [],
            "retention": None,
            "health": {},
        }
    health = observation.health_json or {}
    checks = observation.checks_json or []
    payload: dict[str, Any] = {
        "available": True,
        "id": str(observation.id),
        "observed_at": _iso(observation.observed_at),
        "status": _worst_check_status(checks),
        "health_status": observation.health,
        "uptime_seconds": observation.uptime_seconds,
        "current_time": observation.current_time,
        "cpu_usage_percent": observation.cpu_usage_percent,
        "memory_usage_percent": observation.memory_usage_percent,
        "storage_total": observation.storage_total,
        "storage_problems": observation.storage_problems,
        "stream_count": observation.stream_count,
        "enabled_stream_count": observation.enabled_stream_count,
        "cert_not_after": _iso(observation.cert_not_after),
        "health": health,
        "checks": checks,
        "unread": observation.unread_json or [],
        "recording": observation.recording_json,
        "channels": observation.channels_json or [],
        "retention": observation.retention_json,
        "changes": observation.changes_json or [],
    }
    if include_details:
        payload["streams"] = observation.streams_json or []
        payload["storage"] = observation.storage_json or []
        payload["collection_run_id"] = (
            str(observation.collection_run_id) if observation.collection_run_id else None
        )
    return payload


def forecast_storage_retention(
    previous: CameraObservation | None,
    storage_rows: list[dict] | None,
    observed_at: datetime,
) -> dict[str, Any] | None:
    """Forecast days to storage exhaustion from the last two observations."""
    if previous is None:
        return {
            "available": False,
            "supported": True,
            "message": "At least two observations are needed for a retention forecast.",
        }
    prev_total, prev_free = _storage_summary(previous.storage_json)
    cur_total, cur_free = _storage_summary(storage_rows)
    if cur_free is None or prev_free is None or cur_total is None or prev_total is None:
        return {
            "available": False,
            "supported": True,
            "message": "Storage capacity was not reported in both observations.",
        }
    elapsed_days = (observed_at - previous.observed_at).total_seconds() / 86400.0
    if elapsed_days <= 0:
        return {
            "available": False,
            "supported": True,
            "message": "Observation timestamps do not show elapsed time.",
        }
    growth = prev_free - cur_free
    base = {
        "previous_observed_at": _iso(previous.observed_at),
        "current_free_bytes": cur_free,
        "current_total_bytes": cur_total,
        "free_percent": round((cur_free / cur_total) * 100.0, 2) if cur_total else None,
        "elapsed_days": round(elapsed_days, 3),
    }
    if growth <= 0:
        return {
            **base,
            "available": False,
            "supported": True,
            "daily_growth_bytes": 0,
            "estimated_days_left": None,
            "message": "Free storage did not decrease between the last two observations.",
        }
    daily = growth / elapsed_days
    days_left = cur_free / daily if daily > 0 else None
    return {
        **base,
        "available": True,
        "supported": True,
        "daily_growth_bytes": round(daily, 2),
        "estimated_days_left": round(days_left, 2) if days_left is not None else None,
        "message": (
            f"Estimated storage exhaustion in {days_left:.1f} day(s)."
            if days_left is not None
            else "Storage retention could not be estimated."
        ),
    }


def _channel_signature(rows: list[dict] | None) -> list[list[Any]]:
    return sorted(
        [
            [
                str(row.get("channel_id") or ""),
                row.get("name"),
                row.get("source_ip"),
                row.get("enabled"),
            ]
            for row in (rows or [])
        ],
        key=lambda item: str(item[0]),
    )


def _stream_signature(rows: list[dict] | None) -> list[list[Any]]:
    return sorted(
        [
            [
                str(row.get("channel_id") or ""),
                row.get("stream_type"),
                row.get("enabled"),
                row.get("resolution"),
                row.get("codec"),
            ]
            for row in (rows or [])
        ],
        key=lambda item: str(item[0]),
    )


def _storage_signature(rows: list[dict] | None) -> list[list[Any]]:
    return sorted(
        [
            [
                str(row.get("name") or ""),
                row.get("status"),
                row.get("total_bytes"),
                row.get("free_bytes"),
            ]
            for row in (rows or [])
        ],
        key=lambda item: str(item[0]),
    )


def detect_camera_changes(
    previous: CameraObservation | None,
    *,
    health: str | None,
    stream_count: int,
    enabled_stream_count: int,
    storage_rows: list[dict] | None,
    cert_not_after: datetime | None,
    recording: dict[str, Any] | None,
    channels: list[dict] | None,
    streams: list[dict] | None,
) -> list[dict[str, Any]]:
    if previous is None:
        return []
    prev_total, prev_free = _storage_summary(previous.storage_json)
    cur_total, cur_free = _storage_summary(storage_rows)
    prev_recording = (previous.recording_json or {}).get("recording")
    cur_recording = (recording or {}).get("recording")
    current = {
        "health": health,
        "stream_count": stream_count,
        "enabled_stream_count": enabled_stream_count,
        "storage_total_bytes": cur_total,
        "storage_free_bytes": cur_free,
        "cert_not_after": _iso(cert_not_after),
        "recording": cur_recording,
        "channel_count": len(channels or []),
    }
    before = {
        "health": previous.health,
        "stream_count": previous.stream_count,
        "enabled_stream_count": previous.enabled_stream_count,
        "storage_total_bytes": prev_total,
        "storage_free_bytes": prev_free,
        "cert_not_after": _iso(previous.cert_not_after),
        "recording": prev_recording,
        "channel_count": len(previous.channels_json or []),
    }
    changes: list[dict[str, Any]] = []
    for field, old in before.items():
        new = current.get(field)
        if old != new:
            changes.append({"field": field, "from": old, "to": new})
    if _stream_signature(previous.streams_json) != _stream_signature(streams):
        changes.append(
            {
                "field": "stream_configuration",
                "from": len(previous.streams_json or []),
                "to": len(streams or []),
            }
        )
    if _storage_signature(previous.storage_json) != _storage_signature(storage_rows):
        if not any(c["field"].startswith("storage_") for c in changes):
            changes.append(
                {
                    "field": "storage_configuration",
                    "from": len(previous.storage_json or []),
                    "to": len(storage_rows or []),
                }
            )
    if _channel_signature(previous.channels_json) != _channel_signature(channels):
        if not any(c["field"] == "channel_count" for c in changes):
            changes.append(
                {
                    "field": "channel_configuration",
                    "from": len(previous.channels_json or []),
                    "to": len(channels or []),
                }
            )
    return changes


async def validate_camera_links(
    session: AsyncSession, nvr: Device, channels: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Match NVR channels to camera devices and propose links for review."""
    if not channels:
        return []
    cameras = list(
        (
            await session.execute(
                select(Device).where(
                    or_(Device.device_type == "camera", Device.role == "camera")
                )
            )
        )
        .scalars()
        .all()
    )
    by_ip = {str(camera.management_ip).lower(): camera for camera in cameras}
    by_name: dict[str, Device] = {}
    for camera in cameras:
        host = camera.hostname.lower()
        by_name[host] = camera
        by_name[host.split(".")[0]] = camera
    existing = {
        link.camera_id: link
        for link in (
            await session.execute(
                select(CameraLink).where(CameraLink.nvr_id == nvr.id)
            )
        )
        .scalars()
        .all()
    }
    enriched: list[dict[str, Any]] = []
    for raw in channels:
        channel = dict(raw)
        matched: Device | None = None
        reason: str | None = None
        ip = str(channel.get("source_ip") or "").strip().lower()
        if ip and ip in by_ip:
            matched = by_ip[ip]
            reason = "source_ip"
        if matched is None:
            name = str(channel.get("name") or "").strip().lower()
            if name and name in by_name:
                matched = by_name[name]
                reason = "channel_name"
            elif name and name.split()[0] in by_name:
                matched = by_name[name.split()[0]]
                reason = "channel_name"
        channel["matched_camera_id"] = str(matched.id) if matched else None
        channel["match_reason"] = reason
        channel["orphan"] = matched is None
        if matched is not None:
            link = existing.get(matched.id)
            if link is None:
                link = CameraLink(
                    camera_id=matched.id,
                    nvr_id=nvr.id,
                    source="nvr_discovery",
                    status="proposed",
                    channel_id=str(channel.get("channel_id") or "") or None,
                    evidence_json={
                        "channel_id": channel.get("channel_id"),
                        "channel_name": channel.get("name"),
                        "source_ip": channel.get("source_ip"),
                        "source_mac": channel.get("source_mac"),
                        "matched_by": reason,
                    },
                )
                session.add(link)
                existing[matched.id] = link
                channel["proposed_link_id"] = str(link.id)
            else:
                channel["link_id"] = str(link.id)
                channel["link_status"] = link.status
                if (
                    link.status == "confirmed"
                    and link.channel_id
                    and str(link.channel_id) != str(channel.get("channel_id") or "")
                ):
                    channel["link_drift"] = True
                    channel["expected_channel_id"] = link.channel_id
                if link.status == "proposed":
                    link.channel_id = str(channel.get("channel_id") or "") or link.channel_id
                    link.evidence_json = {
                        "channel_id": channel.get("channel_id"),
                        "channel_name": channel.get("name"),
                        "source_ip": channel.get("source_ip"),
                        "source_mac": channel.get("source_mac"),
                        "matched_by": reason,
                    }
        enriched.append(channel)
    return enriched


async def camera_network_context(session: AsyncSession, device: Device) -> dict[str, Any]:
    """Find the upstream switch port for a camera from the latest topology."""
    if not hasattr(session, "execute"):
        return {"available": False, "message": "Topology context is unavailable."}
    snapshot = (
        await session.execute(
            select(TopologySnapshot).order_by(TopologySnapshot.built_at.desc()).limit(1)
        )
    ).scalar_one_or_none()
    if snapshot is None:
        return {
            "available": False,
            "message": (
                "No topology snapshot is stored. Refresh topology to correlate "
                "upstream links."
            ),
        }
    nodes = snapshot.nodes_json or []
    edges = snapshot.edges_json or []
    device_id = str(device.id)
    host_key = device.hostname.lower().split(".")[0]
    node = next(
        (
            n
            for n in nodes
            if str(n.get("device_id") or "") == device_id
            or str(n.get("hostname") or "").lower().split(".")[0] == host_key
        ),
        None,
    )
    if node is None:
        return {
            "available": False,
            "message": (
                "The camera is not present in the topology graph. "
                "Enable LLDP/CDP on its switch port."
            ),
        }
    node_id = str(node.get("id") or "")
    for edge in edges:
        if edge.get("source") == node_id:
            peer_id = edge.get("target")
            port = edge.get("target_port")
        elif edge.get("target") == node_id:
            peer_id = edge.get("source")
            port = edge.get("source_port")
        else:
            continue
        peer = next((n for n in nodes if n.get("id") == peer_id), None)
        if peer is None or not peer.get("managed"):
            continue
        peer_device_id = peer.get("device_id")
        if not peer_device_id:
            continue
        switch = await session.get(Device, uuid.UUID(str(peer_device_id)))
        if switch is None:
            continue
        state = None
        if port:
            state = (
                await session.execute(
                    select(InterfaceStateCurrent).where(
                        InterfaceStateCurrent.device_id == switch.id,
                        or_(
                            InterfaceStateCurrent.interface_name == str(port),
                            InterfaceStateCurrent.short_name == str(port),
                        ),
                    )
                )
            ).scalar_one_or_none()
        port_down = state is not None and (
            state.oper_status == "down" or state.admin_status == "down"
        )
        message = (
            "No interface state is stored for the upstream port; check the switch port."
        )
        if state is not None:
            if port_down:
                message = (
                    f"Upstream switch port {port} on {switch.hostname} is down. "
                    "Check the upstream network path and switch port power."
                )
            else:
                message = (
                    f"Upstream switch port {port} on {switch.hostname} is up. "
                    "Check camera power, cable, or camera service."
                )
        return {
            "available": True,
            "likely_root_cause": "upstream_network" if port_down else "camera_or_local",
            "upstream_device": {
                "id": str(switch.id),
                "hostname": switch.hostname,
                "management_ip": str(switch.management_ip),
            },
            "interface": port,
            "interface_state": (
                {
                    "admin_status": state.admin_status,
                    "oper_status": state.oper_status,
                    "state_since": _iso(state.state_since),
                    "description": state.description,
                }
                if state is not None
                else None
            ),
            "message": message,
        }
    return {
        "available": False,
        "message": "No managed upstream switch edge was found for this camera.",
    }


async def camera_impact(session: AsyncSession, device: Device) -> dict[str, Any]:
    """Return linked cameras for an NVR, or linked NVRs for a camera."""
    camera_rows = list(
        (
            await session.execute(
                select(CameraLink, Device)
                .join(Device, Device.id == CameraLink.camera_id)
                .where(CameraLink.nvr_id == device.id, CameraLink.status == "confirmed")
                .order_by(Device.hostname)
            )
        ).all()
    )
    nvr_rows = list(
        (
            await session.execute(
                select(CameraLink, Device)
                .join(Device, Device.id == CameraLink.nvr_id)
                .where(CameraLink.camera_id == device.id, CameraLink.status == "confirmed")
                .order_by(Device.hostname)
            )
        ).all()
    )
    cameras = [_device_brief(link_device) for _, link_device in camera_rows]
    nvrs = [_device_brief(link_device) for _, link_device in nvr_rows]
    context = await camera_network_context(session, device)
    return {
        "device_id": str(device.id),
        "hostname": device.hostname,
        "device_type": device.device_type,
        "affected_cameras": len(cameras),
        "affected_nvrs": len(nvrs),
        "cameras": cameras,
        "nvrs": nvrs,
        "network_context": context,
        "message": (
            f"{len(cameras)} camera(s) depend on this NVR."
            if cameras
            else f"{len(nvrs)} NVR(s) record this camera."
            if nvrs
            else "No NVR camera links are recorded for this device."
        ),
    }


async def camera_history(
    session: AsyncSession, device_id: uuid.UUID, *, limit: int = 20
) -> list[dict[str, Any]]:
    rows = await camera_observation_history(session, device_id, limit=limit)
    return [serialize_camera_observation(row, include_details=True) for row in rows]


async def _device_latest_observations(
    session: AsyncSession, device_ids: list[uuid.UUID]
) -> dict[uuid.UUID, CameraObservation]:
    if not device_ids:
        return {}
    # One index-backed lookup per device, so history size does not load into memory.
    latest = (
        select(CameraObservation)
        .where(CameraObservation.device_id == Device.id)
        .order_by(CameraObservation.observed_at.desc(), CameraObservation.id.desc())
        .limit(1)
        .lateral()
    )
    latest_obs = aliased(CameraObservation, latest)
    rows = list(
        (
            await session.execute(
                select(latest_obs)
                .select_from(Device)
                .join(latest, literal(True))
                .where(Device.id.in_(device_ids))
            )
        )
        .scalars()
        .all()
    )
    return {row.device_id: row for row in rows}


async def camera_fleet_health(
    session: AsyncSession,
    *,
    status: str | None = None,
    site: str | None = None,
    role: str | None = None,
    unread_only: bool = False,
    search: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    stmt = (
        select(Device, Site.name)
        .outerjoin(Site, Site.id == Device.site_id)
        .where(
            or_(
                Device.device_type.in_(["camera", "nvr"]),
                Device.role.in_(["camera", "nvr"]),
                func.lower(Device.platform).in_(["isapi", "dahua", "nvr", "onvif"]),
            )
        )
        .order_by(Device.hostname)
    )
    if site:
        stmt = stmt.where(func.lower(Site.name) == site.strip().lower())
    if role:
        stmt = stmt.where(func.lower(Device.role) == role.strip().lower())
    if search:
        needle = f"%{search.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(Device.hostname).like(needle),
                func.lower(Device.vendor).like(needle),
                func.lower(Device.model).like(needle),
            )
        )
    rows = list((await session.execute(stmt)).all())
    devices = [row[0] for row in rows]
    latest = await _device_latest_observations(session, [d.id for d in devices])
    items: list[dict[str, Any]] = []
    for device, site_name in rows:
        obs = latest.get(device.id)
        serialized = serialize_camera_observation(obs)
        if unread_only and not serialized.get("unread"):
            continue
        if status and serialized["status"] != status:
            continue
        context = await camera_network_context(session, device)
        item = {
            "device": _device_brief(device, site_name=site_name),
            **serialized,
            "network_context": context,
        }
        items.append(item)
    summary = {
        "total": len(items),
        "ok": sum(1 for i in items if i["status"] == "ok"),
        "warning": sum(1 for i in items if i["status"] == "warning"),
        "critical": sum(1 for i in items if i["status"] == "critical"),
        "unknown": sum(1 for i in items if i["status"] == "unknown"),
        "with_unread": sum(1 for i in items if i.get("unread")),
        "never_observed": sum(1 for i in items if not i.get("available")),
    }
    proposal_count = None
    if hasattr(session, "execute"):
        proposal_count = (
            await session.execute(
                select(func.count(CameraLink.id)).where(CameraLink.status == "proposed")
            )
        ).scalar_one()
    return {
        "items": items[offset : offset + limit],
        "total": len(items),
        "limit": limit,
        "offset": offset,
        "summary": summary,
        "proposed_links": int(proposal_count or 0),
    }


async def camera_unread_report(session: AsyncSession) -> dict[str, Any]:
    fleet = await camera_fleet_health(session, limit=10000, offset=0)
    fields: dict[str, dict[str, Any]] = {}
    unsupported: list[dict[str, Any]] = []
    for item in fleet["items"]:
        device = item["device"]
        for field in item.get("unread") or []:
            key = str(field)
            entry = fields.setdefault(key, {"field": key, "device_count": 0, "devices": []})
            if device["hostname"] not in entry["devices"]:
                entry["devices"].append(device["hostname"])
                entry["device_count"] += 1
        platform = str(device.get("platform") or "").lower()
        role = str(device.get("role") or "").lower()
        expected = set(CAMERA_READ_CAPABILITIES)
        if role == "nvr" or device.get("device_type") == "nvr" or platform == "nvr":
            expected |= {"camera.get_recording", "camera.list_channels"}
        else:
            expected.add("camera.get_recording")
        supported = PLATFORM_CAPABILITIES.get(platform, set())
        missing = sorted(expected - supported)
        if missing:
            unsupported.append(
                {
                    "device": device,
                    "missing_capabilities": missing,
                    "reason": "The driver does not support these expected read capabilities.",
                }
            )
    return {
        "summary": {
            "devices_covered": fleet["total"],
            "devices_with_unread": fleet["summary"]["with_unread"],
            "unread_field_count": len(fields),
            "unsupported_device_count": len(unsupported),
        },
        "unread_fields": sorted(fields.values(), key=lambda x: (-x["device_count"], x["field"])),
        "unsupported_devices": unsupported,
    }


async def camera_links_overview(session: AsyncSession) -> dict[str, Any]:
    camera = aliased(Device)
    nvr = aliased(Device)
    rows = list(
        (
            await session.execute(
                select(CameraLink, camera, nvr)
                .join(camera, camera.id == CameraLink.camera_id)
                .join(nvr, nvr.id == CameraLink.nvr_id)
                .order_by(CameraLink.created_at.desc())
            )
        ).all()
    )
    confirmed: list[dict[str, Any]] = []
    proposed: list[dict[str, Any]] = []
    for link, camera_device, nvr_device in rows:
        payload = {
            "id": str(link.id),
            "status": link.status,
            "source": link.source,
            "channel_id": link.channel_id,
            "evidence": link.evidence_json or {},
            "created_at": _iso(link.created_at),
            "camera": _device_brief(camera_device),
            "nvr": _device_brief(nvr_device),
        }
        (proposed if link.status == "proposed" else confirmed).append(payload)
    nvr_devices = list(
        (
            await session.execute(
                select(Device).where(
                    or_(Device.device_type == "nvr", Device.role == "nvr")
                )
            )
        )
        .scalars()
        .all()
    )
    observations = await _device_latest_observations(
        session, [device.id for device in nvr_devices]
    )
    orphans: list[dict[str, Any]] = []
    drift: list[dict[str, Any]] = []
    for device in nvr_devices:
        obs = observations.get(device.id)
        if obs is None:
            continue
        for channel in obs.channels_json or []:
            if channel.get("orphan"):
                orphans.append(
                    {
                        "nvr": _device_brief(device),
                        "channel": channel,
                        "observed_at": _iso(obs.observed_at),
                    }
                )
            if channel.get("link_drift"):
                drift.append(
                    {
                        "nvr": _device_brief(device),
                        "channel": channel,
                        "observed_at": _iso(obs.observed_at),
                    }
                )
    return {
        "confirmed": confirmed,
        "proposed": proposed,
        "orphan_channels": orphans,
        "drift_channels": drift,
    }


async def confirm_camera_link(
    session: AsyncSession, link_id: uuid.UUID
) -> CameraLink:
    link = await session.get(CameraLink, link_id)
    if link is None:
        raise ValueError("Camera link not found.")
    link.status = "confirmed"
    await session.flush()
    return link


async def dismiss_camera_link(session: AsyncSession, link_id: uuid.UUID) -> None:
    link = await session.get(CameraLink, link_id)
    if link is None:
        raise ValueError("Camera link not found.")
    if link.status == "confirmed":
        raise ValueError("A confirmed link cannot be dismissed by this endpoint.")
    await session.delete(link)
    await session.flush()

