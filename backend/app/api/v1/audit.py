"""Audit events API (API.md §16). Append-only history, filterable."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, require
from app.database.session import get_db
from app.models.audit import AuditEvent

router = APIRouter(prefix="/audit-events", tags=["audit"])


class AuditEventOut(BaseModel):
    id: str
    event_type: str
    actor_user_id: str | None
    task_id: str | None
    execution_id: str | None
    device_id: str | None
    metadata: dict
    created_at: str


@router.get("")
async def list_audit_events(
    event_type: str | None = None,
    task_id: str | None = None,
    device_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("audit.read")),
) -> dict:
    stmt = select(AuditEvent)
    count_stmt = select(func.count(AuditEvent.id))
    if event_type:
        stmt = stmt.where(AuditEvent.event_type == event_type)
        count_stmt = count_stmt.where(AuditEvent.event_type == event_type)
    if task_id:
        stmt = stmt.where(AuditEvent.task_id == task_id)
        count_stmt = count_stmt.where(AuditEvent.task_id == task_id)
    if device_id:
        stmt = stmt.where(AuditEvent.device_id == device_id)
        count_stmt = count_stmt.where(AuditEvent.device_id == device_id)

    total = (await session.execute(count_stmt)).scalar_one()
    result = await session.execute(
        stmt.order_by(AuditEvent.created_at.desc()).limit(limit).offset(offset)
    )
    return {
        "items": [
            AuditEventOut(
                id=str(e.id),
                event_type=e.event_type,
                actor_user_id=str(e.actor_user_id) if e.actor_user_id else None,
                task_id=str(e.task_id) if e.task_id else None,
                execution_id=str(e.execution_id) if e.execution_id else None,
                device_id=str(e.device_id) if e.device_id else None,
                metadata=e.metadata_json,
                created_at=e.created_at.isoformat(),
            ).model_dump()
            for e in result.scalars().all()
        ],
        "page": {"limit": limit, "offset": offset, "total": total},
    }


EXPORT_BATCH_SIZE = 1000


async def _event_batches(
    conditions: list, limit: int, batch_size: int = EXPORT_BATCH_SIZE
) -> AsyncIterator[list[AuditEvent]]:
    """Yield audit events newest first in batches, using keyset paging.

    Each batch uses its own short-lived session, so a large export does not
    keep one transaction open and does not load every row at once.
    """
    from app.database.session import get_sessionmaker

    cursor: tuple[datetime, object] | None = None
    remaining = limit
    while remaining > 0:
        size = min(batch_size, remaining)
        stmt = select(AuditEvent).where(*conditions)
        if cursor is not None:
            stmt = stmt.where(tuple_(AuditEvent.created_at, AuditEvent.id) < cursor)
        stmt = stmt.order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).limit(size)
        async with get_sessionmaker()() as session:
            rows = list((await session.execute(stmt)).scalars().all())
        if not rows:
            return
        yield rows
        last = rows[-1]
        cursor = (last.created_at, last.id)
        remaining -= len(rows)
        if len(rows) < size:
            return


@router.get("/export")
async def export_audit_events(
    format: str = Query(default="csv", pattern="^(csv|pdf)$"),
    event_type: str | None = None,
    task_id: str | None = None,
    device_id: str | None = None,
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    limit: int = Query(default=10000, ge=1, le=50000),
    current: CurrentUser = Depends(require("audit.read")),
) -> StreamingResponse:
    """Export filtered audit events as CSV or PDF (Item 6).

    Filters match the list endpoint plus an optional ``from``/``to`` range
    (ISO 8601). The newest events come first; ``limit`` caps the file size.
    The file is streamed in batches (follow-up 10), so memory stays small.
    """
    from app.audit.export import DEFAULT_TITLE, PdfStream, csv_header, csv_row, event_lines

    conditions = []
    if event_type:
        conditions.append(AuditEvent.event_type == event_type)
    if task_id:
        conditions.append(AuditEvent.task_id == task_id)
    if device_id:
        conditions.append(AuditEvent.device_id == device_id)
    try:
        if from_date:
            conditions.append(AuditEvent.created_at >= datetime.fromisoformat(from_date))
        if to_date:
            conditions.append(AuditEvent.created_at <= datetime.fromisoformat(to_date))
    except ValueError as exc:
        from app.core.errors import ValidationFailedError

        raise ValidationFailedError("Use ISO 8601 dates for from and to.") from exc

    async def body_stream() -> AsyncIterator[bytes]:
        if format == "pdf":
            pdf = PdfStream()
            yield pdf.start()
            yield pdf.add_lines([DEFAULT_TITLE, ""])
            async for batch in _event_batches(conditions, limit):
                for event in batch:
                    chunk = pdf.add_lines(event_lines(event))
                    if chunk:
                        yield chunk
            yield pdf.finish()
        else:
            yield csv_header()
            async for batch in _event_batches(conditions, limit):
                for event in batch:
                    yield csv_row(event)

    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    if format == "pdf":
        media_type = "application/pdf"
        filename = f"audit-events-{stamp}.pdf"
    else:
        media_type = "text/csv; charset=utf-8"
        filename = f"audit-events-{stamp}.csv"
    return StreamingResponse(
        body_stream(),
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
