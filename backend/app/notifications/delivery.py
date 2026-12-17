"""External notification delivery: email over SMTP and per-user webhooks.

Deliveries are queued in the database (``notification_deliveries``), sent in
the background, and retried with a growing delay until they succeed or run
out of attempts (Item 5). Failures are logged without secrets and counted in
the metrics registry.
"""

from __future__ import annotations

import asyncio
import json
import smtplib
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.metrics import inc, set_gauge
from app.core.security import redact_text
from app.models.notifications import NotificationDelivery
from app.models.rbac import User

log = get_logger(__name__)

# Keep strong references so background tasks are not garbage-collected.
_pending: set[asyncio.Task[Any]] = set()

RETRY_CAP_SECONDS = 3600


@dataclass(frozen=True)
class Delivery:
    channel: str  # "email" | "webhook"
    destination: str
    payload: dict[str, Any]


def email_enabled() -> bool:
    return bool(get_settings().smtp_host)


def _send_smtp(
    message: EmailMessage,
    *,
    host: str,
    port: int,
    username: str,
    password: str,
    starttls: bool,
    timeout: int,
) -> None:
    if starttls:
        with smtplib.SMTP(host, port, timeout=timeout) as client:
            client.starttls()
            if username:
                client.login(username, password)
            client.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=timeout) as client:
            if username:
                client.login(username, password)
            client.send_message(message)


async def attempt_email(*, to: str, subject: str, body: str) -> tuple[bool, str | None]:
    """Try one email send. Returns (ok, error text)."""
    settings = get_settings()
    if not settings.smtp_host or not to:
        return False, "SMTP is not configured"
    message = EmailMessage()
    message["From"] = settings.smtp_from
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    try:
        await asyncio.to_thread(
            _send_smtp,
            message,
            host=settings.smtp_host,
            port=settings.smtp_port,
            username=settings.smtp_username,
            password=settings.smtp_password,
            starttls=settings.smtp_starttls,
            timeout=settings.smtp_timeout_seconds,
        )
    except Exception as exc:
        inc("netcomply_notification_delivery_failures_total")
        error = redact_text(str(exc))[:300]
        log.warning("notification_email_failed", error=error)
        return False, error
    inc("netcomply_email_deliveries_total")
    return True, None


async def send_email(*, to: str, subject: str, body: str) -> bool:
    """Send one email. Returns False when SMTP is off or the send failed."""
    ok, _ = await attempt_email(to=to, subject=subject, body=body)
    return ok


async def attempt_webhook(*, url: str, payload: dict[str, Any]) -> tuple[bool, str | None]:
    """Try one webhook post. Returns (ok, error text).

    The destination is checked before every attempt: HTTPS only, public
    addresses only, optional allowlist. The request connects to the checked
    IP with the real host name in the Host header and TLS SNI. Redirects are
    not followed and proxy env vars are ignored. With a signing secret set,
    an HMAC-SHA256 header signs the timestamp and exact body bytes.
    """
    if not url:
        return False, "Webhook URL is empty"
    from urllib.parse import urlsplit

    from app.core.webhook_guard import pinned_url, resolve_webhook_target, sign_payload

    guard_error, ip = await resolve_webhook_target(url)
    if guard_error:
        inc("netcomply_notification_deliveries_blocked_total")
        log.warning("notification_webhook_blocked", reason=guard_error)
        return False, guard_error
    settings = get_settings()
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if settings.webhook_signing_secret:
        timestamp = str(int(time.time()))
        headers["X-Netcomply-Timestamp"] = timestamp
        headers["X-Netcomply-Signature"] = sign_payload(
            body, secret=settings.webhook_signing_secret, timestamp=timestamp
        )
    send_url, host_header = pinned_url(url, ip)
    headers["Host"] = host_header
    hostname = (urlsplit(url).hostname or "").lower().rstrip(".")
    try:
        import httpx

        async with httpx.AsyncClient(timeout=5, follow_redirects=False, trust_env=False) as client:
            response = await client.post(
                send_url,
                content=body,
                headers=headers,
                extensions={"sni_hostname": hostname},
            )
            response.raise_for_status()
    except Exception as exc:
        inc("netcomply_notification_delivery_failures_total")
        error = redact_text(str(exc))[:300]
        log.warning("notification_webhook_failed", error=error)
        return False, error
    inc("netcomply_webhook_deliveries_total")
    return True, None


async def send_webhook(*, url: str, payload: dict[str, Any]) -> bool:
    """POST one JSON payload. Returns False when off or the post failed."""
    ok, _ = await attempt_webhook(url=url, payload=payload)
    return ok


def enqueue(session: AsyncSession, deliveries: list[Delivery]) -> int:
    """Queue deliveries in the caller's transaction (Item 5)."""
    if not deliveries:
        return 0
    settings = get_settings()
    now = datetime.now(UTC)
    for item in deliveries:
        session.add(
            NotificationDelivery(
                channel=item.channel,
                destination=item.destination,
                payload_json=item.payload,
                status="PENDING",
                attempts=0,
                max_attempts=max(1, settings.notification_max_attempts),
                next_attempt_at=now,
            )
        )
    return len(deliveries)


def kick() -> None:
    """Process due deliveries soon in a background task, from a running loop."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if any(not task.done() for task in _pending):
        return
    task = loop.create_task(process_pending_once(), name="notification-delivery")
    _pending.add(task)
    task.add_done_callback(_pending.discard)


async def _attempt(row: NotificationDelivery) -> tuple[bool, str | None]:
    if row.channel == "email":
        return await attempt_email(
            to=row.destination,
            subject=str(row.payload_json.get("subject", "Netcomply notification")),
            body=str(row.payload_json.get("body", "")),
        )
    if row.channel == "webhook":
        payload = row.payload_json.get("payload")
        if not isinstance(payload, dict):
            payload = row.payload_json
        return await attempt_webhook(url=row.destination, payload=payload)
    return False, f"Unknown delivery channel {row.channel!r}"


async def process_due(
    session: AsyncSession, *, now: datetime | None = None, limit: int = 50
) -> dict[str, int]:
    """Send due PENDING deliveries, record results, and set retry times.

    Rows are locked with SKIP LOCKED so two workers never send the same row.
    """
    settings = get_settings()
    at = now or datetime.now(UTC)
    rows = (
        (
            await session.execute(
                select(NotificationDelivery)
                .where(
                    NotificationDelivery.status == "PENDING",
                    NotificationDelivery.next_attempt_at <= at,
                )
                .order_by(NotificationDelivery.next_attempt_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        )
        .scalars()
        .all()
    )
    result = {"processed": 0, "sent": 0, "retried": 0, "failed": 0}
    for row in rows:
        ok, error = await _attempt(row)
        row.attempts += 1
        result["processed"] += 1
        if ok:
            row.status = "SENT"
            row.sent_at = datetime.now(UTC)
            row.last_error = None
            result["sent"] += 1
            continue
        row.last_error = (error or "delivery failed")[:512]
        if row.attempts >= row.max_attempts:
            row.status = "FAILED"
            result["failed"] += 1
            inc("netcomply_notification_deliveries_failed_total")
            log.error(
                "alert_notification_delivery_failed",
                channel=row.channel,
                attempts=row.attempts,
                hint="A notification delivery ran out of retries. Check SMTP and webhook setup.",
            )
        else:
            result["retried"] += 1
            inc("netcomply_notification_deliveries_retried_total")
            backoff = min(
                RETRY_CAP_SECONDS,
                max(1, settings.notification_retry_base_seconds) * 2 ** (row.attempts - 1),
            )
            row.next_attempt_at = at + timedelta(seconds=backoff)
    await session.commit()
    pending = (
        await session.execute(
            select(func.count(NotificationDelivery.id)).where(
                NotificationDelivery.status == "PENDING"
            )
        )
    ).scalar_one()
    set_gauge("netcomply_notification_deliveries_pending", float(pending))
    return result


async def process_pending_once() -> dict[str, int]:
    """Open a fresh session and process due deliveries."""
    from app.database.session import get_sessionmaker

    try:
        async with get_sessionmaker()() as session:
            return await process_due(session)
    except Exception:
        log.warning("notification_delivery_worker_error", exc_info=True)
        return {"processed": 0, "sent": 0, "retried": 0, "failed": 0}


async def targets_for_users(
    session: AsyncSession, user_ids: list[uuid.UUID]
) -> list[tuple[User, str]]:
    """Return (user, webhook URL) pairs for users who can receive delivery."""
    if not user_ids:
        return []
    rows = (
        (await session.execute(select(User).where(User.id.in_(user_ids), User.enabled.is_(True))))
        .scalars()
        .all()
    )
    global_webhook = get_settings().approval_webhook_url
    out: list[tuple[User, str]] = []
    for user in rows:
        webhook = user.notify_webhook_url or global_webhook
        has_email = bool(user.email) and user.notify_email and email_enabled()
        if has_email or webhook:
            out.append((user, webhook or ""))
    return out


def detect_webhook_format(url: str, configured: str = "auto") -> str:
    fmt = (configured or "auto").lower()
    if fmt != "auto":
        return fmt
    low = (url or "").lower()
    if "hooks.slack.com" in low:
        return "slack"
    if "webhook.office.com" in low or "logic.azure.com" in low:
        return "teams"
    if "/hooks/" in low:
        return "mattermost"
    return "generic"


def format_chatops_payload(
    *,
    url: str,
    kind: str,
    title: str,
    body: str,
    task_id: uuid.UUID | None,
    webhook_format: str = "auto",
) -> dict[str, Any]:
    """Build webhook JSON tailored for Slack, MS Teams, Mattermost, or generic HTTP."""
    tid = str(task_id) if task_id else None
    base: dict[str, Any] = {
        "kind": kind,
        "title": title,
        "body": body,
        "task_id": tid,
        "notification": {"title": title, "body": body, "kind": kind},
    }
    fmt = detect_webhook_format(url, webhook_format)
    if fmt == "slack":
        blocks: list[dict[str, Any]] = [
            {"type": "header", "text": {"type": "plain_text", "text": title[:150]}},
            {"type": "section", "text": {"type": "mrkdwn", "text": body[:2800]}},
        ]
        if tid:
            blocks.append(
                {
                    "type": "context",
                    "elements": [
                        {"type": "mrkdwn", "text": f"*Event:* `{kind}` | *Task:* `{tid}`"}
                    ],
                }
            )
        return {**base, "text": f"*{title}*\n{body}", "blocks": blocks}
    if fmt == "mattermost":
        color = "#d97706" if "waiting" in kind or "expir" in kind else "#2563eb"
        return {
            **base,
            "username": "Netcomply",
            "text": f"### {title}\n{body}" + (f"\n- **Task ID:** `{tid}`" if tid else ""),
            "attachments": [{"color": color, "title": title, "text": body}],
        }
    if fmt == "teams":
        facts = [{"title": "Event", "value": kind}]
        if tid:
            facts.append({"title": "Task ID", "value": tid})
        return {
            **base,
            "type": "message",
            "attachments": [
                {
                    "contentType": "application/vnd.microsoft.card.adaptive",
                    "content": {
                        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                        "type": "AdaptiveCard",
                        "version": "1.4",
                        "body": [
                            {
                                "type": "TextBlock",
                                "size": "Medium",
                                "weight": "Bolder",
                                "text": title,
                            },
                            {"type": "TextBlock", "wrap": True, "text": body},
                            {"type": "FactSet", "facts": facts},
                        ],
                    },
                }
            ],
        }
    return base


def deliveries_for(
    *,
    kind: str,
    title: str,
    body: str | None,
    task_id: uuid.UUID | None,
    targets: list[tuple[User, str]],
) -> list[Delivery]:
    """Build email and webhook payloads for one notification event."""
    out: list[Delivery] = []
    text = body or title
    fmt = getattr(get_settings(), "webhook_format", "auto")
    for user, webhook in targets:
        if user.email and user.notify_email and email_enabled():
            out.append(
                Delivery(
                    channel="email",
                    destination=user.email,
                    payload={
                        "subject": f"Netcomply: {title}",
                        "body": f"{title}\n\n{text}\n"
                        + (f"\nTask: {task_id}\n" if task_id else ""),
                    },
                )
            )
        if webhook:
            out.append(
                Delivery(
                    channel="webhook",
                    destination=webhook,
                    payload=format_chatops_payload(
                        url=webhook,
                        kind=kind,
                        title=title,
                        body=text,
                        task_id=task_id,
                        webhook_format=fmt,
                    ),
                )
            )
    return out
