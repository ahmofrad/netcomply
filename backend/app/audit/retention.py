"""Audit retention cleanup (Item 6).

Normal application flows only append audit rows. This job deletes rows older
than ``NETCOMPLY_AUDIT_RETENTION_DAYS`` (0 = keep forever) and logs how many
rows it removed.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.metrics import inc
from app.models.audit import AuditEvent

log = get_logger(__name__)


async def purge_expired_audit_events(session: AsyncSession) -> int:
    days = get_settings().audit_retention_days
    if days <= 0:
        return 0
    cutoff = datetime.now(UTC) - timedelta(days=days)
    result = await session.execute(
        delete(AuditEvent).where(AuditEvent.created_at < cutoff).returning(AuditEvent.id)
    )
    removed = len(result.scalars().all())
    await session.commit()
    if removed:
        inc("netcomply_audit_events_purged_total", removed)
        log.info("audit_retention_purged", removed=removed, retention_days=days)
    return removed
