"""Lockout-safe HTTP request guard shared by camera and NVR drivers.

Cameras and NVRs often have small login failure limits. This guard:
- runs at most ``camera_max_concurrent_per_host`` requests per host at once;
- retries only transient failures (never HTTP 401/403);
- puts a host in cooldown after an authentication failure so later capability
  calls do not keep trying bad credentials and lock the account.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import httpx

from app.core.config import get_settings
from app.core.errors import AuthenticationFailedError
from app.core.logging import get_logger

log = get_logger(__name__)
_RETRYABLE_STATUS = {429, 502, 503, 504}
AuthFailureHandler = Callable[[str], Awaitable[None]]


@dataclass
class _HostState:
    blocked_until: float = 0.0
    semaphores: dict[int, asyncio.Semaphore] = field(default_factory=dict)


_HOSTS: dict[str, _HostState] = {}


def reset_camera_request_guards() -> None:
    """Clear process-local cooldowns and semaphores (used by tests)."""
    _HOSTS.clear()


def _state(host: str) -> _HostState:
    return _HOSTS.setdefault(host.lower(), _HostState())


def _semaphore(state: _HostState, limit: int) -> asyncio.Semaphore:
    loop_id = id(asyncio.get_running_loop())
    sem = state.semaphores.get(loop_id)
    if sem is None:
        sem = asyncio.Semaphore(max(1, limit))
        state.semaphores[loop_id] = sem
    return sem


def mark_auth_failure(host: str) -> None:
    settings = get_settings()
    _state(host).blocked_until = time.monotonic() + max(
        0.0, float(settings.camera_auth_failure_cooldown_seconds)
    )


class CameraRequestGuard:
    """Bound concurrency, transient retries, and auth lockout cooldown."""

    def __init__(self) -> None:
        self.on_auth_failure: AuthFailureHandler | None = None

    async def get(self, client: httpx.AsyncClient, path: str, *, host: str) -> httpx.Response:
        return await self._request("GET", client, path, host=host)

    async def post(
        self,
        client: httpx.AsyncClient,
        path: str,
        *,
        host: str,
        content: bytes | str | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """Single read-only SOAP POST request (ONVIF read methods only)."""
        return await self._request(
            "POST", client, path, host=host, content=content, headers=headers
        )

    async def _request(
        self,
        method: str,
        client: httpx.AsyncClient,
        path: str,
        *,
        host: str,
        content: bytes | str | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        settings = get_settings()
        state = _state(host)
        remaining = state.blocked_until - time.monotonic()
        if remaining > 0:
            raise AuthenticationFailedError(
                "Camera authentication is cooling down after a failed login. "
                f"Try again in {int(remaining) + 1} seconds."
            )
        max_attempts = max(1, int(settings.camera_retry_attempts) + 1)
        backoff = max(0.0, float(settings.camera_retry_backoff_seconds))
        semaphore = _semaphore(state, int(settings.camera_max_concurrent_per_host))
        last_exc: Exception | None = None
        async with semaphore:
            for attempt in range(max_attempts):
                try:
                    if method == "POST":
                        response = await client.post(path, content=content, headers=headers)
                    else:
                        response = await client.get(path)
                except (httpx.TimeoutException, httpx.HTTPError) as exc:
                    last_exc = exc
                    if attempt + 1 >= max_attempts:
                        raise
                else:
                    last_exc = None
                    if response.status_code == 401:
                        mark_auth_failure(host)
                        if self.on_auth_failure is not None:
                            try:
                                await self.on_auth_failure(host)
                            except Exception as exc:
                                log.warning(
                                    "camera_cooldown_handler_failed",
                                    error=str(exc)[:200],
                                )
                        return response
                    if (
                        response.status_code not in _RETRYABLE_STATUS
                        or attempt + 1 >= max_attempts
                    ):
                        return response
                if backoff:
                    delay = backoff * (2**attempt) + random.uniform(0, backoff)  # noqa: S311
                    await asyncio.sleep(delay)
        assert last_exc is not None
        raise last_exc
