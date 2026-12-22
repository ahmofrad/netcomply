"""Camera thresholds and the database-shared host cooldown guard."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.enums import AuditEventType
from app.models.cameras import CameraHostCooldown, CameraThreshold
from app.models.inventory import Device

DEFAULT_THRESHOLDS: dict[str, float] = {
    "cert_warning_days": 30.0,
    "storage_min_free_percent": 10.0,
    "clock_drift_seconds": 300.0,
    "cpu_warn_percent": 90.0,
    "memory_warn_percent": 90.0,
    "retention_warn_days": 7.0,
}
CAMERA_PLATFORMS = {"isapi", "dahua", "nvr", "onvif"}


def _valid_thresholds(values: dict[str, Any] | None) -> dict[str, float]:
    out: dict[str, float] = {}
    for key, raw in (values or {}).items():
        if key not in DEFAULT_THRESHOLDS or raw is None:
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if value < 0:
            continue
        out[key] = value
    return out


def merged_thresholds(*layers: dict[str, Any] | None) -> dict[str, float]:
    merged = dict(DEFAULT_THRESHOLDS)
    for layer in layers:
        merged.update(_valid_thresholds(layer))
    return merged


async def get_camera_thresholds(session: AsyncSession, device: Device) -> dict[str, float]:
    """Resolve global -> site -> device threshold overrides."""
    if not hasattr(session, "execute"):
        return dict(DEFAULT_THRESHOLDS)
    keys = ["global"]
    site_id = getattr(device, "site_id", None)
    if site_id is not None:
        keys.append(f"site:{site_id}")
    keys.append(f"device:{device.id}")
    rows = list(
        (
            await session.execute(
                select(CameraThreshold).where(CameraThreshold.scope_key.in_(keys))
            )
        )
        .scalars()
        .all()
    )
    by_key = {row.scope_key: row.thresholds_json for row in rows}
    return merged_thresholds(*(by_key.get(key) for key in keys))


async def camera_threshold_response(
    session: AsyncSession, *, device_id: uuid.UUID | None, site_id: uuid.UUID | None
) -> dict[str, Any]:
    if device_id is not None and site_id is not None:
        raise ValueError("Use either device_id or site_id, not both.")
    scope_key = "global"
    if device_id is not None:
        scope_key = f"device:{device_id}"
    elif site_id is not None:
        scope_key = f"site:{site_id}"
    rows: list[CameraThreshold] = []
    if scope_key == "global":
        if hasattr(session, "execute"):
            rows = list(
                (
                    await session.execute(
                        select(CameraThreshold).where(
                            CameraThreshold.scope_key.in_(["global"])
                        )
                    )
                )
                .scalars()
                .all()
            )
        layers: list[dict[str, Any] | None] = [rows[0].thresholds_json if rows else None]
    elif hasattr(session, "execute"):
        keys = ["global", scope_key]
        if device_id is not None:
            device = await session.get(Device, device_id)
            if device is not None and device.site_id is not None:
                keys.insert(1, f"site:{device.site_id}")
        rows = list(
            (
                await session.execute(
                    select(CameraThreshold).where(CameraThreshold.scope_key.in_(keys))
                )
            )
            .scalars()
            .all()
        )
        by_key = {row.scope_key: row.thresholds_json for row in rows}
        layers = [by_key.get(key) for key in keys]
    else:
        layers = []
    stored = next((row for row in rows if row.scope_key == scope_key), None)
    return {
        "scope": "global" if scope_key == "global" else scope_key.split(":", 1)[0],
        "scope_key": scope_key,
        "device_id": str(device_id) if device_id else None,
        "site_id": str(site_id) if site_id else None,
        "overrides": stored.thresholds_json if stored else {},
        "thresholds": merged_thresholds(*layers),
        "defaults": dict(DEFAULT_THRESHOLDS),
    }


async def set_camera_thresholds(
    session: AsyncSession,
    *,
    device_id: uuid.UUID | None,
    site_id: uuid.UUID | None,
    values: dict[str, Any],
) -> dict[str, Any]:
    if device_id is not None and site_id is not None:
        raise ValueError("Use either device_id or site_id, not both.")
    scope_key = "global"
    if device_id is not None:
        scope_key = f"device:{device_id}"
    elif site_id is not None:
        scope_key = f"site:{site_id}"
    cleaned = _valid_thresholds(values)
    row = (
        await session.execute(
            select(CameraThreshold).where(CameraThreshold.scope_key == scope_key)
        )
    ).scalar_one_or_none()
    if row is None:
        row = CameraThreshold(
            scope_key=scope_key,
            site_id=site_id,
            device_id=device_id,
            thresholds_json=cleaned,
        )
        session.add(row)
    else:
        row.thresholds_json = cleaned
        row.updated_at = datetime.now(UTC)
    await session.flush()
    return await camera_threshold_response(session, device_id=device_id, site_id=site_id)


def camera_platform(device: Device) -> bool:
    return (
        str(getattr(device, "device_type", "") or "").lower() in {"camera", "nvr"}
        or str(getattr(device, "platform", "") or "").lower() in CAMERA_PLATFORMS
    )


async def active_camera_cooldown(session: AsyncSession, host: str) -> dict[str, Any] | None:
    if not hasattr(session, "get"):
        return None
    row = await session.get(CameraHostCooldown, host.lower().strip())
    if row is None or row.blocked_until <= datetime.now(UTC):
        return None
    return {
        "host": row.host,
        "blocked_until": row.blocked_until.isoformat(),
        "remaining_seconds": int((row.blocked_until - datetime.now(UTC)).total_seconds()) + 1,
        "failure_count": row.failure_count,
    }


async def persist_camera_auth_failure(
    host: str, *, device_id: uuid.UUID | None = None
) -> None:
    """Persist a shared cooldown and an audit event in an isolated session."""
    key = host.lower().strip()
    if not key:
        return
    from app.audit.service import AuditService
    from app.database.session import get_sessionmaker

    settings = get_settings()
    now = datetime.now(UTC)
    blocked = now + timedelta(seconds=max(0, int(settings.camera_auth_failure_cooldown_seconds)))
    async with get_sessionmaker()() as session:
        row = await session.get(CameraHostCooldown, key)
        if row is None:
            row = CameraHostCooldown(
                host=key,
                blocked_until=blocked,
                failure_count=1,
                last_failure_at=now,
                last_device_id=device_id,
            )
            session.add(row)
        else:
            row.blocked_until = blocked
            row.failure_count = row.failure_count + 1
            row.last_failure_at = now
            row.last_device_id = device_id or row.last_device_id
        await AuditService(session).record(
            AuditEventType.CAMERA_AUTH_COOLDOWN,
            device_id=device_id,
            metadata={
                "host": key,
                "cooldown_seconds": int(settings.camera_auth_failure_cooldown_seconds),
                "failure_count": row.failure_count,
            },
        )
        try:
            from app.notifications.service import notify_alert

            await notify_alert(
                session,
                kind="camera_auth_cooldown",
                title=f"Camera login cooldown: {key}",
                body=(
                    f"Authentication failed {row.failure_count} time(s). "
                    f"Further camera calls to {key} wait "
                    f"{int(settings.camera_auth_failure_cooldown_seconds)} seconds."
                ),
            )
        except Exception as exc:
            from app.core.logging import get_logger

            get_logger(__name__).warning(
                "camera_cooldown_alert_failed", error=str(exc)[:200]
            )
        await session.commit()


async def list_camera_cooldowns(session: AsyncSession) -> list[dict[str, Any]]:
    rows = list(
        (
            await session.execute(
                select(CameraHostCooldown).order_by(CameraHostCooldown.blocked_until.desc())
            )
        )
        .scalars()
        .all()
    )
    now = datetime.now(UTC)
    return [
        {
            "host": row.host,
            "blocked_until": row.blocked_until.isoformat(),
            "active": row.blocked_until > now,
            "remaining_seconds": max(
                0, int((row.blocked_until - now).total_seconds()) + 1
            ),
            "failure_count": row.failure_count,
            "last_failure_at": row.last_failure_at.isoformat(),
            "last_device_id": str(row.last_device_id) if row.last_device_id else None,
        }
        for row in rows
    ]
