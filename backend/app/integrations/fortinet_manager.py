"""Shared async JSON-RPC client for FortiManager and FortiAnalyzer.

FortiManager and FortiAnalyzer expose identical JSON-RPC 2.0 envelopes on
``POST /jsonrpc`` with either a session token acquired via ``/sys/login/user``
or an HTTP Bearer API token.
"""

from __future__ import annotations

import contextlib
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


class FortinetJsonRpcClient:
    """Async JSON-RPC client shared by FortiManager and FortiAnalyzer drivers."""

    def __init__(
        self,
        *,
        base_url: str,
        verify_tls: bool | str = True,
        timeout: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
        product_name: str = "FortiManager",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.verify_tls = verify_tls
        self.timeout = timeout
        self._transport = transport
        self.product_name = product_name
        self._client: httpx.AsyncClient | None = None
        self._session_token: str | None = None
        self._credentials: tuple[str, str] | None = None
        self._bearer_token: str | None = None
        self._rpc_id = 0

    async def open(self, username: str, password: str) -> None:
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if username.lower() in {"token", "apikey", "api_key"}:
            self._bearer_token = password
            headers["Authorization"] = f"Bearer {password}"
        else:
            self._credentials = (username, password)
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            verify=self.verify_tls,
            timeout=self.timeout,
            headers=headers,
            transport=self._transport,
        )
        try:
            if self._bearer_token is None:
                await self._login()
            await self.rpc("get", "/sys/status")
        except NetcomplyError:
            await self.close()
            raise

    async def _login(self) -> None:
        assert self._credentials is not None
        username, password = self._credentials
        payload = {
            "id": self._next_id(),
            "method": "exec",
            "params": [
                {
                    "url": "/sys/login/user",
                    "data": {"user": username, "passwd": password},
                }
            ],
        }
        response = await self._post_raw(payload)
        session = response.get("session")
        results = response.get("result") or []
        first = results[0] if isinstance(results, list) and results else {}
        raw_status = first.get("status") if isinstance(first, dict) else {}
        status = raw_status if isinstance(raw_status, dict) else {}
        code = status.get("code")
        if code not in (0, None) or not session:
            raise AuthenticationFailedError(
                f"Authentication failed for {self.product_name}.",
                details={"rpc_code": code, "message": status.get("message")},
            )
        self._session_token = str(session)

    async def close(self) -> None:
        if self._client is not None:
            if self._session_token and self._bearer_token is None:
                with contextlib.suppress(Exception):
                    await self._post_raw(
                        {
                            "id": self._next_id(),
                            "method": "exec",
                            "params": [{"url": "/sys/logout"}],
                            "session": self._session_token,
                        }
                    )
            await self._client.aclose()
            self._client = None
            self._session_token = None

    def _next_id(self) -> int:
        self._rpc_id += 1
        return self._rpc_id

    async def rpc(
        self,
        method: str,
        url: str,
        data: Any = None,
        *,
        fields: list[str] | None = None,
        filter_: Any = None,
        extra: dict[str, Any] | None = None,
        _retried: bool = False,
    ) -> Any:
        param: dict[str, Any] = {"url": url}
        if data is not None:
            param["data"] = data
        if fields is not None:
            param["fields"] = fields
        if filter_ is not None:
            param["filter"] = filter_
        if extra:
            param.update(extra)

        body: dict[str, Any] = {
            "id": self._next_id(),
            "method": method,
            "params": [param],
        }
        if self._session_token and self._bearer_token is None:
            body["session"] = self._session_token

        try:
            payload = await self._post_raw(body)
        except AuthenticationFailedError:
            if not _retried and self._credentials is not None and self._bearer_token is None:
                await self._login()
                return await self.rpc(
                    method,
                    url,
                    data,
                    fields=fields,
                    filter_=filter_,
                    extra=extra,
                    _retried=True,
                )
            raise

        results = payload.get("result")
        if not isinstance(results, list) or not results:
            raise ParsingFailedError(f"{self.product_name} returned an empty JSON-RPC result list.")
        first = results[0]
        if not isinstance(first, dict):
            return first
        status = first.get("status") or {}
        code = status.get("code", 0)
        # -11 / -20 typically indicate expired/invalid JSON-RPC sessions.
        if code in (-11, -20) and not _retried and self._credentials is not None:
            await self._login()
            return await self.rpc(
                method,
                url,
                data,
                fields=fields,
                filter_=filter_,
                extra=extra,
                _retried=True,
            )
        if code != 0:
            raise NetcomplyError(
                f"{self.product_name} JSON-RPC error ({code}): {status.get('message', 'unknown')}.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
                details={"rpc_code": code, "url": url},
            )
        return first.get("data")

    async def _post_raw(self, body: dict[str, Any]) -> dict[str, Any]:
        assert self._client is not None
        try:
            response = await self._client.post("/jsonrpc", json=body)
        except httpx.ConnectError as exc:
            raise DeviceUnreachableError(f"{self.product_name} is unreachable.") from exc
        except httpx.TimeoutException as exc:
            raise CommandTimeoutError(f"{self.product_name} did not respond in time.") from exc

        if response.status_code == 401:
            raise AuthenticationFailedError(
                f"Authentication failed for {self.product_name}.",
            )
        if response.status_code >= 400:
            raise NetcomplyError(
                f"{self.product_name} rejected the request (HTTP {response.status_code}).",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )
        try:
            parsed = response.json()
        except ValueError as exc:
            raise ParsingFailedError(f"{self.product_name} returned a non-JSON response.") from exc
        if not isinstance(parsed, dict):
            raise ParsingFailedError(f"{self.product_name} returned a non-object JSON payload.")
        return parsed
