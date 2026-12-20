"""Shared async SSH / Scrapli connection and host-key helpers for Cisco CLI drivers."""

from __future__ import annotations

import contextlib
from typing import Any

from app.core.config import get_settings
from app.core.errors import (
    AuthenticationFailedError,
    CommandTimeoutError,
    DeviceUnreachableError,
    NetcomplyError,
)
from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import HostKeyInfo


def build_scrapli_kwargs(
    target: ConnectionTarget, secret: Any, *, privilege_levels: Any | None = None
) -> dict[str, Any]:
    settings = get_settings()
    kwargs: dict[str, Any] = {
        "host": target.host,
        "port": target.port,
        "auth_username": getattr(secret, "username", ""),
        "auth_password": secret.password,
        "auth_secondary": getattr(secret, "enable_secret", None) or "",
        "auth_strict_key": False,
        "ssh_config_file": False,
        "transport": "asyncssh",
        "timeout_socket": settings.ssh_connect_timeout_seconds,
        "timeout_transport": settings.ssh_connect_timeout_seconds,
        "timeout_ops": settings.ssh_command_timeout_seconds,
    }
    if privilege_levels is not None:
        kwargs["privilege_levels"] = privilege_levels
    return kwargs


async def open_scrapli_conn(
    conn: Any, target: ConnectionTarget, secret: Any, *, allow_escalation: bool = True
) -> Any:
    try:
        await conn.open()
    except Exception as exc:  # scrapli raises broad types; normalize cleanly
        msg = str(exc).lower()
        if "authentication" in msg or ("auth" in msg and "failed" in msg):
            raise AuthenticationFailedError(
                "Authentication failed for the selected device.",
                details={"device_id": target.device_id},
            ) from exc
        if "timed out" in msg or "timeout" in msg:
            raise CommandTimeoutError(
                "Connection to the device timed out.",
                details={"device_id": target.device_id},
            ) from exc
        raise DeviceUnreachableError(
            "The device is unreachable.",
            details={"device_id": target.device_id},
        ) from exc

    if not allow_escalation:
        return conn
    prompt = await conn.channel.get_prompt()
    if not prompt.rstrip().endswith("#") and getattr(secret, "enable_secret", None):
        try:
            await conn.acquire_priv("privilege_exec")
        except Exception as exc:
            raise AuthenticationFailedError(
                "Privilege escalation failed; check the credential profile's enable secret."
            ) from exc
    return conn


async def close_scrapli_conn(conn: Any) -> None:
    if conn is not None:
        with contextlib.suppress(Exception):
            await conn.close()


def get_scrapli_host_key(conn: Any) -> HostKeyInfo | None:
    transport = getattr(conn, "transport", None)
    session = getattr(transport, "session", None) if transport is not None else None
    if session is None:
        return None
    key = session.get_server_host_key()
    if key is None:
        return None
    return HostKeyInfo(
        key_type=key.get_algorithm(),
        fingerprint=key.get_fingerprint(hash_name="sha256"),
    )


async def send_command(conn: Any, command: str) -> str:
    response = await conn.send_command(command)
    if response.failed:
        raise NetcomplyError(f"Command failed: {command}")
    return response.result
