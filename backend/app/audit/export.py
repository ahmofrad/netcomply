"""Audit event export: CSV and a small dependency-free PDF writer (Item 6).

Both formats support streaming (follow-up 10): the API fetches events in
batches and yields file bytes as they are built, so memory stays small for
large archives. ``export_csv`` and ``export_pdf`` remain for small in-memory
use and tests.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterable, Iterator
from typing import Any

from app.core.security import redact_deep

CSV_COLUMNS = [
    "id",
    "created_at",
    "event_type",
    "actor_user_id",
    "task_id",
    "execution_id",
    "device_id",
    "request_id",
    "source_ip",
    "metadata",
]

PER_PAGE_LINES = 70
DEFAULT_TITLE = "Netcomply audit events"


def _row(event: Any) -> dict[str, str]:
    metadata = redact_deep(event.metadata_json or {})
    return {
        "id": str(event.id),
        "created_at": event.created_at.isoformat() if event.created_at else "",
        "event_type": event.event_type,
        "actor_user_id": str(event.actor_user_id) if event.actor_user_id else "",
        "task_id": str(event.task_id) if event.task_id else "",
        "execution_id": str(event.execution_id) if event.execution_id else "",
        "device_id": str(event.device_id) if event.device_id else "",
        "request_id": event.request_id or "",
        "source_ip": event.source_ip or "",
        "metadata": _compact(metadata),
    }


def _compact(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def csv_header() -> bytes:
    """CSV header row bytes with a trailing newline."""
    buffer = io.StringIO()
    csv.DictWriter(buffer, fieldnames=CSV_COLUMNS).writeheader()
    return buffer.getvalue().encode("utf-8")


def csv_row(event: Any) -> bytes:
    """One CSV data row as UTF-8 bytes."""
    buffer = io.StringIO()
    csv.DictWriter(buffer, fieldnames=CSV_COLUMNS).writerow(_row(event))
    return buffer.getvalue().encode("utf-8")


def export_csv(events: list[Any]) -> bytes:
    """Render audit events as UTF-8 CSV with a header row."""
    return b"".join([csv_header(), *(csv_row(event) for event in events)])


def _escape_pdf_text(text: str) -> str:
    safe = text.encode("latin-1", errors="replace").decode("latin-1")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def event_lines(event: Any) -> list[str]:
    """Plain text lines for one audit event in the PDF layout."""
    row = _row(event)
    lines = [
        f"{row['created_at'][:19]}  {row['event_type']:<28}  "
        f"task={row['task_id'][:8] or '-'}  actor={row['actor_user_id'][:8] or '-'}  "
        f"id={row['id']}"
    ]
    if row["metadata"] and row["metadata"] != "{}":
        lines.append(f"    metadata: {row['metadata'][:120]}")
    return lines


class PdfStream:
    """Incremental PDF 1.4 writer: one Helvetica font, A4 pages.

    Object ids: 1 font, 2 pages, 3 catalog, then page/content pairs starting
    at 4. Pages are emitted as soon as they fill 70 lines. The pages object
    and catalog come last, followed by the xref table. Each call returns only
    the new bytes, so the caller never holds the whole file in memory.
    """

    def __init__(self, *, title: str = DEFAULT_TITLE) -> None:
        self._title = title
        self._offset = 0
        self._offsets: dict[int, int] = {}
        self._page_ids: list[int] = []
        self._buffer: list[str] = []
        self._started = False

    def _obj(self, number: int, body: bytes) -> bytes:
        chunk = f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
        self._offsets[number] = self._offset
        self._offset += len(chunk)
        return chunk

    def start(self) -> bytes:
        if self._started:
            return b""
        self._started = True
        out = b"%PDF-1.4\n"
        self._offset = len(out)
        out += self._obj(1, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
        return out

    def _emit_page(self, page_lines: list[str]) -> bytes:
        page_id = 4 + 2 * len(self._page_ids)
        content_id = page_id + 1
        self._page_ids.append(page_id)
        parts = ["BT", "/F1 8 Tf", "40 802 Td", "10 TL"]
        for index, line in enumerate(page_lines):
            if index == 0:
                parts.append(f"({_escape_pdf_text(line[:110])}) Tj")
            else:
                parts.append("T*")
                parts.append(f"({_escape_pdf_text(line[:110])}) Tj")
        parts.append("ET")
        content = "\n".join(parts).encode("latin-1", errors="replace")
        page = (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            "/Resources << /Font << /F1 1 0 R >> >> /Contents "
            f"{content_id} 0 R >>"
        ).encode("ascii")
        stream = (
            b"<< /Length "
            + str(len(content)).encode("ascii")
            + b" >>\nstream\n"
            + content
            + b"\nendstream"
        )
        return self._obj(page_id, page) + self._obj(content_id, stream)

    def add_lines(self, lines: Iterable[str]) -> bytes:
        """Add text lines and return any completed page objects as bytes."""
        out = bytearray()
        for line in lines:
            self._buffer.append(line)
            while len(self._buffer) >= PER_PAGE_LINES:
                out += self._emit_page(self._buffer[:PER_PAGE_LINES])
                self._buffer = self._buffer[PER_PAGE_LINES:]
        return bytes(out)

    def finish(self) -> bytes:
        """Flush the last page, then pages object, catalog, xref, and trailer."""
        out = bytearray()
        if not self._started:
            out += self.start()
        if self._buffer or not self._page_ids:
            out += self._emit_page(self._buffer)
            self._buffer = []
        kids = " ".join(f"{pid} 0 R" for pid in self._page_ids)
        pages_body = f"<< /Type /Pages /Kids [{kids}] /Count {len(self._page_ids)} >>".encode(
            "ascii"
        )
        catalog_body = b"<< /Type /Catalog /Pages 2 0 R >>"
        out += self._obj(2, pages_body)
        out += self._obj(3, catalog_body)
        max_id = 3 + 2 * len(self._page_ids)
        xref_at = self._offset
        out += f"xref\n0 {max_id + 1}\n".encode("ascii")
        out += b"0000000000 65535 f \n"
        for number in range(1, max_id + 1):
            out += f"{self._offsets[number]:010d} 00000 n \n".encode("ascii")
        out += (
            f"trailer\n<< /Size {max_id + 1} /Root 3 0 R >>\nstartxref\n{xref_at}\n%%EOF\n"
        ).encode("ascii")
        return bytes(out)


def iter_pdf(events: Iterable[Any], *, title: str = DEFAULT_TITLE) -> Iterator[bytes]:
    """Yield PDF bytes for a stream of audit events."""
    pdf = PdfStream(title=title)
    yield pdf.start()
    yield pdf.add_lines([title, ""])
    for event in events:
        chunk = pdf.add_lines(event_lines(event))
        if chunk:
            yield chunk
    yield pdf.finish()


def export_pdf(events: list[Any], *, title: str = DEFAULT_TITLE) -> bytes:
    """Render a plain text list into a valid PDF 1.4 document."""
    return b"".join(iter_pdf(events, title=title))
