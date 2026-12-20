"""HPE ProLiant iLO Redfish driver tests (httpx.MockTransport fixtures).

Response shapes follow the HPE iLO 5 Redfish API reference (ComputerSystem,
Manager, Chassis Power/Thermal, EthernetInterface, ComputerSystem.Reset).
No live iLO was used.
"""

# ruff: noqa: S106, S107 - mock transport, fake credentials

from __future__ import annotations

import json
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
from app.devices.hpe_ilo.driver import HpeIloDriver

pytestmark = pytest.mark.integration


def _secret(username: str = "ilo-user", password: str = "secret") -> SimpleNamespace:
    return SimpleNamespace(username=username, password=password, enable_secret=None)


def _target(hostname: str = "SRV-DL380-01", host: str = "10.30.0.10") -> ConnectionTarget:
    return ConnectionTarget(
        host=host, port=443, platform="ilo", device_id="srv-1", hostname=hostname
    )


class FakeIlo:
    def __init__(self, *, system_path: str = "/redfish/v1/Systems/1/") -> None:
        self.system_path = system_path
        self.power_state = "On"
        self.pending_state: str | None = None
        self.requests: list[dict[str, Any]] = []
        self.resets: list[str] = []
        self.bad_auth = False
        self.fail_path: str | None = None
        self.bad_json_path: str | None = None
        self.raise_connect_error = False
        self.ignore_reset = False
        self.systems_collection: list[dict[str, str]] | None = None
        self.ethernet = [
            {
                "Id": "1",
                "Name": "HPE Ethernet 1Gb 4-port 331i Adapter",
                "Description": "NIC Port 1",
                "InterfaceEnabled": True,
                "LinkStatus": "LinkUp",
                "SpeedMbps": 1000,
                "Status": {"State": "Enabled", "Health": "OK"},
            },
            {
                "Id": "2",
                "Name": "HPE Ethernet 1Gb 4-port 331i Adapter",
                "Description": "NIC Port 2",
                "InterfaceEnabled": False,
                "LinkStatus": "NoLink",
                "SpeedMbps": None,
                "Status": {"State": "Disabled", "Health": "Warning"},
            },
        ]

    def _system_payload(self) -> dict[str, Any]:
        return {
            "@odata.id": self.system_path,
            "Id": "1",
            "Manufacturer": "HPE",
            "Model": "ProLiant DL380 Gen10",
            "SerialNumber": "CZJ1234567",
            "PowerState": self.power_state,
            "BiosVersion": "U30 v2.80",
            "Status": {"Health": "OK", "State": "Enabled"},
            "MemorySummary": {"Status": {"HealthRollup": "OK"}},
            "ProcessorSummary": {"Status": {"HealthRollup": "Warning"}},
            "Actions": {
                "#ComputerSystem.Reset": {
                    "target": f"{self.system_path}Actions/ComputerSystem.Reset"
                }
            },
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = None
        if request.content:
            try:
                body = json.loads(request.content)
            except ValueError:
                body = None
        self.requests.append(
            {
                "method": request.method,
                "path": request.url.path,
                "headers": dict(request.headers),
                "body": body,
            }
        )
        if self.raise_connect_error:
            raise httpx.ConnectError("certificate verify failed", request=request)
        auth = request.headers.get("authorization", "")
        if self.bad_auth or not auth.startswith("Basic "):
            return httpx.Response(401, json={"error": {"message": "Unauthorized"}})
        path = request.url.path
        if self.fail_path == path:
            return httpx.Response(500, json={"error": {"message": "iLO internal error"}})
        if self.bad_json_path == path:
            return httpx.Response(200, text="not-json")
        if path == "/redfish/v1/Systems/":
            members = self.systems_collection or [{"@odata.id": self.system_path}]
            return httpx.Response(200, json={"Members": members})
        if path == self.system_path:
            if self.pending_state is not None:
                current = self.pending_state
                self.power_state = "Off" if current == "PoweringOff" else "On"
                self.pending_state = None
                payload = self._system_payload()
                payload["PowerState"] = current
                return httpx.Response(200, json=payload)
            return httpx.Response(200, json=self._system_payload())
        reset_path = f"{self.system_path}Actions/ComputerSystem.Reset"
        if path == reset_path and request.method == "POST":
            reset_type = (body or {}).get("ResetType", "")
            self.resets.append(reset_type)
            if not self.ignore_reset:
                if reset_type == "GracefulShutdown":
                    self.pending_state = "PoweringOff"
                    self.power_state = "PoweringOff"
                elif reset_type == "On":
                    self.pending_state = "PoweringOn"
                    self.power_state = "PoweringOn"
            return httpx.Response(204)
        if path == "/redfish/v1/Managers/1/":
            return httpx.Response(
                200,
                json={
                    "Id": "1",
                    "FirmwareVersion": "2.78",
                    "Status": {"Health": "OK"},
                },
            )
        if path == "/redfish/v1/Chassis/1/":
            return httpx.Response(200, json={"Id": "1", "Model": "ProLiant DL380 Gen10"})
        if path == "/redfish/v1/Chassis/1/Power/":
            return httpx.Response(
                200,
                json={
                    "PowerControl": [{"PowerConsumedWatts": 215.5}],
                    "PowerSupplies": [
                        {
                            "Name": "PS1",
                            "Status": {"Health": "OK", "State": "Enabled"},
                            "PowerOutputWatts": 120.0,
                        },
                        {
                            "Name": "PS2",
                            "Status": {"Health": "Warning", "State": "Enabled"},
                            "PowerOutputWatts": 95.5,
                        },
                    ],
                },
            )
        if path == "/redfish/v1/Chassis/1/Thermal/":
            return httpx.Response(
                200,
                json={
                    "Temperatures": [
                        {
                            "Name": "01-Inlet Ambient",
                            "ReadingCelsius": 24,
                            "Status": {"Health": "OK", "State": "Enabled"},
                        }
                    ]
                },
            )
        if path == f"{self.system_path}EthernetInterfaces/":
            return httpx.Response(
                200,
                json={
                    "Members": [
                        {"@odata.id": f"{self.system_path}EthernetInterfaces/{row['Id']}/"}
                        for row in self.ethernet
                    ]
                },
            )
        if path.startswith(f"{self.system_path}EthernetInterfaces/"):
            iface_id = path.rstrip("/").rsplit("/", 1)[-1]
            for row in self.ethernet:
                if row["Id"] == iface_id:
                    return httpx.Response(200, json=row)
            return httpx.Response(404)
        return httpx.Response(404, json={"error": {"message": "not found"}})


def _driver(ilo: FakeIlo, **overrides: Any) -> HpeIloDriver:
    async def no_sleep(_seconds: float) -> None:
        return None

    return HpeIloDriver(
        transport=httpx.MockTransport(ilo.handler),
        sleep=no_sleep,
        power_timeout_seconds=overrides.get("power_timeout_seconds", 5),
        power_poll_seconds=overrides.get("power_poll_seconds", 1),
    )


def test_ilo_capabilities_allow_every_platform_read_the_driver_supports():
    from app.capabilities import registry as capabilities

    ilo = HpeIloDriver()
    for name in ilo.supported_capabilities():
        assert "ilo" in capabilities.get(name).supported_platforms, name


async def test_ilo_reads_facts_interfaces_and_health():
    ilo = FakeIlo()
    driver = _driver(ilo)
    await driver.open(_target(), _secret())
    try:
        facts = await driver.get_facts()
        assert facts.hostname == "SRV-DL380-01"
        assert facts.vendor == "hpe"
        assert facts.platform == "ilo"
        assert facts.model == "ProLiant DL380 Gen10"
        assert facts.serial_number == "CZJ1234567"
        assert facts.os_version == "2.78"
        interfaces = await driver.list_interfaces()
        assert [i.name for i in interfaces] == ["1", "2"]
        assert interfaces[0].admin_status == "up"
        assert interfaces[0].oper_status == "up"
        assert interfaces[0].speed_mbps == 1000
        assert interfaces[0].description == "NIC Port 1"
        assert interfaces[1].admin_status == "down"
        assert interfaces[1].oper_status == "down"
        assert (await driver.get_interface("2")) is not None
        assert (await driver.get_interface("9")) is None
        health = await driver.get_health()
        assert health.health == "OK"
        assert health.power_state == "On"
        assert health.bios_version == "U30 v2.80"
        assert health.ilo_firmware_version == "2.78"
        assert health.memory_health == "OK"
        assert health.processor_health == "Warning"
        assert health.power_consumed_watts == 215.5
        assert health.power_supplies[1]["health"] == "Warning"
        assert health.temperatures[0]["reading_celsius"] == 24.0
    finally:
        await driver.close()


async def test_ilo_resolves_single_system_member_when_id_1_is_missing():
    ilo = FakeIlo(system_path="/redfish/v1/Systems/42/")
    driver = _driver(ilo)
    await driver.open(_target(), _secret())
    try:
        facts = await driver.get_facts()
        assert facts.model == "ProLiant DL380 Gen10"
    finally:
        await driver.close()


async def test_ilo_duplicate_systems_refuse_to_guess():
    ilo = FakeIlo(system_path="/redfish/v1/Systems/42/")
    ilo.systems_collection = [
        {"@odata.id": "/redfish/v1/Systems/42/"},
        {"@odata.id": "/redfish/v1/Systems/43/"},
    ]
    driver = _driver(ilo)
    with pytest.raises(ParsingFailedError, match="exactly one"):
        await driver.open(_target(), _secret())


async def test_ilo_power_off_uses_graceful_shutdown_and_polls():
    ilo = FakeIlo()
    driver = _driver(ilo)
    await driver.open(_target(), _secret())
    try:
        assert await driver.get_power_state() == "On"
        await driver.power_off()
        assert ilo.resets == ["GracefulShutdown"]
        assert ilo.power_state == "Off"
        # Idempotent when already off: no second reset request.
        await driver.power_off()
        assert ilo.resets == ["GracefulShutdown"]
    finally:
        await driver.close()


async def test_ilo_power_on_uses_reset_on_and_polls():
    ilo = FakeIlo()
    ilo.power_state = "Off"
    driver = _driver(ilo)
    await driver.open(_target(), _secret())
    try:
        await driver.power_on()
        assert ilo.resets == ["On"]
        assert ilo.power_state == "On"
    finally:
        await driver.close()


async def test_ilo_power_action_timeout_raises_command_timeout():
    ilo = FakeIlo()
    ilo.ignore_reset = True
    driver = _driver(ilo, power_timeout_seconds=0, power_poll_seconds=1)
    await driver.open(_target(), _secret())
    try:
        with pytest.raises(CommandTimeoutError):
            await driver.power_off()
    finally:
        await driver.close()


async def test_ilo_auth_failure_raises_authentication_failed():
    ilo = FakeIlo()
    ilo.bad_auth = True
    driver = _driver(ilo)
    with pytest.raises(AuthenticationFailedError):
        await driver.open(_target(), _secret())


async def test_ilo_missing_username_fails_before_connecting():
    driver = _driver(FakeIlo())
    with pytest.raises(AuthenticationFailedError):
        await driver.open(_target(), _secret(username=""))


async def test_ilo_http_error_is_command_rejected():
    ilo = FakeIlo()
    ilo.fail_path = "/redfish/v1/Managers/1/"
    driver = _driver(ilo)
    await driver.open(_target(), _secret())
    try:
        with pytest.raises(NetcomplyError) as exc:
            await driver.get_facts()
        assert exc.value.code == ErrorCode.COMMAND_REJECTED
        assert "HTTP 500" in exc.value.message
    finally:
        await driver.close()


async def test_ilo_non_json_response_is_parsing_failed():
    ilo = FakeIlo()
    ilo.bad_json_path = "/redfish/v1/Managers/1/"
    driver = _driver(ilo)
    await driver.open(_target(), _secret())
    try:
        with pytest.raises(ParsingFailedError):
            await driver.get_facts()
    finally:
        await driver.close()


async def test_ilo_tls_verification_error_is_device_unreachable():
    ilo = FakeIlo()
    ilo.raise_connect_error = True
    driver = _driver(ilo)
    with pytest.raises(DeviceUnreachableError, match="TLS certificate verification failed"):
        await driver.open(_target(), _secret())


async def test_ilo_missing_reset_action_is_parsing_failed():
    ilo = FakeIlo()
    original = ilo._system_payload

    def no_actions() -> dict[str, Any]:
        payload = original()
        payload.pop("Actions", None)
        return payload

    ilo._system_payload = no_actions  # type: ignore[method-assign]
    driver = _driver(ilo)
    await driver.open(_target(), _secret())
    try:
        with pytest.raises(ParsingFailedError, match="reset action"):
            await driver.power_off()
    finally:
        await driver.close()
