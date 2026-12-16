"""Unit tests for webhook safety checks, signing, and streaming audit export."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.audit.export import (
    CSV_COLUMNS,
    PdfStream,
    csv_header,
    csv_row,
    event_lines,
    export_csv,
    export_pdf,
    iter_pdf,
)
from app.core.webhook_guard import (
    pinned_url,
    sign_payload,
    validate_webhook_url,
    verify_signature,
)


def _event(n: int = 1):
    return SimpleNamespace(
        id=uuid.UUID(int=n),
        event_type="task.approved",
        actor_user_id=None,
        task_id=uuid.uuid4(),
        execution_id=None,
        device_id=None,
        request_id="req-1",
        source_ip=None,
        metadata_json={"ok": True},
        created_at=datetime(2026, 12, 16, 10, 0, tzinfo=UTC),
    )


@pytest.mark.parametrize(
    "url",
    [
        "https://hooks.example.com/netcomply",
        "https://hooks.example.com:8443/path?x=1",
        "https://93.184.216.34/hook",
    ],
)
def test_valid_public_https_webhook_urls_pass(url: str):
    assert validate_webhook_url(url, allowlist="") is None


@pytest.mark.parametrize(
    "url,expected",
    [
        ("http://hooks.example.com/x", "https://"),
        ("https://localhost/x", "private host"),
        ("https://127.0.0.1/x", "private or reserved"),
        ("https://10.0.0.5/x", "private or reserved"),
        ("https://169.254.169.254/latest", "private or reserved"),
        ("https://[::1]/x", "private or reserved"),
        ("https://service.internal/x", "private host"),
        ("https://printer/x", "full host name"),
        ("https://user:pass@hooks.example.com/x", "user name or password"),
        ("ftp://hooks.example.com/x", "https://"),
        ("https://hooks.example.com:0/x", "invalid port"),
    ],
)
def test_unsafe_webhook_urls_are_rejected(url: str, expected: str):
    error = validate_webhook_url(url, allowlist="")
    assert error is not None
    assert expected in error


def test_webhook_allowlist_matches_exact_and_wildcard_hosts():
    url = "https://hooks.example.com/x"
    assert validate_webhook_url(url, allowlist="other.test") is not None
    assert validate_webhook_url(url, allowlist="hooks.example.com") is None
    assert validate_webhook_url("https://a.hooks.example.com/x", allowlist="*.example.com") is None
    assert validate_webhook_url("https://example.com/x", allowlist="*.example.com") is not None


def test_pinned_url_uses_resolved_ip_and_keeps_host_header():
    url, host = pinned_url("https://hooks.example.com:8443/notify?x=1", "93.184.216.34")
    assert url == "https://93.184.216.34:8443/notify?x=1"
    assert host == "hooks.example.com:8443"
    v6 = "2606:2800:220:1:248:1893:25c8:1946"
    v6_url, v6_host = pinned_url("https://hooks.example.com/notify", v6)
    assert v6_url.startswith("https://[2606:2800:220:1:248:1893:25c8:1946]/notify")
    assert v6_host == "hooks.example.com"


def test_webhook_signature_round_trip_and_tamper_check():
    body = b'{"hello":"world"}'
    signature = sign_payload(body, secret="s3cret", timestamp="1700000000")
    assert signature.startswith("sha256=")
    assert verify_signature(body, secret="s3cret", timestamp="1700000000", signature=signature)
    assert not verify_signature(
        body + b" ", secret="s3cret", timestamp="1700000000", signature=signature
    )
    assert not verify_signature(body, secret="s3cret", timestamp="1700000001", signature=signature)


def test_streaming_csv_matches_batch_export():
    events = [_event(1), _event(2)]
    streamed = csv_header() + b"".join(csv_row(e) for e in events)
    assert streamed == export_csv(events)
    assert streamed.decode("utf-8").splitlines()[0].split(",") == CSV_COLUMNS


def test_streaming_pdf_matches_export_pdf_and_handles_many_pages():
    events = [_event(i) for i in range(1, 200)]
    streamed = b"".join(iter_pdf(events))
    assert streamed == export_pdf(events)
    assert streamed.startswith(b"%PDF-1.4")
    assert streamed.rstrip().endswith(b"%%EOF")
    assert b"/Count 6" in streamed


def test_pdf_stream_can_add_lines_batch_by_batch():
    pdf = PdfStream()
    chunks = [pdf.start(), pdf.add_lines(["Netcomply audit events", ""])]
    for i in range(1, 80):
        chunks.append(pdf.add_lines(event_lines(_event(i))))
    chunks.append(pdf.finish())
    body = b"".join(chunks)
    assert body.startswith(b"%PDF-1.4")
    assert b"startxref" in body
    assert b"task=00000000" in body or b"task=" in body
