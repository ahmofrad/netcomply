"""RESTCONF IOS-XE driver parser tests (v0.3): JSON shapes captured from a
C9200L on IOS-XE 17.15.3 via the live restconf server (port 443)."""

# ruff: noqa: S501 - MockTransport never touches TLS in tests

from __future__ import annotations

import pytest

from app.devices.cisco_ios.restconf_driver import (
    parse_restconf_facts,
    parse_restconf_interfaces,
)

_FACTS = {
    "Cisco-IOS-XE-native:hostname": "F10-SW-W-01",
    "Cisco-IOS-XE-native:version": "17.15",
}

_STATE = {
    "ietf-interfaces:interfaces-state": {
        "interface": [
            {
                "name": "GigabitEthernet1/0/1",
                "type": "iana-if-type:ethernetCsmacd",
                "admin-status": "up",
                "oper-status": "up",
                "speed": "1000000000",
            },
            {
                "name": "GigabitEthernet1/0/3",
                "type": "iana-if-type:ethernetCsmacd",
                "admin-status": "down",
                "oper-status": "down",
                "speed": "1000000000",
            },
            {
                "name": "Port-channel1",
                "type": "iana-if-type:ieee8023adLag",
                "admin-status": "up",
                "oper-status": "up",
                "speed": "20000000000",
            },
        ]
    }
}

_CONFIG = {
    "Cisco-IOS-XE-native:interface": {
        "GigabitEthernet": [
            {
                "name": "1/0/1",
                "description": "AP-FLOOR2-01",
                "switchport-config": {
                    "switchport": {
                        "Cisco-IOS-XE-switch:access": {"vlan": {"vlan": 100}},
                        "Cisco-IOS-XE-switch:mode": {"access": {}},
                    }
                },
            },
            {
                "name": "1/0/3",
                "description": "N02",
                "shutdown": [None],
                "switchport-config": {
                    "switchport": {
                        "Cisco-IOS-XE-switch:access": {"vlan": {"vlan": 102}},
                        "Cisco-IOS-XE-switch:mode": {"access": {}},
                    }
                },
            },
        ],
        "Port-channel": [
            {
                "name": "1",
                "description": "UPLINK-to-Core",
                "switchport-config": {
                    "switchport": {
                        "Cisco-IOS-XE-switch:mode": {"trunk": {}},
                        "Cisco-IOS-XE-switch:trunk": {"native": {"vlan": 100}},
                    }
                },
            }
        ],
    }
}


def test_parse_facts():
    facts = parse_restconf_facts(_FACTS)
    assert facts.hostname == "F10-SW-W-01"
    assert facts.vendor == "cisco"
    assert facts.platform == "iosxe"
    assert facts.os_version == "17.15"


def test_parse_facts_missing_hostname_raises():
    from app.core.errors import ParsingFailedError

    with pytest.raises(ParsingFailedError):
        parse_restconf_facts({"Cisco-IOS-XE-native:version": "17.15"})


def test_parse_interfaces_merges_state_and_config():
    interfaces = parse_restconf_interfaces(_STATE, _CONFIG)
    by_name = {i.name: i for i in interfaces}
    assert set(by_name) == {"GigabitEthernet1/0/1", "GigabitEthernet1/0/3", "Port-channel1"}

    gi1 = by_name["GigabitEthernet1/0/1"]
    assert gi1.admin_status == "up"
    assert gi1.oper_status == "up"
    assert gi1.speed_mbps == 1000
    assert gi1.description == "AP-FLOOR2-01"
    assert gi1.mode == "access"
    assert gi1.access_vlan == 100

    gi3 = by_name["GigabitEthernet1/0/3"]
    assert gi3.admin_status == "down"
    assert gi3.mode == "access"
    assert gi3.access_vlan == 102

    po1 = by_name["Port-channel1"]
    assert po1.mode == "trunk"
    assert po1.native_vlan == 100
    assert po1.speed_mbps == 20000
    assert po1.description == "UPLINK-to-Core"


def test_parse_interfaces_without_config_still_works():
    interfaces = parse_restconf_interfaces(_STATE, {"Cisco-IOS-XE-native:interface": {}})
    assert len(interfaces) == 3
    assert interfaces[0].mode is None


# ------------------------------------------------------------ HTTP layer

import httpx  # noqa: E402

from app.core.errors import (  # noqa: E402
    AuthenticationFailedError,
    DeviceUnreachableError,
    ParsingFailedError,
)
from app.devices.base.driver import ConnectionTarget  # noqa: E402
from app.devices.cisco_ios.restconf_driver import RestconfIOSXEDriver  # noqa: E402


def _target() -> ConnectionTarget:
    return ConnectionTarget(
        host="192.0.2.20", port=443, platform="iosxe", device_id="d1", hostname="SW-X"
    )


def _secret() -> object:
    from types import SimpleNamespace

    return SimpleNamespace(username="alireza", password="lab", enable_secret=None)


@pytest.mark.asyncio
async def test_open_and_facts_over_mock():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/hostname"):
            return httpx.Response(200, json={"Cisco-IOS-XE-native:hostname": "SW-X"})
        if request.url.path.endswith("/version"):
            return httpx.Response(200, json={"Cisco-IOS-XE-native:version": "17.15"})
        return httpx.Response(404, json={})

    driver = RestconfIOSXEDriver(transport=httpx.MockTransport(handler))
    await driver.open(_target(), _secret())
    facts = await driver.get_facts()
    assert facts.hostname == "SW-X"
    assert facts.os_version == "17.15"
    await driver.close()


@pytest.mark.asyncio
async def test_401_maps_to_auth_failed():
    driver = RestconfIOSXEDriver(
        transport=httpx.MockTransport(lambda request: httpx.Response(401, json={}))
    )
    with pytest.raises(AuthenticationFailedError):
        await driver.open(_target(), _secret())


@pytest.mark.asyncio
async def test_unreachable_maps_cleanly():
    driver = RestconfIOSXEDriver(
        transport=httpx.MockTransport(
            lambda request: (_ for _ in ()).throw(httpx.ConnectError("x"))
        )
    )
    with pytest.raises(DeviceUnreachableError):
        await driver.open(_target(), _secret())


@pytest.mark.asyncio
async def test_non_json_maps_to_parse_error():
    # A non-JSON reply fails the open() probe with ParsingFailedError.
    driver = RestconfIOSXEDriver(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, text="<html>"))
    )
    with pytest.raises(ParsingFailedError):
        await driver.open(_target(), _secret())


# ------------------------------------------------------------ write shapes


def _recording_driver(calls: list[tuple[str, str, dict | None]]) -> RestconfIOSXEDriver:
    def handler(request: httpx.Request) -> httpx.Response:
        import json as _json

        if request.method == "PATCH":
            calls.append(("PATCH", request.url.path, _json.loads(request.content)))
            return httpx.Response(204)
        return httpx.Response(200, json={"Cisco-IOS-XE-native:hostname": "SW-X"})

    driver = RestconfIOSXEDriver(transport=httpx.MockTransport(handler))
    driver._client = httpx.AsyncClient(
        base_url="https://192.0.2.20:443",
        transport=httpx.MockTransport(handler),
        verify=False,
    )
    return driver


@pytest.mark.asyncio
async def test_restconf_shutdown_patch_shape():
    calls: list[tuple[str, str, dict | None]] = []
    driver = _recording_driver(calls)
    await driver.shutdown_interface("Gi1/0/3")
    method, path, body = calls[0]
    assert method == "PATCH"
    assert path == "/restconf/data/Cisco-IOS-XE-native:native"
    row = body["Cisco-IOS-XE-native:native"]["interface"]["GigabitEthernet"][0]
    assert row["name"] == "1/0/3"
    assert row["shutdown"] == [None]


@pytest.mark.asyncio
async def test_restconf_set_vlan_shape():
    calls: list[tuple[str, str, dict | None]] = []
    driver = _recording_driver(calls)
    await driver.set_interface_vlan("Gi1/0/15", 120)
    row = calls[0][2]["Cisco-IOS-XE-native:native"]["interface"]["GigabitEthernet"][0]
    assert row["switchport"]["Cisco-IOS-XE-switch:access"]["vlan"]["vlan"] == 120


@pytest.mark.asyncio
async def test_restconf_write_rejection_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PATCH":
            return httpx.Response(400, json={"ietf-restconf:errors": {"error": []}})
        return httpx.Response(200, json={"Cisco-IOS-XE-native:hostname": "SW-X"})

    from app.core.errors import NetcomplyError

    driver = RestconfIOSXEDriver(transport=httpx.MockTransport(handler))
    driver._client = httpx.AsyncClient(
        base_url="https://192.0.2.20:443",
        transport=httpx.MockTransport(handler),
        verify=False,
    )
    with pytest.raises(NetcomplyError):
        await driver.set_interface_description("Gi1/0/3", "x")
