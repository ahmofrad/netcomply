"""FTD driver tests over the FMC REST API (httpx.MockTransport fixtures).

Response shapes follow the Cisco FMC REST API Quick Start Guide and token
guide. No live FMC/FTD was used.
"""

# ruff: noqa: S501, S106, S107 - mock transport, fake credentials, TLS test flags

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.core.errors import (
    AuthenticationFailedError,
    CommandTimeoutError,
    ErrorCode,
    NetcomplyError,
    ValidationFailedError,
)
from app.devices.base.driver import ConnectionTarget
from app.devices.cisco_ftd.driver import FtdFmcDriver

pytestmark = pytest.mark.integration

_DOMAIN = "e276abec-e0f2-11e3-8169-6d9ed49b625f"
_DEVICE_ID = "2f4931ca-c988-11f1-badf-b9aded0dd919"
_BASE = f"/api/fmc_config/v1/domain/{_DOMAIN}"


def _secret(username: str = "api-user", password: str = "secret") -> SimpleNamespace:
    return SimpleNamespace(username=username, password=password, enable_secret=None)


def _target(hostname: str = "HQ-FTD-01", host: str = "172.31.250.200") -> ConnectionTarget:
    return ConnectionTarget(
        host=host, port=443, platform="ftd", device_id="dev-1", hostname=hostname
    )


def _device_record(**overrides: Any) -> dict[str, Any]:
    record = {
        "id": _DEVICE_ID,
        "type": "Device",
        "name": "HQ-FTD-01",
        "hostName": "HQ-FTD-01",
        "managementIp": "172.31.250.200",
        "model": "Cisco Secure Firewall 3110 Threat Defense",
        "serialNumber": "JAD24500ABC",
        "softwareVersion": "7.4.2",
    }
    record.update(overrides)
    return record


def _interfaces() -> list[dict[str, Any]]:
    return [
        {
            "id": "iface-1",
            "type": "PhysicalInterface",
            "name": "GigabitEthernet0/0",
            "ifname": "Outside",
            "description": "WAN uplink",
            "enabled": True,
            "mode": "ROUTED",
            "managementOnly": False,
        },
        {
            "id": "iface-2",
            "type": "PhysicalInterface",
            "name": "GigabitEthernet0/1",
            "ifname": "Inside",
            "description": "",
            "enabled": True,
            "mode": "NONE",
            "managementOnly": False,
        },
        {
            "id": "iface-3",
            "type": "PhysicalInterface",
            "name": "Management1/1",
            "ifname": "management",
            "enabled": True,
            "mode": "NONE",
            "managementOnly": True,
        },
    ]


class FakeFmc:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.device = _device_record()
        self.interfaces = _interfaces()
        self.task_statuses = ["InProgress", "Deployed"]
        self.deploy_version = "1792544083454"
        self.deployable = True
        self.unauthorized_once = False

    def transport(self) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            body = None
            if request.content:
                try:
                    body = json.loads(request.content)
                except ValueError:
                    body = request.content.decode("utf-8", errors="replace")
            entry = {
                "method": request.method,
                "path": request.url.path,
                "params": dict(request.url.params),
                "headers": dict(request.headers),
                "body": body,
            }
            self.requests.append(entry)
            path = request.url.path
            if path == "/api/fmc_platform/v1/auth/generatetoken":
                if not request.headers.get("authorization", "").startswith("Basic "):
                    return httpx.Response(401)
                return httpx.Response(
                    204,
                    headers={
                        "X-auth-access-token": "access-1",
                        "X-auth-refresh-token": "refresh-1",
                        "DOMAIN_UUID": _DOMAIN,
                    },
                )
            if path == "/api/fmc_platform/v1/auth/refreshtoken":
                return httpx.Response(
                    204,
                    headers={
                        "X-auth-access-token": "access-2",
                        "X-auth-refresh-token": "refresh-2",
                        "DOMAIN_UUID": _DOMAIN,
                    },
                )
            if self.unauthorized_once and request.method == "GET":
                self.unauthorized_once = False
                return httpx.Response(401, json={"error": {"message": "Access token invalid"}})
            if path == f"{_BASE}/devices/devicerecords":
                filter_value = request.url.params.get("filter")
                if filter_value and self.device:
                    hostname = filter_value.split(":", 1)[1] if ":" in filter_value else ""
                    keys = ("hostName", "name")
                    key = filter_value.split(":", 1)[0]
                    matches = (
                        [self.device]
                        if key in keys
                        and str(self.device.get(key, "")).casefold() == hostname.casefold()
                        else []
                    )
                    return httpx.Response(200, json={"items": matches})
                return httpx.Response(
                    200,
                    json={"items": [self.device] if self.device else []},
                )
            if path == f"{_BASE}/devices/devicerecords/{_DEVICE_ID}/physicalinterfaces":
                if request.method == "GET":
                    return httpx.Response(200, json={"items": self.interfaces})
            if path.startswith(f"{_BASE}/devices/devicerecords/{_DEVICE_ID}/physicalinterfaces/"):
                if request.method == "PUT":
                    iface_id = path.rsplit("/", 1)[-1]
                    for row in self.interfaces:
                        if row["id"] == iface_id:
                            row.update(body or {})
                            return httpx.Response(200, json=row)
                    return httpx.Response(404, json={"error": {"message": "missing"}})
            if path == f"{_BASE}/deployment/deployabledevices":
                items = (
                    [{"device": {"id": _DEVICE_ID}, "version": self.deploy_version}]
                    if self.deployable
                    else []
                )
                return httpx.Response(200, json={"items": items})
            if path == f"{_BASE}/deployment/deploymentrequests":
                return httpx.Response(202, json={"metadata": {"task": {"id": "task-42"}}})
            if path.startswith(f"{_BASE}/job/taskstatuses/"):
                status = (
                    self.task_statuses.pop(0)
                    if len(self.task_statuses) > 1
                    else self.task_statuses[0]
                )
                payload: dict[str, Any] = {"id": "task-42", "status": status}
                if status == "Failed":
                    payload["message"] = "Deployment failed: device communications failure"
                return httpx.Response(200, json=payload)
            return httpx.Response(404, json={"error": {"message": "not found"}})

        return httpx.MockTransport(handler)


def _driver(fmc: FakeFmc, *, base_url: str = "https://fmc.example.test") -> FtdFmcDriver:
    calls: list[float] = []

    async def no_sleep(_seconds: float) -> None:
        calls.append(_seconds)

    return FtdFmcDriver(transport=fmc.transport(), base_url=base_url, sleep=no_sleep)


async def test_ftd_reads_facts_and_interfaces():
    fmc = FakeFmc()
    driver = _driver(fmc)
    await driver.open(_target(), _secret())
    try:
        facts = await driver.get_facts()
        assert facts.model_dump() == {
            "hostname": "HQ-FTD-01",
            "vendor": "cisco",
            "platform": "ftd",
            "model": "Cisco Secure Firewall 3110 Threat Defense",
            "serial_number": "JAD24500ABC",
            "os_version": "7.4.2",
            "architecture": None,
            "uptime_seconds": None,
            "device_name": None,
            "mac_address": None,
            "hardware_version": None,
        }
        interfaces = await driver.list_interfaces()
        by_name = {i.name: i for i in interfaces}
        assert set(by_name) == {
            "GigabitEthernet0/0",
            "GigabitEthernet0/1",
            "Management1/1",
        }
        ge0 = by_name["GigabitEthernet0/0"]
        assert ge0.description == "WAN uplink"
        assert ge0.admin_status == "up"
        assert ge0.oper_status == "unknown"
        assert ge0.mode == "routed"
        assert ge0.is_uplink is False
        assert by_name["Management1/1"].is_uplink is True

        by_logical = await driver.get_interface("inside")
        assert by_logical is not None and by_logical.name == "GigabitEthernet0/1"
        assert await driver.get_interface("GigabitEthernet9/9") is None
        filtered = await driver.list_interfaces({"name_pattern": "manage"})
        assert [i.name for i in filtered] == ["Management1/1"]
    finally:
        await driver.close()

    token_call = next(r for r in fmc.requests if r["path"].endswith("/auth/generatetoken"))
    assert token_call["headers"]["authorization"].startswith("Basic ")
    assert "secret" not in json.dumps(token_call)


async def test_ftd_matches_management_ip_when_hostname_differs():
    fmc = FakeFmc()
    fmc.device = _device_record(hostName="HQ-FTD-01.corp", name="HQ-FTD-01.corp")
    driver = _driver(fmc)
    await driver.open(_target(hostname="HQ-FTD-01", host="172.31.250.200"), _secret())
    try:
        facts = await driver.get_facts()
        assert facts.hostname == "HQ-FTD-01.corp"
    finally:
        await driver.close()


async def test_ftd_shutdown_interface_updates_and_deploys():
    fmc = FakeFmc()
    driver = _driver(fmc)
    await driver.open(_target(), _secret())
    try:
        await driver.shutdown_interface("GigabitEthernet0/1")
        iface = await driver.get_interface("GigabitEthernet0/1")
        assert iface is not None and iface.admin_status == "down"
    finally:
        await driver.close()

    put = next(r for r in fmc.requests if r["method"] == "PUT")
    assert put["path"].endswith("/physicalinterfaces/iface-2")
    assert put["body"]["enabled"] is False
    # The full FMC object is sent back with unchanged fields preserved.
    assert put["body"]["id"] == "iface-2"
    assert put["body"]["ifname"] == "Inside"
    deploy = next(r for r in fmc.requests if r["path"].endswith("/deployment/deploymentrequests"))
    assert deploy["body"] == {
        "type": "DeploymentRequest",
        "version": "1792544083454",
        "deviceList": [_DEVICE_ID],
        "forceDeploy": False,
        "ignoreWarning": False,
        "deploymentNote": "Netcomply interface change",
    }
    statuses = [r for r in fmc.requests if "/job/taskstatuses/task-42" in r["path"]]
    assert len(statuses) == 2


async def test_ftd_enable_and_set_description():
    fmc = FakeFmc()
    driver = _driver(fmc)
    await driver.open(_target(), _secret())
    try:
        await driver.set_interface_description("GigabitEthernet0/1", "Lab port")
        await driver.no_shutdown_interface("GigabitEthernet0/1")
        iface = await driver.get_interface("GigabitEthernet0/1")
        assert iface is not None
        assert iface.description == "Lab port"
        assert iface.admin_status == "up"
    finally:
        await driver.close()
    puts = [r for r in fmc.requests if r["method"] == "PUT"]
    assert puts[0]["body"]["description"] == "Lab port"
    assert puts[1]["body"]["enabled"] is True


async def test_ftd_deploy_failure_raises_comm_rejected():
    fmc = FakeFmc()
    fmc.task_statuses = ["Failed"]
    driver = _driver(fmc)
    await driver.open(_target(), _secret())
    try:
        with pytest.raises(NetcomplyError) as exc:
            await driver.shutdown_interface("GigabitEthernet0/1")
        assert exc.value.code == ErrorCode.COMMAND_REJECTED
        assert "deployment failed" in exc.value.message.lower()
    finally:
        await driver.close()


async def test_ftd_missing_pending_deployment_is_an_error():
    fmc = FakeFmc()
    fmc.deployable = False
    driver = _driver(fmc)
    await driver.open(_target(), _secret())
    try:
        with pytest.raises(NetcomplyError) as exc:
            await driver.set_interface_description("GigabitEthernet0/1", "x")
        assert exc.value.code == ErrorCode.COMMAND_REJECTED
        assert "no pending deployment" in exc.value.message.lower()
    finally:
        await driver.close()


async def test_ftd_deploy_timeout(monkeypatch):
    from app.core.config import get_settings

    fmc = FakeFmc()
    fmc.task_statuses = ["InProgress"]
    monkeypatch.setenv("NETCOMPLY_FTD_FMC_DEPLOY_TIMEOUT_SECONDS", "0")
    get_settings.cache_clear()
    driver = _driver(fmc)
    try:
        await driver.open(_target(), _secret())
        with pytest.raises(CommandTimeoutError):
            await driver.set_interface_description("GigabitEthernet0/1", "slow")
    finally:
        await driver.close()
        monkeypatch.delenv("NETCOMPLY_FTD_FMC_DEPLOY_TIMEOUT_SECONDS", raising=False)
        get_settings.cache_clear()


async def test_ftd_refreshes_token_once_on_401():
    fmc = FakeFmc()
    fmc.unauthorized_once = True
    driver = _driver(fmc)
    await driver.open(_target(), _secret())
    try:
        await driver.list_interfaces()
    finally:
        await driver.close()

    refresh = next(r for r in fmc.requests if r["path"].endswith("/auth/refreshtoken"))
    assert refresh["headers"]["x-auth-access-token"] == "access-1"
    assert refresh["headers"]["x-auth-refresh-token"] == "refresh-1"
    after = [
        r
        for r in fmc.requests
        if r["path"].endswith("/physicalinterfaces")
        and r["headers"]["x-auth-access-token"] == "access-2"
    ]
    assert after, "retried request must use the refreshed access token"


async def test_ftd_requires_https_fmc_url():
    driver = FtdFmcDriver(base_url="http://fmc.example.test")
    with pytest.raises(ValidationFailedError, match="https://"):
        await driver.open(_target(), _secret())


async def test_ftd_missing_fmc_url_setting_fails_cleanly(monkeypatch):
    from app.core.config import get_settings

    monkeypatch.delenv("NETCOMPLY_FTD_FMC_URL", raising=False)
    get_settings.cache_clear()
    try:
        driver = FtdFmcDriver(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
        with pytest.raises(ValidationFailedError, match="NETCOMPLY_FTD_FMC_URL"):
            await driver.open(_target(), _secret())
    finally:
        get_settings.cache_clear()


async def test_ftd_auth_failure_raises_authentication_error():
    transport = httpx.MockTransport(lambda r: httpx.Response(401))
    driver = FtdFmcDriver(transport=transport, base_url="https://fmc.example.test")
    with pytest.raises(AuthenticationFailedError):
        await driver.open(_target(), _secret())


async def test_ftd_filter_rejection_falls_back_to_full_scan():
    fmc = FakeFmc()

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/auth/generatetoken"):
            return httpx.Response(
                204,
                headers={
                    "X-auth-access-token": "a",
                    "X-auth-refresh-token": "r",
                    "DOMAIN_UUID": _DOMAIN,
                },
            )
        if path.endswith("/devices/devicerecords"):
            if "filter" in request.url.params:
                return httpx.Response(400, json={"error": {"message": "unknown filter"}})
            return httpx.Response(200, json={"items": [fmc.device]})
        return httpx.Response(404)

    driver = FtdFmcDriver(
        transport=httpx.MockTransport(handler),
        base_url="https://fmc.example.test",
    )
    await driver.open(_target(), _secret())
    try:
        facts = await driver.get_facts()
        assert facts.hostname == "HQ-FTD-01"
    finally:
        await driver.close()


async def test_ftd_rejects_device_missing_from_fmc_and_ambiguous_records():
    fmc = FakeFmc()
    fmc.device = None
    driver = _driver(fmc)
    with pytest.raises(ValidationFailedError, match="not found in FMC"):
        await driver.open(_target(), _secret())

    def duplicate_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/auth/generatetoken"):
            return httpx.Response(
                204,
                headers={
                    "X-auth-access-token": "a",
                    "X-auth-refresh-token": "r",
                    "DOMAIN_UUID": _DOMAIN,
                },
            )
        if path.endswith("/devices/devicerecords"):
            return httpx.Response(
                200, json={"items": [_device_record(), _device_record(id="second")]}
            )
        return httpx.Response(404)

    driver = FtdFmcDriver(
        transport=httpx.MockTransport(duplicate_handler),
        base_url="https://fmc.example.test",
    )
    with pytest.raises(NetcomplyError) as exc:
        await driver.open(_target(), _secret())
    assert exc.value.code == ErrorCode.PARSING_FAILED


def test_ftd_and_fmc_drivers_registered():
    from app.devices import registry
    from app.devices.cisco_fmc.driver import FmcDriver
    from app.devices.cisco_ftd.ssh_driver import FtdSshDriver

    ftd_https = SimpleNamespace(vendor="cisco", platform="ftd", transport_type="https")
    assert isinstance(registry.create(ftd_https), FtdFmcDriver)
    ftd_ssh = SimpleNamespace(vendor="cisco", platform="ftd", transport_type="ssh")
    assert isinstance(registry.create(ftd_ssh), FtdSshDriver)
    fmc_https = SimpleNamespace(vendor="cisco", platform="fmc", transport_type="https")
    assert isinstance(registry.create(fmc_https), FmcDriver)


async def test_ftd_ssh_driver_reads_facts_interfaces_and_show():
    from unittest.mock import AsyncMock

    from app.devices.cisco_ftd.ssh_driver import FtdSshDriver

    conn = SimpleNamespace()
    async def _send(cmd: str):
        if cmd == "show version":
            return SimpleNamespace(
                failed=False,
                result=(
                    "Cisco Firepower Threat Defense for 3100 Series, Version 7.6.6\n"
                    "Model: Cisco Secure Firewall 3110 Threat Defense\n"
                    "Serial Number: FJC291313BA\n"
                    "Host: Afra-FTD-01\n"
                ),
            )
        if cmd == "show interface ip brief":
            return SimpleNamespace(
                failed=False,
                result=(
                    "Interface IP-Address OK? Method Status Protocol\n"
                    "Ethernet1/1 192.168.19.2 YES manual up up\n"
                    "Ethernet1/2 unassigned YES unset administratively down down\n"
                ),
            )
        return SimpleNamespace(failed=False, result="show network ok")

    conn.send_command = AsyncMock(side_effect=_send)
    driver = FtdSshDriver(conn=conn)
    await driver.open(
        ConnectionTarget(
            host="192.168.19.2", port=22, platform="ftd", device_id="dev-1", hostname="Afra-FTD-01"
        ),
        _secret(),
    )
    facts = await driver.get_facts()
    assert facts.platform == "ftd"
    assert facts.model == "Cisco Secure Firewall 3110 Threat Defense"
    assert facts.serial_number == "FJC291313BA"
    assert facts.os_version == "7.6.6"
    ifaces = await driver.list_interfaces()
    assert [i.name for i in ifaces] == ["Ethernet1/1", "Ethernet1/2"]
    assert ifaces[0].admin_status == "up"
    assert ifaces[1].admin_status == "down"
    assert await driver.run_show("show network") == "show network ok"


async def test_fmc_driver_reads_facts_and_managed_devices():
    from app.devices.cisco_fmc.driver import FmcDriver

    fmc = FakeFmc()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/fmc_platform/v1/info/serverversion":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "serverVersion": "7.6.6 (build 90)",
                            "platform": "Cisco Secure Firewall Management Center VM",
                            "hostName": "Cisco-FMC",
                        }
                    ]
                },
            )
        return fmc.transport().handle_request(request)

    driver = FmcDriver(
        transport=httpx.MockTransport(handler),
        base_url="https://192.168.16.143:443",
    )
    await driver.open(
        ConnectionTarget(
            host="192.168.16.143",
            port=443,
            platform="fmc",
            device_id="fmc-1",
            hostname="Cisco-FMC",
        ),
        _secret(),
    )
    facts = await driver.get_facts()
    assert facts.platform == "fmc"
    assert facts.hostname == "Cisco-FMC"
    assert facts.os_version == "7.6.6 (build 90)"
    managed = await driver.list_managed_devices()
    assert len(managed) == 1
    assert managed[0]["hostname"] == "HQ-FTD-01"


async def test_fmc_tls_verification_error_surfaces_clearly():
    from app.devices.cisco_fmc.driver import FmcDriver

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(
            "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: self-signed certificate"
        )

    driver = FmcDriver(
        transport=httpx.MockTransport(handler),
        base_url="https://192.168.16.143:443",
    )
    with pytest.raises(NetcomplyError) as exc:
        await driver.open(
            ConnectionTarget(
                host="192.168.16.143",
                port=443,
                platform="fmc",
                device_id="fmc-1",
                hostname="Cisco-FMC",
            ),
            _secret(),
        )
    assert exc.value.code == ErrorCode.DEVICE_UNREACHABLE
    assert "TLS certificate verification failed" in exc.value.message
