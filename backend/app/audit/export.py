"""Audit event export: CSV and a small dependency-free PDF writer (Item 6)."""

from __future__ import annotations

import csv
import io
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
    import json

    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def export_csv(events: list[Any]) -> bytes:
    """Render audit events as UTF-8 CSV with a header row."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS)
    writer.writeheader()
    for event in events:
        writer.writerow(_row(event))
    return buffer.getvalue().encode("utf-8")


def _escape_pdf_text(text: str) -> str:
    safe = text.encode("latin-1", errors="replace").decode("latin-1")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _pdf_lines(events: list[Any], title: str) -> list[str]:
    lines = [title, ""]
    for event in events:
        row = _row(event)
        lines.append(
            f"{row['created_at'][:19]}  {row['event_type']:<28}  "
            f"task={row['task_id'][:8] or '-'}  actor={row['actor_user_id'][:8] or '-'}  "
            f"id={row['id']}"
        )
        if row["metadata"] and row["metadata"] != "{}":
            lines.append(f"    metadata: {row['metadata'][:120]}")
    return lines


def export_pdf(events: list[Any], *, title: str = "Netcomply audit events") -> bytes:
    """Render a plain text list into a valid PDF 1.4 document.

    No PDF library is a project dependency, so this writes the minimal
    structure directly: one Helvetica font, A4 pages, 70 lines per page.
    """
    lines = _pdf_lines(events, title)
    per_page = 70
    pages = [lines[i : i + per_page] for i in range(0, max(1, len(lines)), per_page)]

    objects: list[bytes] = []
    page_ids: list[int] = []
    # Object ids: 1 catalog, 2 pages, 3 font, then page/content pairs.
    next_id = 4
    content_objects: list[tuple[int, int, bytes]] = []
    for page_lines in pages:
        page_id = next_id
        content_id = next_id + 1
        next_id += 2
        page_ids.append(page_id)
        stream_parts = ["BT", "/F1 8 Tf", "40 802 Td", "10 TL"]
        for index, line in enumerate(page_lines):
            if index == 0:
                stream_parts.append(f"({_escape_pdf_text(line[:110])}) Tj")
            else:
                stream_parts.append("T*")
                stream_parts.append(f"({_escape_pdf_text(line[:110])}) Tj")
        stream_parts.append("ET")
        content = "\n".join(stream_parts).encode("latin-1", errors="replace")
        content_objects.append((page_id, content_id, content))

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii"))
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for _page_id, content_id, content in content_objects:
        objects.append(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
            ).encode("ascii")
        )
        objects.append(
            b"<< /Length "
            + str(len(content)).encode("ascii")
            + b" >>\nstream\n"
            + content
            + b"\nendstream"
        )

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode("ascii")
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode("ascii")
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n"
    ).encode("ascii")
    return bytes(out)
