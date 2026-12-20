"""HPE MSA storage XML API driver tests (httpx.MockTransport fixtures).

Response shapes follow the documented HPE MSA XML API (dataType: ipa):
``GET /api/login`` then ``GET /api/show/<command>`` with a sessionKey header.
No live MSA array was used.
"""

# ruff: noqa: S106, S107, S324 - mock transport, fake credentials, legacy MD5 login path

from __future__ import annotations

import hashlib
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.core.errors import (
    AuthenticationFailedError,
    CommandTimeoutError,
    DeviceUnreachableError,
    ErrorCode,
    NetcomplyError,
    ParsingFailedError,
)
from app.devices.base.driver import ConnectionTarget
from app.devices.hpe_msa.driver import HpeMsaDriver

pytestmark = pytest.mark.integration

_SUCCESS = {
    "response-type": "success",
    "response-type-numeric": "0",
    "return-code": "0",
}


def _secret(username: str = "monitor", password: str = "secret") -> SimpleNamespace:
    return SimpleNamespace(username=username, password=password, enable_secret=None)


def _target(hostname: str = "MSA-LAB-01", host: str = "10.40.0.10") -> ConnectionTarget:
    return ConnectionTarget(
        host=host, port=443, platform="msa", device_id="msa-1", hostname=hostname
    )


def _prop_xml(props: dict[str, str]) -> str:
    return "".join(f'<PROPERTY name="{key}">{value}</PROPERTY>' for key, value in props.items())


def _xml(props: dict[str, str], rows: list[dict[str, str]] | None = None) -> str:
    wrapper = _prop_xml({**_SUCCESS, **props})
    if rows is None:
        return f"<RESPONSE><OBJECT>{wrapper}</OBJECT></RESPONSE>"
    nested = "".join(f"<OBJECT>{_prop_xml(row)}</OBJECT>" for row in rows)
    return f"<RESPONSE><OBJECT>{wrapper}{nested}</OBJECT></RESPONSE>"


class FakeMsa:
    def __init__(
        self, *, login_mode: str = "basic", generation: str = "2050"
    ) -> None:
        self.login_mode = login_mode
        self.generation = generation
        self.base_key = "sess-key"
        self.current_key = "sess-key"
        self.issued = 0
        self.requests: list[dict[str, Any]] = []
        self.write_commands: list[str] = []
        self.bad_auth = False
        self.raise_connect_error = False
        self.raise_timeout = False
        self.fail_command: str | None = None
        self.bad_xml_command: str | None = None
        self.oversize_command: str | None = None
        self.empty_system = False
        self.stale_once = False

    @property
    def firmware(self) -> str:
        return {"2040": "GL220P001", "2050": "GL225P001", "2060": "GL320P001"}[
            self.generation
        ]

    def _login_xml(self) -> str:
        return _xml({**_SUCCESS, "sessionKey": self.current_key})

    def _show_rows(self, command: str) -> tuple[dict[str, str], list[dict[str, str]] | None]:
        if command == "system":
            if self.empty_system:
                return {}, None
            return (
                {
                    "name": "msa-lab",
                    "vendor-name": "HPE",
                    "product-id": f"HPE MSA {self.generation} SAN",
                    "midplane-serial-number": "2M12345678",
                    "health": "OK",
                    "health-reason": "",
                    "enclosures": "2",
                },
                None,
            )
        if command == "controllers":
            return {}, [
                {
                    "controller-id": "A",
                    "status": "Operational",
                    "serial-number": "SN-CTRL-A",
                    "fw-version": self.firmware,
                    "hw-version": "HW-A",
                },
                {
                    "controller-id": "B",
                    "status": "Operational",
                    "serial-number": "SN-CTRL-B",
                    "fw-version": self.firmware,
                    "hw-version": "HW-B",
                },
            ]
        if command == "enclosures":
            return {}, [
                {
                    "enclosure-id": "0A",
                    "model": f"HPE MSA {self.generation}",
                    "serial-number": "ENC-A",
                    "health": "OK",
                    "status": "Operational",
                },
                {
                    "enclosure-id": "0B",
                    "model": "HPE MSA D2700",
                    "serial-number": "ENC-B",
                    "health": "Warning",
                    "status": "Operational",
                },
            ]
        if command == "pools":
            return {}, [
                {
                    "name": "A",
                    "serial-number": "POOL-A",
                    "total-size": "5.4TB",
                    "available-size": "2.1TB",
                    "health": "OK",
                    "status": "Online",
                    "disks": "12",
                    "volumes": "2",
                },
                {
                    "name": "B",
                    "serial-number": "POOL-B",
                    "total-size": "1.8TB",
                    "available-size": "200GB",
                    "health": "Degraded",
                    "status": "Degraded",
                    "disks": "6",
                    "volumes": "1",
                },
            ]
        if command == "volumes":
            return {}, [
                {
                    "name": "VOL1",
                    "pool": "A",
                    "size": "1.0TB",
                    "health": "OK",
                    "status": "Available",
                },
                {
                    "name": "VOL2",
                    "pool": "A",
                    "size": "500GB",
                    "health": "Degraded",
                    "status": "Degraded",
                },
            ]
        if command == "disks":
            return {}, [
                {
                    "id": "0.1",
                    "enclosure": "0A",
                    "slot": "1",
                    "model": "ST1000",
                    "serial-number": "DISK1",
                    "size": "1.0TB",
                    "usage": "Member",
                    "health": "OK",
                    "status": "Operational",
                },
                {
                    "id": "0.2",
                    "enclosure": "0A",
                    "slot": "2",
                    "model": "ST1000",
                    "serial-number": "DISK2",
                    "size": "1.0TB",
                    "usage": "Failed",
                    "health": "Failed",
                    "status": "Failed",
                },
                {
                    "id": "0.3",
                    "enclosure": "0A",
                    "slot": "3",
                    "model": "ST1000",
                    "serial-number": "DISK3",
                    "size": "1.0TB",
                    "usage": "Member",
                    "health": "Degraded",
                    "status": "Degraded",
                },
            ]
        return {}, []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(
            {
                "method": request.method,
                "path": request.url.path,
                "headers": dict(request.headers),
            }
        )
        if self.raise_connect_error:
            raise httpx.ConnectError("certificate verify failed", request=request)
        if self.raise_timeout:
            raise httpx.ReadTimeout("timeout", request=request)
        path = request.url.path
        if path == "/api/login/exit":
            return httpx.Response(200, text=_xml({}))
        if path == "/api/login":
            auth = request.headers.get("authorization", "")
            if (
                self.bad_auth
                or self.login_mode != "basic"
                or not auth.startswith("Basic ")
            ):
                return httpx.Response(401, text="unauthorized")
            self.issued += 1
            self.current_key = f"{self.base_key}-{self.issued}"
            return httpx.Response(200, text=self._login_xml())
        if path.startswith("/api/login/"):
            digest = path.rsplit("/", 1)[-1]
            credentials = b"monitor_secret"
            expected = (
                hashlib.sha256(credentials).hexdigest()
                if self.login_mode == "sha256"
                else hashlib.md5(credentials).hexdigest()  # noqa: S324
            )
            if self.bad_auth or self.login_mode == "basic" or digest != expected:
                return httpx.Response(401, text="unauthorized")
            self.issued += 1
            self.current_key = f"{self.base_key}-{self.issued}"
            return httpx.Response(200, text=self._login_xml())
        if path.startswith("/api/show/"):
            command = path.rsplit("/", 1)[-1]
            if not command.isalpha():
                self.write_commands.append(command)
                return httpx.Response(400, text="write not allowed")
            if self.stale_once:
                self.stale_once = False
                self.current_key = "expired"
                return httpx.Response(401, text="session expired")
            if request.headers.get("sessionkey") != self.current_key:
                return httpx.Response(401, text="session expired")
            if request.headers.get("datatype") != "ipa":
                return httpx.Response(400, text="dataType required")
            if self.fail_command == command:
                return httpx.Response(500, text="MSA internal error")
            if self.bad_xml_command == command:
                return httpx.Response(200, text="not-xml")
            if self.oversize_command == command:
                return httpx.Response(200, text="x" * 2_000_001)
            props, rows = self._show_rows(command)
            return httpx.Response(200, text=_xml(props, rows))
        return httpx.Response(404, text="not found")


def _driver(msa: FakeMsa) -> HpeMsaDriver:
    return HpeMsaDriver(transport=httpx.MockTransport(msa.handler))


def test_msa_capabilities_are_read_only_and_platform_scoped():
    from app.capabilities import registry as capabilities

    msa = HpeMsaDriver()
    assert msa.supported_capabilities() == {
        "device.get_facts",
        "storage.get_health",
        "storage.list_pools",
        "storage.list_volumes",
        "storage.list_disks",
    }
    for name in msa.supported_capabilities():
        capability = capabilities.get(name)
        assert "msa" in capability.supported_platforms, name
        assert capability.access == "read"
        assert capability.operation_type == "observe"
        assert capability.approval_required is False
    with pytest.raises(NetcomplyError) as exc:
        capabilities.get("storage.create_volume")
    assert exc.value.code == ErrorCode.UNKNOWN_CAPABILITY
    for forbidden in ("create_volume", "delete_volume", "fail_disk", "restart_controller"):
        assert not hasattr(msa, forbidden)


@pytest.mark.parametrize(
    "login_mode,generation",
    [
        ("basic", "2040"),
        ("sha256", "2050"),
        ("md5", "2060"),
    ],
)
async def test_msa_login_and_facts_across_generations(login_mode, generation):
    msa = FakeMsa(login_mode=login_mode, generation=generation)
    driver = _driver(msa)
    await driver.open(_target(), _secret())
    try:
        facts = await driver.get_facts()
        assert facts.hostname == "MSA-LAB-01"
        assert facts.vendor == "hpe"
        assert facts.platform == "msa"
        assert facts.model == f"HPE MSA {generation} SAN"
        assert facts.serial_number == "2M12345678"
        assert facts.os_version == msa.firmware
    finally:
        await driver.close()
    login_requests = [r for r in msa.requests if r["path"].startswith("/api/login")]
    assert login_requests
    if login_mode == "basic":
        assert login_requests[0]["path"] == "/api/login"
        assert login_requests[0]["headers"]["authorization"].startswith("Basic ")
    else:
        digest = hashlib.new(login_mode, b"monitor_secret").hexdigest()
        assert any(r["path"] == f"/api/login/{digest}" for r in login_requests)
        hash_requests = [r for r in login_requests if r["path"] != "/api/login"]
        assert hash_requests
        assert all("authorization" not in r["headers"] for r in hash_requests)


async def test_msa_reads_health_pools_volumes_and_disks():
    msa = FakeMsa()
    driver = _driver(msa)
    await driver.open(_target(), _secret())
    try:
        pools = await driver.list_pools()
        assert [pool.name for pool in pools] == ["A", "B"]
        assert pools[0].total_capacity == "5.4TB"
        assert pools[0].available_capacity == "2.1TB"
        assert pools[0].disk_count == 12
        assert pools[0].volume_count == 2
        assert len(pools) == 2

        volumes = await driver.list_volumes()
        assert [volume.name for volume in volumes] == ["VOL1", "VOL2"]
        assert volumes[0].pool == "A"
        assert volumes[0].size == "1.0TB"
        assert volumes[1].health == "Degraded"

        disks = await driver.list_disks()
        assert [disk.id for disk in disks] == ["0.1", "0.2", "0.3"]
        assert disks[0].enclosure == "0A"
        assert disks[0].slot == "1"
        assert disks[1].health == "Failed"

        health = await driver.get_health()
        assert health.system_name == "msa-lab"
        assert health.health == "OK"
        assert health.model == "HPE MSA 2050 SAN"
        assert health.serial_number == "2M12345678"
        assert health.enclosure_count == 2
        assert [c["controller_id"] for c in health.controllers] == ["A", "B"]
        assert health.controllers[0]["firmware_version"] == "GL225P001"
        assert health.enclosures[1]["health"] == "Warning"
        assert health.pools_total == 2
        assert health.pools_degraded == 1
        assert health.pools[0]["name"] == "A"
        assert health.volumes_total == 2
        assert health.volumes_degraded == 1
        assert health.disks_total == 3
        assert health.disks_failed == 1
        assert health.disks_degraded == 1
    finally:
        await driver.close()


async def test_msa_only_sends_get_requests_to_allowlisted_paths():
    msa = FakeMsa()
    driver = _driver(msa)
    await driver.open(_target(), _secret())
    try:
        await driver.get_facts()
        await driver.get_health()
        await driver.list_pools()
        await driver.list_volumes()
        await driver.list_disks()
    finally:
        await driver.close()
    assert msa.write_commands == []
    for request in msa.requests:
        assert request["method"] == "GET"
        path = request["path"]
        allowed = path in {"/api/login", "/api/login/exit"} or (
            path.startswith("/api/login/")
            and len(path.rsplit("/", 1)[-1]) in {32, 64}
        )
        allowed = allowed or path.startswith("/api/show/")
        assert allowed, path
        if path.startswith("/api/show/"):
            assert path.rsplit("/", 1)[-1] in {
                "system",
                "controllers",
                "enclosures",
                "pools",
                "volumes",
                "disks",
            }


async def test_msa_rejects_show_commands_outside_allowlist():
    msa = FakeMsa()
    driver = _driver(msa)
    await driver.open(_target(), _secret())
    try:
        before = len(msa.requests)
        with pytest.raises(NetcomplyError) as exc:
            await driver._show("set volume foo")
        assert exc.value.code == ErrorCode.COMMAND_REJECTED
        assert len(msa.requests) == before
        assert msa.write_commands == []
    finally:
        await driver.close()


async def test_msa_relogin_once_when_session_key_expires():
    msa = FakeMsa(login_mode="sha256")
    msa.stale_once = True
    driver = _driver(msa)
    await driver.open(_target(), _secret())
    try:
        pools = await driver.list_pools()
        assert [pool.name for pool in pools] == ["A", "B"]
        digest = hashlib.sha256(b"monitor_secret").hexdigest()
        hash_requests = [
            r for r in msa.requests if r["path"] == f"/api/login/{digest}"
        ]
        assert len(hash_requests) == 2  # open login + one re-login after expiry
    finally:
        await driver.close()


async def test_msa_timeout_maps_to_command_timeout():
    msa = FakeMsa()
    msa.raise_timeout = True
    driver = _driver(msa)
    with pytest.raises(CommandTimeoutError):
        await driver.open(_target(), _secret())


async def test_msa_tls_failure_maps_to_device_unreachable():
    msa = FakeMsa()
    msa.raise_connect_error = True
    driver = _driver(msa)
    with pytest.raises(DeviceUnreachableError, match="TLS certificate verification failed"):
        await driver.open(_target(), _secret())


async def test_msa_auth_failure_raises_authentication_failed():
    msa = FakeMsa()
    msa.bad_auth = True
    driver = _driver(msa)
    with pytest.raises(AuthenticationFailedError):
        await driver.open(_target(), _secret())


async def test_msa_missing_username_fails_before_connecting():
    msa = FakeMsa()
    driver = _driver(msa)
    with pytest.raises(AuthenticationFailedError):
        await driver.open(_target(), _secret(username=""))
    assert msa.requests == []


async def test_msa_non_xml_response_is_parsing_failed():
    msa = FakeMsa()
    msa.bad_xml_command = "pools"
    driver = _driver(msa)
    await driver.open(_target(), _secret())
    try:
        with pytest.raises(ParsingFailedError):
            await driver.list_pools()
    finally:
        await driver.close()


async def test_msa_empty_system_response_is_parsing_failed():
    msa = FakeMsa()
    msa.empty_system = True
    driver = _driver(msa)
    await driver.open(_target(), _secret())
    try:
        with pytest.raises(ParsingFailedError):
            await driver.get_facts()
        with pytest.raises(ParsingFailedError):
            await driver.get_health()
    finally:
        await driver.close()


async def test_msa_oversized_response_is_parsing_failed():
    msa = FakeMsa()
    msa.oversize_command = "system"
    driver = _driver(msa)
    await driver.open(_target(), _secret())
    try:
        with pytest.raises(ParsingFailedError, match="size limit"):
            await driver.get_facts()
    finally:
        await driver.close()


async def test_msa_http_error_is_command_rejected():
    msa = FakeMsa()
    msa.fail_command = "volumes"
    driver = _driver(msa)
    await driver.open(_target(), _secret())
    try:
        with pytest.raises(NetcomplyError) as exc:
            await driver.list_volumes()
        assert exc.value.code == ErrorCode.COMMAND_REJECTED
        assert "HTTP 500" in exc.value.message
    finally:
        await driver.close()
