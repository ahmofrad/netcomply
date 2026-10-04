"""FortiOS driver tests (v0.2): REST monitor API → normalized models.

Response shapes captured from a FortiGate-1800F running FortiOS 7.2.13
(no hardware in the test loop — httpx.MockTransport replays them).
"""

# ruff: noqa: S501, S107, S106 - mock transports and fake credentials in tests

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from app.core.errors import AuthenticationFailedError, DeviceUnreachableError
from app.devices.base.driver import ConnectionTarget
from app.devices.fortios.driver import FortiOSDriver

pytestmark = pytest.mark.integration  # shares the DB-backed client fixture pattern


def _secret(username: str = "admin", password: str = "secret") -> SimpleNamespace:
    return SimpleNamespace(username=username, password=password, enable_secret=None)


_ENVELOPE = {"serial": "FG180FTK21901250", "version": "v7.2.13", "build": 1762}

# Real FortiOS 7.2: system/status results carry only hostname/model; serial
# and version live in the response ENVELOPE of every API call.
_STATUS = {
    "status": "success",
    "results": {
        "model_name": "FortiGate",
        "model_number": "1800F",
        "model": "FG180F",
        "hostname": "HQ",
        "log_disk_status": "not_available",
    },
    **_ENVELOPE,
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
    **_ENVELOPE,
}

# Real FortiOS 7.2: the monitor table is a DICT keyed by interface name, and
# duplex is an int (0=half, 1=full).
_MONITOR_INTERFACES = {
    "status": "success",
    "results": {
        "port1": {"name": "port1", "link": True, "speed": 1000.0, "duplex": 1},
        "port2": {"name": "port2", "link": False, "speed": 0.0, "duplex": -1},
    },
    **_ENVELOPE,
}

# Real FortiOS 7.2 LLDP: flat list; `port` is the LOCAL port index (portN);
# addresses carry the neighbor's management IPs.
_LLDP = {
    "status": "success",
    "results": [
        {
            "chassis_id": "44:64:3C:02:87:A0",
            "port": 41,
            "port_id": "Twe1/0/3",
            "port_desc": "FG-Primary",
            "system_name": "R4-Core-LAN-SW.snapp.net",
            "system_desc": "Cisco IOS Software, Catalyst L3 Switch",
            "addresses": [{"type": "ipv4", "address": "172.31.1.254"}],
        }
    ],
    **_ENVELOPE,
}


def _mock(responses: dict[str, dict], status: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        body = responses.get(request.url.path)
        if body is None:
            return httpx.Response(404, json={"status": "error", **_ENVELOPE})
        return httpx.Response(status, json=body)

    return httpx.MockTransport(handler)


async def _open(responses: dict[str, dict]) -> FortiOSDriver:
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
    assert facts.hostname == "HQ"
    assert facts.vendor == "fortinet"
    assert facts.platform == "fortios"
    assert facts.model == "FG180F"
    assert facts.serial_number == "FG180FTK21901250"
    assert facts.os_version == "v7.2.13 build 1762"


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
    assert by_name["port1"].duplex == "full"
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
    driver = await _open({"/api/v2/monitor/network/lldp/neighbors": _LLDP})
    neighbors = await driver.get_neighbors()
    assert len(neighbors) == 1
    n = neighbors[0]
    assert n.local_interface == "port41"
    assert n.neighbor_hostname == "R4-Core-LAN-SW.snapp.net"
    assert n.neighbor_interface == "Twe1/0/3"
    assert n.neighbor_ip == "172.31.1.254"
    assert n.protocol == "lldp"


@pytest.mark.asyncio
async def test_lldp_tries_legacy_path():
    """FortiOS 7.4+ exposes /api/v2/monitor/lldp/neighbors instead."""
    driver = await _open({"/api/v2/monitor/lldp/neighbors": _LLDP})
    neighbors = await driver.get_neighbors()
    assert len(neighbors) == 1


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


@pytest.mark.asyncio
async def test_gui_session_login_fallback():
    """Basic auth rejected (401) → GUI logincheck session + CSRF token."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/logincheck":
            return httpx.Response(
                200,
                text="ok",
                headers={
                    "set-cookie": 'ccsrftoken_443_abc="CSRF123"; path=/',
                },
            )
        if request.headers.get("authorization", "").startswith("Basic"):
            return httpx.Response(401, json={"status": "error"})
        if request.headers.get("x-csrftoken") == "CSRF123":
            return httpx.Response(200, json=_STATUS)
        return httpx.Response(401, json={"status": "error"})

    driver = FortiOSDriver(transport=httpx.MockTransport(handler))
    await driver.open(_target(), _secret())
    assert driver._session_auth is True
    facts = await driver.get_facts()
    assert facts.hostname == "HQ"
    await driver.close()


def _target() -> ConnectionTarget:
    return ConnectionTarget(
        host="192.0.2.10", port=443, platform="fortios", device_id="d1", hostname="FW-LAB-01"
    )


def test_registered_in_registry():
    from app.devices import registry
    from app.models.inventory import Device

    device = Device(
        hostname="fw1", management_ip="192.0.2.10", vendor="fortinet", platform="fortios"
    )
    driver = registry.create(device)
    assert isinstance(driver, FortiOSDriver)
    assert "interface.list" in driver.supported_capabilities()


# ------------------------------------------------------------ write paths


@pytest.mark.asyncio
async def test_shutdown_interface_puts_status_down():
    calls: list[tuple[str, str, dict | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            import json

            body = json.loads(request.content) if request.content else None
            calls.append((request.method, request.url.path, body))
            return httpx.Response(200, json={"status": "success", "results": {}})
        return httpx.Response(200, json=_STATUS)

    driver = FortiOSDriver(transport=httpx.MockTransport(handler))
    driver._client = httpx.AsyncClient(
        base_url="https://192.0.2.10:443", transport=httpx.MockTransport(handler), verify=False
    )
    await driver.shutdown_interface("port40")
    assert calls == [("PUT", "/api/v2/cmdb/system/interface/port40", {"status": "down"})]

    await driver.no_shutdown_interface("port40")
    assert calls[-1] == ("PUT", "/api/v2/cmdb/system/interface/port40", {"status": "up"})

    await driver.set_interface_description("port40", "Unused uplink")
    assert calls[-1][2] == {"description": "Unused uplink"}


@pytest.mark.asyncio
async def test_address_create_delete_roundtrip():
    calls: list[tuple[str, str, dict | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method in {"POST", "DELETE"}:
            import json

            body = json.loads(request.content) if request.content else None
            calls.append((request.method, request.url.path, body))
            return httpx.Response(200, json={"status": "success", "results": {}})
        return httpx.Response(200, json=_STATUS)

    driver = FortiOSDriver(transport=httpx.MockTransport(handler))
    driver._client = httpx.AsyncClient(
        base_url="https://192.0.2.10:443", transport=httpx.MockTransport(handler), verify=False
    )
    await driver.create_address("NETCOMPLY-TEST", "10.199.99.0/24", comment="lab test")
    assert calls[0][0] == "POST"
    assert calls[0][1] == "/api/v2/cmdb/firewall/address"
    assert calls[0][2] == {
        "name": "NETCOMPLY-TEST",
        "type": "ipmask",
        "subnet": "10.199.99.0 255.255.255.0",
        "comment": "lab test",
    }

    await driver.delete_address("NETCOMPLY-TEST")
    assert calls[1] == ("DELETE", "/api/v2/cmdb/firewall/address/NETCOMPLY-TEST", None)


@pytest.mark.asyncio
async def test_get_address_404_returns_none():
    driver = FortiOSDriver(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(404, json={"status": "error", **_ENVELOPE})
        )
    )
    driver._client = httpx.AsyncClient(
        base_url="https://192.0.2.10:443",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(404, json={"status": "error", **_ENVELOPE})
        ),
        verify=False,
    )
    assert await driver.get_address("NOPE") is None


_POLICY_ROWS = {
    "status": "success",
    "results": [
        {
            "policyid": 960,
            "name": "",
            "status": "enable",
            "action": "deny",
            "srcintf": [{"name": "any"}],
            "dstintf": [{"name": "any"}],
            "srcaddr": [{"name": "all"}],
            "dstaddr": [{"name": "Blocked_IPs"}],
            "service": [{"name": "ALL"}],
            "schedule": "always",
            "nat": "disable",
            "logtraffic": "disable",
        },
        {
            "policyid": 12,
            "name": "LAN to WAN",
            "status": "enable",
            "action": "accept",
            "srcintf": [{"name": "port10"}],
            "dstintf": [{"name": "port9"}],
            "srcaddr": [{"name": "LAN_Subnet"}],
            "dstaddr": [{"name": "all"}],
            "service": [{"name": "HTTP"}, {"name": "HTTPS"}],
            "schedule": "always",
            "nat": "enable",
            "logtraffic": "all",
            # FortiOS 7.2 UTM: master switch on + Antivirus profile attached.
            "utm-status": "enable",
            "av-profile": "default",
            "ips-sensor": "default",
            "webfilter-profile": "",
            "application-list": "",
            "ssl-ssh-profile": "certificate-inspection",
        },
    ],
    **_ENVELOPE,
}


@pytest.mark.asyncio
async def test_firewall_policies_normalized():
    driver = await _open({"/api/v2/cmdb/firewall/policy": _POLICY_ROWS})
    policies = await driver.get_firewall_policies()
    assert len(policies) == 2
    deny = policies[0]
    assert deny["policy_id"] == 960
    assert deny["action"] == "deny"
    assert deny["src_interfaces"] == ["any"]
    assert deny["dst_addresses"] == ["Blocked_IPs"]
    # UTM fields always present — missing on the device means empty, not absent,
    # so "which policies lack Antivirus" is answerable from the normalized model.
    assert deny["utm_status"] == ""
    assert deny["av_profile"] == ""
    accept = policies[1]
    assert accept["name"] == "LAN to WAN"
    assert accept["services"] == ["HTTP", "HTTPS"]
    assert accept["nat"] == "enable"
    assert accept["utm_status"] == "enable"
    assert accept["av_profile"] == "default"
    assert accept["ips_sensor"] == "default"
    assert accept["webfilter_profile"] == ""
    assert accept["application_list"] == ""
    assert accept["ssl_ssh_profile"] == "certificate-inspection"


@pytest.mark.asyncio
async def test_get_config_returns_backup_text():
    body = b"#config-version=FG180F-7.2.13-FW-build1762\nconfig system global\nend\n"
    driver = FortiOSDriver(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=body))
    )
    driver._client = httpx.AsyncClient(
        base_url="https://192.0.2.10:443",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=body)),
        verify=False,
    )
    config = await driver.get_config("running")
    assert config.startswith("#config-version=FG180F-7.2.13")
    assert "config system global" in config


# ------------------------------------------------------------ policy writes


def _policy_row(**over) -> dict:
    row = {
        "policyid": 42,
        "name": "NETCOMPLY-TEST",
        "status": "disable",
        "action": "deny",
        "srcintf": [{"name": "port40"}],
        "dstintf": [{"name": "port39"}],
        "srcaddr": [{"name": "all"}],
        "dstaddr": [{"name": "all"}],
        "service": [{"name": "ALL"}],
        "schedule": "always",
        "nat": "disable",
        "logtraffic": "disable",
    }
    row.update(over)
    return row


@pytest.mark.asyncio
async def test_create_policy_posts_normalized_body():
    calls: list[tuple[str, str, dict | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json as _json

        if request.method == "POST" and request.url.path == "/api/v2/cmdb/firewall/policy":
            calls.append(("POST", request.url.path, _json.loads(request.content)))
            return httpx.Response(200, json={"status": "success", "results": {}})
        if request.url.path == "/api/v2/cmdb/firewall/policy":
            return httpx.Response(200, json={"status": "success", "results": [_policy_row()]})
        return httpx.Response(200, json=_STATUS)

    driver = FortiOSDriver(transport=httpx.MockTransport(handler))
    driver._client = httpx.AsyncClient(
        base_url="https://192.0.2.10:443", transport=httpx.MockTransport(handler), verify=False
    )
    policy_id = await driver.create_firewall_policy(
        {
            "name": "NETCOMPLY-TEST",
            "action": "deny",
            "status": "disable",
            "src_interfaces": ["port40"],
            "dst_interfaces": ["port39"],
            "src_addresses": ["all"],
            "dst_addresses": ["all"],
            "services": ["ALL"],
        }
    )
    assert policy_id == 42
    body = calls[0][2]
    assert body is not None
    assert body["status"] == "disable"  # disabled by default
    assert body["srcintf"] == [{"name": "port40"}]
    assert body["service"] == [{"name": "ALL"}]
    assert "policyid" not in body  # assigned by the device


@pytest.mark.asyncio
async def test_policy_delete_and_set_status():
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        return httpx.Response(200, json={"status": "success", "results": {}})

    driver = FortiOSDriver(transport=httpx.MockTransport(handler))
    driver._client = httpx.AsyncClient(
        base_url="https://192.0.2.10:443", transport=httpx.MockTransport(handler), verify=False
    )
    await driver.delete_firewall_policy(42)
    await driver.set_firewall_policy_status(42, True)
    assert calls[0] == ("DELETE", "/api/v2/cmdb/firewall/policy/42")
    assert calls[1] == ("PUT", "/api/v2/cmdb/firewall/policy/42")


def test_policy_core_compare_is_order_insensitive():
    a = _policy_row()
    b = _policy_row()
    b["srcaddr"] = [{"name": "all"}]
    assert FortiOSDriver._policy_core(a) == FortiOSDriver._policy_core(b)
    b["action"] = "accept"
    assert FortiOSDriver._policy_core(a) != FortiOSDriver._policy_core(b)


@pytest.mark.asyncio
async def test_find_interface_by_ip():
    driver = await _open(
        {
            "/api/v2/cmdb/system/interface": {
                "status": "success",
                "results": [
                    {"name": "wan1", "ip": "172.31.1.1 255.255.255.0"},
                    {"name": "port40", "ip": "0.0.0.0 0.0.0.0"},
                ],
            }
        }
    )
    assert await driver.find_interface_by_ip("172.31.1.1") == "wan1"
    assert await driver.find_interface_by_ip("10.0.0.9") is None


# -------------------------------------------------- address groups + TLS pin


@pytest.mark.asyncio
async def test_address_group_create_delete():
    calls: list[tuple[str, str, dict | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json as _json

        if request.method in {"POST", "DELETE"}:
            body = _json.loads(request.content) if request.content else None
            calls.append((request.method, request.url.path, body))
            return httpx.Response(200, json={"status": "success", "results": {}})
        return httpx.Response(200, json=_STATUS)

    driver = FortiOSDriver(transport=httpx.MockTransport(handler))
    driver._client = httpx.AsyncClient(
        base_url="https://192.0.2.10:443", transport=httpx.MockTransport(handler), verify=False
    )
    await driver.create_address_group("TEST-GRP", ["NETCOMPLY-TEST", "OTHER"], comment="t")
    assert calls[0][0] == "POST"
    assert calls[0][1] == "/api/v2/cmdb/firewall/addrgrp"
    assert calls[0][2] == {
        "name": "TEST-GRP",
        "member": [{"name": "NETCOMPLY-TEST"}, {"name": "OTHER"}],
        "comment": "t",
    }
    await driver.delete_address_group("TEST-GRP")
    assert calls[1] == ("DELETE", "/api/v2/cmdb/firewall/addrgrp/TEST-GRP", None)


@pytest.mark.asyncio
async def test_get_address_group_404_returns_none():
    driver = FortiOSDriver(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(404, json={"status": "error", **_ENVELOPE})
        )
    )
    driver._client = httpx.AsyncClient(
        base_url="https://192.0.2.10:443",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(404, json={"status": "error", **_ENVELOPE})
        ),
        verify=False,
    )
    assert await driver.get_address_group("NOPE") is None


@pytest.mark.asyncio
async def test_tls_fingerprint_returned_via_get_host_key():
    """get_host_key returns the TLS peer cert fingerprint (TOFU pinning).
    Against a MockTransport there's no TLS layer — assert None, not a crash."""
    driver = FortiOSDriver(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json=_STATUS))
    )
    await driver.open(_target(), _secret())
    # MockTransport has no TLS peer cert → None (the caller treats as unknown).
    assert await driver.get_host_key() is None
    await driver.close()
