"""Webhook destination checks and payload signing (follow-up item 1).

Outbound webhooks post to a URL that an operator can type in. To stop the
server from calling internal services (server-side request forgery), every
delivery must use HTTPS, the host must resolve only to public addresses, and
an optional allowlist from ``NETCOMPLY_WEBHOOK_ALLOWLIST`` can narrow hosts.
When ``NETCOMPLY_WEBHOOK_SIGNING_SECRET`` is set, each POST carries an
HMAC-SHA256 signature over the timestamp and the exact body bytes.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import socket
from urllib.parse import urlsplit, urlunsplit

from app.core.config import get_settings

_BLOCKED_SUFFIXES = (
    ".local",
    ".internal",
    ".localhost",
    ".home.arpa",
    ".lan",
)
_BLOCKED_HOSTS = {"localhost", "localhost.localdomain", "metadata.google.internal", "instance-data"}


def _ip_is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def _parse_allowlist(raw: str) -> list[str]:
    entries: list[str] = []
    for part in (raw or "").split(","):
        item = part.strip().lower().rstrip(".")
        if item:
            entries.append(item)
    return entries


def _host_matches_allowlist(host: str, entries: list[str]) -> bool:
    if not entries:
        return True
    for entry in entries:
        if entry.startswith("*."):
            suffix = entry[1:]  # keeps the leading dot
            if host.endswith(suffix) and len(host) > len(suffix):
                return True
        elif host == entry:
            return True
    return False


def validate_webhook_url(url: str, *, allowlist: str | None = None) -> str | None:
    """Check format, HTTPS, host name, literal IP, and allowlist.

    Returns an error message, or ``None`` when the URL looks safe.
    """
    if not url:
        return "Webhook URL is empty."
    try:
        parts = urlsplit(url)
    except ValueError:
        return "Webhook URL is not valid."
    if parts.scheme.lower() != "https":
        return "Webhook URL must use https://."
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        return "Webhook URL needs a host name."
    if parts.username or parts.password:
        return "Webhook URL must not include a user name or password."
    try:
        port = parts.port
    except ValueError:
        return "Webhook URL has an invalid port."
    if port == 0:
        return "Webhook URL has an invalid port."
    if host in _BLOCKED_HOSTS or host.endswith(_BLOCKED_SUFFIXES):
        return "Webhook URL must not point to a private host."
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None and not _ip_is_public(literal):
        return "Webhook URL must not point to a private or reserved address."
    if literal is None and "." not in host:
        return "Webhook URL must use a full host name."
    raw_allow = get_settings().webhook_allowlist if allowlist is None else allowlist
    if not _host_matches_allowlist(host, _parse_allowlist(raw_allow)):
        return "Webhook host is not in NETCOMPLY_WEBHOOK_ALLOWLIST."
    return None


async def resolve_webhook_target(
    url: str,
) -> tuple[str | None, str]:
    """Resolve the host and return (error, pinned_ip).

    Every resolved address must be public. The caller can connect to the
    returned IP and send the real host name in the Host header and TLS SNI.
    """
    error = validate_webhook_url(url)
    if error:
        return error, ""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().rstrip(".")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        return None, str(literal)
    port = parts.port or 443
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, port, type=socket.SOCK_STREAM)
    except OSError:
        return "Webhook host could not be resolved.", ""
    if not infos:
        return "Webhook host could not be resolved.", ""
    for info in infos:
        address = str(info[4][0])
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            return "Webhook host resolved to an invalid address.", ""
        if not _ip_is_public(ip):
            return "Webhook host resolves to a private or reserved address.", ""
    return None, str(infos[0][4][0])


def pinned_url(url: str, ip: str) -> tuple[str, str]:
    """Return (url using the IP, Host header value with the real name)."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().rstrip(".")
    port = parts.port
    netloc_ip = f"[{ip}]" if ":" in ip else ip
    if port is not None:
        netloc_ip = f"{netloc_ip}:{port}"
        host_header = f"{host}:{port}"
    else:
        host_header = host
    pinned = urlunsplit((parts.scheme, netloc_ip, parts.path or "/", parts.query, ""))
    return pinned, host_header


def sign_payload(body: bytes, *, secret: str, timestamp: str) -> str:
    """Return ``sha256=<hex>`` for timestamp + '.' + body."""
    mac = hmac.new(secret.encode("utf-8"), timestamp.encode("ascii") + b"." + body, hashlib.sha256)
    return f"sha256={mac.hexdigest()}"


def verify_signature(body: bytes, *, secret: str, timestamp: str, signature: str) -> bool:
    """Check a signature produced by :func:`sign_payload`."""
    expected = sign_payload(body, secret=secret, timestamp=timestamp)
    return hmac.compare_digest(expected, signature)
