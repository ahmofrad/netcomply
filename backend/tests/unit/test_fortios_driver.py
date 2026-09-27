"""FortiOS driver tests (v0.2): REST monitor API → normalized models.

No hardware required — httpx.MockTransport serves recorded-shaped responses.
"""

# ruff: noqa: S501, S107 - mock transports and fake credentials in tests

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from app.core.errors import AuthenticationFailedError, DeviceUnreachableError
from app.devices.base.driver import ConnectionTarget
from app.devices.fortios.driver import FortiOSDriver

pytestmark = pytest.mark.integration  # shares the DB-backed client fixture pattern


def _target() -> ConnectionTarget:
    return ConnectionTarget(
        host="192.0.2.10", port=443, platform="fortios", device_id="d1", hostname="FW-LAB-01"
    )


def _secret(username: str = "admin", password: str = "secret") -> SimpleNamespace:
    return SimpleNamespace(username=username, password=password, enable_secret=None)


_STATUS = {
    "http_method": "GET",
    "status": "success",
    "results": {
        "hostname": "FW-LAB-01",
        "model": "FGT_60F",
        "serial": "FGT60FTK24001234",
        "version": "v7.4.4",
        "build": 2662,
    },
}

_CMDB_INTERFACES = {
    "status": "success",
    "results": [
        {
            "name": "port1",
            "type": "physical",
            "status": "up",
            "description": "WAN",
            "vlanid": 0,
        },
        {
            "name": "port2",
            "type": "physical",
            "status": "down",
            "description": "",
            "vlanid": 0,
        },
        {
            "name": "guest-wifi",
            "type": "vlan",
            "status": "up",
            "description": "Guest VLAN",
            "vlanid": 120,
            "interface": "port3",
        },
    ],
}

_MONITOR_INTERFACES = {
    "status": "success",
    "results": [
        {"name": "port1", "link": True, "speed": 1000, "duplex": "full"},
        {"name": "port2", "link": False, "speed": 1000, "duplex": "full"},
    ],
}

_LLDP = {
    "status": "success",
    "results": {
        "port3": [
            {
                "chassis_id": "84b8.02aa.bb00",
                "system_name": "SW-LAB-01",
                "port_id": "Gi1/0/1",
                "management_ip": "172.31.1.102",
                "system_description": "Cisco IOS-XE, C9200L-48T-4X",
            }
        ]
    },
}


def _mock(responses: dict[str, dict], status: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        body = responses.get(request.url.path)
        if body is None:
            return httpx.Response(404, json={"status": "error"})
        return httpx.Response(status, json=body)

    return httpx.MockTransport(handler)


async def _open(responses: dict[str, dict], secret: SimpleNamespace | None = None) -> FortiOSDriver:
    driver = FortiOSDriver()
    driver._client = httpx.AsyncClient(
        base_url="https://192.0.2.10:443",
        transport=_mock(responses),
        verify=False,
    )
    return driver


@pytest.mark.asyncio
async def test_facts_normalized():
    driver = await _open({"/api/v2/monitor/system/status": _STATUS})
    facts = await driver.get_facts()
    assert facts.hostname == "FW-LAB-01"
    assert facts.vendor == "fortinet"
    assert facts.platform == "fortios"
    assert facts.model == "FGT_60F"
    assert facts.serial_number == "FGT60FTK24001234"
    assert facts.os_version == "v7.4.4 build 2662"


@pytest.mark.asyncio
async def test_facts_hostname_falls_back_to_cmdb_global():
    status = {**_STATUS, "results": {**_STATUS["results"], "hostname": None}}
    driver = await _open(
        {
            "/api/v2/monitor/system/status": status,
            "/api/v2/cmdb/system/global": {
                "status": "success",
                "results": {"hostname": "FW-FALLBACK"},
            },
        }
    )
    facts = await driver.get_facts()
    assert facts.hostname == "FW-FALLBACK"


@pytest.mark.asyncio
async def test_interfaces_merge_cmdb_and_monitor():
    driver = await _open(
        {
            "/api/v2/cmdb/system/interface": _CMDB_INTERFACES,
            "/api/v2/monitor/system/interface": _MONITOR_INTERFACES,
        }
    )
    interfaces = await driver.list_interfaces()
    by_name = {i.name: i for i in interfaces}
    assert by_name["port1"].admin_status == "up"
    assert by_name["port1"].oper_status == "up"
    assert by_name["port1"].mode == "routed"
    assert by_name["port1"].speed_mbps == 1000
    assert by_name["port2"].admin_status == "down"
    assert by_name["port2"].oper_status == "down"
    vlan = by_name["guest-wifi"]
    assert vlan.mode == "access"
    assert vlan.access_vlan == 120
    assert vlan.description == "Guest VLAN"


@pytest.mark.asyncio
async def test_interface_filters():
    driver = await _open(
        {
            "/api/v2/cmdb/system/interface": _CMDB_INTERFACES,
            "/api/v2/monitor/system/interface": _MONITOR_INTERFACES,
        }
    )
    down = await driver.list_interfaces({"oper_status": "down"})
    assert [i.name for i in down] == ["port2"]
    vlans = await driver.list_interfaces({"mode": "access"})
    assert [i.name for i in vlans] == ["guest-wifi"]


@pytest.mark.asyncio
async def test_vlan_list_from_vlan_interfaces():
    driver = await _open({"/api/v2/cmdb/system/interface": _CMDB_INTERFACES})
    vlans = await driver.list_vlans()
    assert len(vlans) == 1
    assert vlans[0].vlan_id == 120
    assert vlans[0].interfaces == ["port3"]


@pytest.mark.asyncio
async def test_lldp_neighbors_normalized():
    driver = await _open({"/api/v2/monitor/lldp/neighbors": _LLDP})
    neighbors = await driver.get_neighbors()
    assert len(neighbors) == 1
    n = neighbors[0]
    assert n.local_interface == "port3"
    assert n.neighbor_hostname == "SW-LAB-01"
    assert n.neighbor_interface == "Gi1/0/1"
    assert n.neighbor_ip == "172.31.1.102"
    assert n.protocol == "lldp"


@pytest.mark.asyncio
async def test_401_maps_to_auth_failed():
    driver = FortiOSDriver()
    driver._client = httpx.AsyncClient(
        base_url="https://192.0.2.10:443",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(401, json={"status": "error"})
        ),
        verify=False,
    )
    with pytest.raises(AuthenticationFailedError):
        await driver.get_facts()


@pytest.mark.asyncio
async def test_unreachable_maps_cleanly():
    driver = FortiOSDriver()
    driver._client = httpx.AsyncClient(
        base_url="https://192.0.2.10:443",
        transport=httpx.MockTransport(
            lambda request: (_ for _ in ()).throw(httpx.ConnectError("x"))
        ),
        verify=False,
    )
    with pytest.raises(DeviceUnreachableError):
        await driver.get_facts()


@pytest.mark.asyncio
async def test_bearer_token_header():
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, json=_STATUS)

    driver = FortiOSDriver()
    driver._client = httpx.AsyncClient(
        base_url="https://192.0.2.10:443",
        transport=httpx.MockTransport(handler),
        verify=False,
        headers={"Authorization": "Bearer tok-value-123"},
    )
    await driver.get_facts()
    assert seen and seen[0] == "Bearer tok-value-123"


def test_registered_in_registry():
    from app.devices import registry
    from app.models.inventory import Device

    device = Device(
        hostname="fw1", management_ip="192.0.2.10", vendor="fortinet", platform="fortios"
    )
    driver = registry.create(device)
    assert isinstance(driver, FortiOSDriver)
    assert "interface.list" in driver.supported_capabilities()
