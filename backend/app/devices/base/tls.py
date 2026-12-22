"""Shared TLS peer certificate fingerprint helper (TOFU pinning, SECURITY.md §10.1)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import ssl
from datetime import datetime

from app.devices.base.models import HostKeyInfo


def _certificate_not_after(cert: bytes) -> datetime | None:
    try:
        from cryptography import x509

        parsed = x509.load_der_x509_certificate(cert)
        return parsed.not_valid_after_utc
    except Exception:
        return None


async def get_tls_host_key(host: str, port: int) -> HostKeyInfo | None:
    """Fetch the peer X.509 certificate SHA-256 fingerprint for TOFU verification.

    Returns ``None`` if no TLS peer cert is reachable (for example under unit-test
    ``httpx.MockTransport``).
    """
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        _reader, writer = await asyncio.open_connection(host, port, ssl=ctx)
        ssl_object = writer.get_extra_info("ssl_object")
        cert = ssl_object.getpeercert(binary_form=True) if ssl_object is not None else None
        writer.close()
        await writer.wait_closed()
    except Exception:
        return None
    if cert is None:
        return None
    return HostKeyInfo(
        key_type="tls-x509",
        fingerprint="SHA256:" + base64.b64encode(hashlib.sha256(cert).digest()).decode(),
        not_after=_certificate_not_after(cert),
    )
