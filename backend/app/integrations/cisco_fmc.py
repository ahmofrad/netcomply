"""Shared async REST client for Cisco Secure Firewall Management Center (FMC)."""

from __future__ import annotations

import asyncio
import ssl
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from app.core.errors import (
    AuthenticationFailedError,
    CommandTimeoutError,
    DeviceUnreachableError,
    ErrorCode,
    NetcomplyError,
    ParsingFailedError,
)
from app.core.security import redact_text

_AUTH_PATH = "/api/fmc_platform/v1/auth/generatetoken"
_REFRESH_PATH = "/api/fmc_platform/v1/auth/refreshtoken"


class FmcRestClient:
    """Async FMC REST client handling token auth, refresh, and error normalization."""

    def __init__(
        self,
        *,
        base_url: str,
        verify_tls: bool | str = False,
        timeout: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.verify_tls = verify_tls
        self.timeout = timeout
        self._transport = transport
        self._sleep = sleep or asyncio.sleep
        self._client: httpx.AsyncClient | None = None
        self._username = ""
        self._password = ""
        self._access_token = ""
        self._refresh_token = ""
        self.domain = ""

    async def open(self, username: str, password: str) -> None:
        if not username:
            raise AuthenticationFailedError(
                "An FMC API user name is required in the credential profile."
            )
        self._username = username
        self._password = password
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_tls,
            timeout=self.timeout,
            transport=self._transport,
        )
        try:
            await self.authenticate()
        except Exception:
            await self.close()
            raise

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def authenticate(self) -> None:
        assert self._client is not None
        response = await self.send("POST", _AUTH_PATH, auth=(self._username, self._password))
        if response.status_code in (401, 403):
            raise AuthenticationFailedError(
                "Authentication failed for the FMC API. Check the credential profile and "
                "FMC user permissions."
            )
        if response.status_code >= 400:
            self.raise_for_status(response, "FMC token request")
        self._take_tokens(response)

    def _take_tokens(self, response: httpx.Response) -> None:
        assert self._client is not None
        access = response.headers.get("X-auth-access-token")
        refresh = response.headers.get("X-auth-refresh-token")
        domain = response.headers.get("DOMAIN_UUID")
        if not access or not refresh or not domain:
            raise ParsingFailedError(
                "FMC token response did not include the expected token headers."
            )
        self._access_token = access
        self._refresh_token = refresh
        self.domain = domain
        self._client.headers["X-auth-access-token"] = access

    async def _refresh_or_login(self) -> None:
        assert self._client is not None
        response = await self.send(
            "POST",
            _REFRESH_PATH,
            headers={
                "X-auth-access-token": self._access_token,
                "X-auth-refresh-token": self._refresh_token,
            },
        )
        if response.status_code == 204 or (
            200 <= response.status_code < 300 and response.headers.get("X-auth-access-token")
        ):
            try:
                self._take_tokens(response)
                return
            except ParsingFailedError:
                pass
        # Refresh tokens expire after a few uses; fall back to a full login.
        await self.authenticate()

    async def send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        assert self._client is not None
        try:
            return await self._client.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise CommandTimeoutError(f"The FMC request timed out ({method} {path}).") from exc
        except httpx.HTTPError as exc:
            cause = exc.__cause__ or exc.__context__
            if isinstance(cause, ssl.SSLError) or "certificate verify failed" in str(exc).lower():
                raise DeviceUnreachableError(
                    "FMC TLS certificate verification failed. Supply a trusted CA bundle "
                    "(NETCOMPLY_FTD_FMC_CA_BUNDLE) or use TOFU mode "
                    "(NETCOMPLY_FTD_FMC_VERIFY_TLS=false)."
                ) from exc
            raise DeviceUnreachableError("The FMC server could not be reached.") from exc

    async def api(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        response = await self.send(method, path, **kwargs)
        if response.status_code == 401:
            await self._refresh_or_login()
            response = await self.send(method, path, **kwargs)
        return response

    @staticmethod
    def _error_text(response: httpx.Response) -> str:
        try:
            payload = response.json()
        except ValueError:
            return "no details"
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                messages = error.get("messages")
                if isinstance(messages, list) and messages:
                    first = messages[0]
                    if isinstance(first, dict) and first.get("description"):
                        return str(first["description"])
                if error.get("message"):
                    return str(error["message"])
        return "no details"

    def raise_for_status(self, response: httpx.Response, action: str) -> None:
        message = redact_text(self._error_text(response))[:300]
        raise NetcomplyError(
            f"{action} was rejected by FMC (HTTP {response.status_code}): {message}",
            code=ErrorCode.COMMAND_REJECTED,
            http_status=502,
        )

    async def request_data(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        response = await self.api(method, path, json=json, params=params)
        if response.status_code >= 400:
            self.raise_for_status(response, "The FMC API request")
        if response.status_code == 204 or not response.content:
            return {}
        try:
            return response.json()
        except ValueError as exc:
            raise ParsingFailedError("FMC returned a non-JSON response.") from exc

    def config_path(self, suffix: str) -> str:
        return f"/api/fmc_config/v1/domain/{self.domain}{suffix}"

    async def sleep(self, seconds: float) -> None:
        await self._sleep(seconds)

    async def poll_task(
        self,
        task_id: str,
        *,
        timeout_seconds: float,
        poll_seconds: float,
        ok_states: frozenset[str],
        fail_states: frozenset[str],
    ) -> None:
        deadline = time.monotonic() + timeout_seconds
        poll = max(1.0, poll_seconds)
        while True:
            status_data = await self.request_data(
                "GET",
                self.config_path(f"/job/taskstatuses/{task_id}"),
            )
            state = str(status_data.get("status") or status_data.get("taskStatus") or "").upper()
            if state in ok_states:
                return
            if state in fail_states:
                message = redact_text(str(status_data.get("message") or state))[:300]
                raise NetcomplyError(
                    f"FMC deployment failed: {message}",
                    code=ErrorCode.COMMAND_REJECTED,
                    http_status=502,
                )
            if time.monotonic() >= deadline:
                raise CommandTimeoutError(
                    f"FMC deployment task {task_id} did not finish within "
                    f"{int(timeout_seconds)} seconds."
                )
            await self.sleep(poll)
