"""Unit tests for deepened FortiOS driver: multi-VDOM, TLS config, and operational reads."""

# ruff: noqa: S501, S106, S107, S104 - mock transports and fake credentials/routes in tests

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from app.core.errors import ValidationFailedError
from app.devices.base.driver import ConnectionTarget
from app.devices.fortios.driver import FortiOSDriver
from app.models.inventory import Device

_ENV = {"serial": "FG200FTK00001", "version": "v7.4.3", "build": 2573}


def _secret(username: str = "token", password: str = "tok-123") -> SimpleNamespace:
    return SimpleNamespace(username=username, password=password, enable_secret=None)


def _target(vdom: str | None = None) -> ConnectionTarget:
    return ConnectionTarget(
        host="192.0.2.20",
        port=443,
        platform="fortios",
        device_id="fg-1",
        hostname="FW-EDGE-01",
        vdom=vdom,
    )


def _driver_with(handler, *, vdom: str | None = None) -> FortiOSDriver:
    driver = FortiOSDriver(transport=httpx.MockTransport(handler))
    driver._target = _target(vdom=vdom)
    driver._client = httpx.AsyncClient(
        base_url="https://192.0.2.20:443",
        transport=httpx.MockTransport(handler),
        verify=False,
    )
    return driver


@pytest.mark.asyncio
async def test_tls_config_uses_settings_or_override(monkeypatch):
    monkeypatch.setenv("NETCOMPLY_FORTIOS_VERIFY_TLS", "true")
    from app.core.config import get_settings

    get_settings.cache_clear()
    try:

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, json={"status": "success", "results": {"hostname": "FW"}, **_ENV}
            )

        driver = FortiOSDriver(transport=httpx.MockTransport(handler))
        await driver.open(_target(), _secret())
        assert driver._client is not None
        await driver.close()

        driver_ca = FortiOSDriver(
            transport=httpx.MockTransport(handler),
            verify=False,
        )
        await driver_ca.open(_target(), _secret())
        await driver_ca.close()
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_vdom_scoping_and_wildcard_fanout():
    seen_vdoms: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/cmdb/system/vdom":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "results": [
                        {"name": "root", "short-name": "root", "opmode": "nat"},
                        {"name": "dmz", "short-name": "dmz", "opmode": "nat"},
                    ],
                    **_ENV,
                },
            )
        if request.url.path == "/api/v2/cmdb/firewall/policy":
            v = request.url.params.get("vdom")
            seen_vdoms.append(v)
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "results": [
                        {
                            "policyid": 1 if v == "root" else 10,
                            "name": f"pol-{v or 'default'}",
                            "status": "enable",
                            "action": "accept",
                            "srcintf": [{"name": "port1"}],
                            "dstintf": [{"name": "port2"}],
                            "srcaddr": [{"name": "all"}],
                            "dstaddr": [{"name": "all"}],
                            "service": [{"name": "HTTPS"}],
                        }
                    ],
                    **_ENV,
                },
            )
        return httpx.Response(404, json={"status": "error", **_ENV})

    # Explicit target VDOM scopes query param
    driver_scoped = _driver_with(handler, vdom="dmz")
    pols_dmz = await driver_scoped.get_firewall_policies()
    assert seen_vdoms == ["dmz"]
    assert pols_dmz[0]["policy_id"] == 10
    assert pols_dmz[0]["vdom"] == "dmz"

    # Wildcard fans out across discovered VDOMs
    seen_vdoms.clear()
    driver_all = _driver_with(handler, vdom=None)
    pols_all = await driver_all.get_firewall_policies(vdom="*")
    assert seen_vdoms == ["root", "dmz"]
    assert [p["policy_id"] for p in pols_all] == [1, 10]

    # Wildcard on writes is rejected
    driver_wild = _driver_with(handler, vdom="*")
    with pytest.raises(ValidationFailedError):
        await driver_wild.shutdown_interface("port1")


@pytest.mark.asyncio
async def test_operational_reads_resources_inventory_clock_routes_arp_logs():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v2/monitor/system/resource/usage":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "results": {
                        "cpu": [
                            {
                                "current": 14,
                                "historical": {"1-min": {"average": 18}, "5-min": {"average": 22}},
                            }
                        ],
                        "mem": [{"used": 4294967296, "total": 8589934592}],
                    },
                },
            )
        if path == "/api/v2/monitor/system/status":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "results": {
                        "model_name": "FortiGate",
                        "model_number": "200F",
                        "model": "FG200F",
                        "hostname": "FW-EDGE-01",
                    },
                    **_ENV,
                },
            )
        if path == "/api/v2/monitor/system/time":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "results": {"time": "2026-12-16 12:00:00", "timezone": "UTC", "ntpsync": True},
                },
            )
        if path == "/api/v2/monitor/router/ipv4":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "results": [
                        {
                            "ip_mask": "0.0.0.0/0",
                            "type": "static",
                            "distance": 10,
                            "metric": 0,
                            "gateway": "203.0.113.1",
                            "interface": "wan1",
                        },
                        {
                            "ip_mask": "10.10.20.0/24",
                            "type": "connected",
                            "distance": 0,
                            "metric": 0,
                            "gateway": "0.0.0.0",
                            "interface": "port2",
                        },
                    ],
                },
            )
        if path == "/api/v2/monitor/router/bgp/neighbors":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "results": [
                        {
                            "neighbor_ip": "198.51.100.1",
                            "state": "Established",
                            "interface": "wan1",
                            "uptime": "3d2h",
                            "accepted_prefixes": 420,
                        }
                    ],
                },
            )
        if path == "/api/v2/monitor/network/arp":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "results": [
                        {
                            "ip": "10.10.20.55",
                            "mac": "aa:bb:cc:dd:ee:01",
                            "interface": "port2",
                            "age": 120,
                        },
                        {
                            "ip": "10.10.20.99",
                            "mac": "aa:bb:cc:dd:ee:02",
                            "interface": "port2",
                            "age": 300,
                        },
                    ],
                },
            )
        if path == "/api/v2/log/memory/event/system":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "results": [
                        {
                            "date": "2026-12-16",
                            "time": "11:55:00",
                            "level": "warning",
                            "logid": "010002",
                            "msg": "Admin login ok key=secret-val",
                        },
                        {
                            "date": "2026-12-16",
                            "time": "11:50:00",
                            "level": "information",
                            "logid": "010001",
                            "msg": "Interface port2 up",
                        },
                    ],
                },
            )
        return httpx.Response(404, json={"status": "error"})

    driver = _driver_with(handler)
    res = await driver.get_resources()
    assert res.cpu_5_sec_pct == 14
    assert res.cpu_1_min_pct == 18
    assert res.memory_used_bytes == 4294967296

    inv = await driver.get_inventory()
    assert len(inv) == 1
    assert inv[0].pid == "FG200F"
    assert inv[0].serial_number == "FG200FTK00001"

    clk = await driver.get_clock_status()
    assert clk.ntp_synced is True
    assert clk.timezone == "UTC"

    routes = await driver.get_routes()
    assert len(routes) == 2
    assert routes[0].network == "0.0.0.0"
    assert routes[0].prefix_length == 0
    assert routes[0].nexthop_ip == "203.0.113.1"
    assert routes[1].nexthop_ip is None

    bgp = await driver.get_routing_neighbors(protocol="bgp")
    assert len(bgp) == 1
    assert bgp[0].neighbor == "198.51.100.1"
    assert bgp[0].prefixes_received == 420
    assert await driver.get_routing_neighbors(protocol="eigrp") == []

    arp_filtered = await driver.list_arp(ip_address="10.10.20.55")
    assert len(arp_filtered) == 1
    assert arp_filtered[0].mac_address == "aa:bb:cc:dd:ee:01"
    assert arp_filtered[0].age_minutes == 2

    logs = await driver.get_logs(count=10, severity="warning")
    assert len(logs) == 1
    assert logs[0].severity == "warning"


@pytest.mark.asyncio
async def test_ha_sessions_lookup_ipsec_vips_services_and_vdom_fallback():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v2/cmdb/system/vdom":
            return httpx.Response(404, json={"status": "error"})
        if path == "/api/v2/cmdb/system/ha":
            return httpx.Response(
                200,
                json={"status": "success", "results": {"mode": "a-p", "group-name": "FG-Cluster"}},
            )
        if path == "/api/v2/monitor/system/ha-peer":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "results": [
                        {
                            "hostname": "FW-1",
                            "serial_no": "SN1",
                            "master": 1,
                            "priority": 200,
                            "link_failed": 0,
                        },
                        {
                            "hostname": "FW-2",
                            "serial_no": "SN2",
                            "master": 0,
                            "priority": 100,
                            "link_failed": 0,
                        },
                    ],
                },
            )
        if path == "/api/v2/monitor/system/ha-checksums":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "results": [
                        {"serial_no": "SN1", "checksum": {"all": "abc123"}},
                        {"serial_no": "SN2", "checksum": {"all": "def456"}},
                    ],
                },
            )
        if path == "/api/v2/monitor/firewall/session":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "results": {
                        "details": [
                            {
                                "src": "10.1.1.10",
                                "sport": 51234,
                                "dst": "10.2.2.20",
                                "dport": 443,
                                "proto": 6,
                                "policyid": 7,
                                "sintf": "lan",
                                "dintf": "dmz",
                                "bytes": 102400,
                            },
                            {
                                "src": "10.1.1.11",
                                "sport": 53000,
                                "dst": "8.8.8.8",
                                "dport": 53,
                                "proto": 17,
                                "policyid": 2,
                                "sintf": "lan",
                                "dintf": "wan1",
                                "bytes": 512,
                            },
                        ]
                    },
                },
            )
        if path == "/api/v2/monitor/firewall/policy-lookup":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "results": {
                        "policy_id": 7,
                        "policy_name": "LAN-TO-DMZ",
                        "action": "accept",
                        "srcintf": "lan",
                        "dstintf": "dmz",
                    },
                },
            )
        if path == "/api/v2/monitor/vpn/ipsec":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "results": [
                        {
                            "name": "VPN-BRANCH",
                            "rgwy": "198.51.100.99",
                            "proxyid": [
                                {
                                    "p2name": "VPN-BRANCH-P2",
                                    "status": "down",
                                    "incoming_bytes": 0,
                                    "outgoing_bytes": 0,
                                    "proxy_src": "10.0.0.0/16",
                                    "proxy_dst": "10.20.0.0/16",
                                }
                            ],
                        }
                    ],
                },
            )
        if path == "/api/v2/cmdb/firewall/vip":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "results": [
                        {
                            "name": "WEB-VIP",
                            "extip": "203.0.113.50",
                            "mappedip": [{"range": "10.20.1.50"}],
                            "extintf": "wan1",
                            "portforward": "enable",
                            "extport": "443",
                            "mappedport": "8443",
                            "protocol": "tcp",
                        }
                    ],
                },
            )
        if path == "/api/v2/cmdb/firewall.service/custom":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "results": [
                        {
                            "name": "APP-8443",
                            "category": "General",
                            "protocol": "TCP/UDP/SCTP",
                            "tcp-portrange": "8443",
                        }
                    ],
                },
            )
        return httpx.Response(404, json={"status": "error"})

    driver = _driver_with(handler)
    vdoms = await driver.list_vdoms()
    assert vdoms == [
        {"name": "root", "short_name": "root", "opmode": "nat", "comments": "Single-VDOM mode"}
    ]

    ha = await driver.get_ha_status()
    assert ha["mode"] == "a-p"
    assert ha["sync_status"] == "out-of-sync"  # checksums differ
    assert len(ha["members"]) == 2

    sessions = await driver.get_firewall_sessions(dst_port=443, protocol="tcp")
    assert len(sessions) == 1
    assert sessions[0]["policy_id"] == 7
    assert sessions[0]["src_ip"] == "10.1.1.10"

    lookup = await driver.lookup_firewall_policy(
        src_ip="10.1.1.10", dst_ip="10.2.2.20", dst_port=443, protocol="tcp", src_interface="lan"
    )
    assert lookup["matched"] is True
    assert lookup["policy_id"] == 7

    tunnels = await driver.get_ipsec_tunnels()
    assert len(tunnels) == 1
    assert tunnels[0]["status"] == "down"
    assert tunnels[0]["remote_gateway"] == "198.51.100.99"

    vips = await driver.get_vips()
    assert vips[0]["mappedip"] == "10.20.1.50"

    svcs = await driver.get_firewall_services()
    assert svcs[0]["tcp_portrange"] == "8443"

    # Also ensure driver factory supports all FortiOS caps including new ones
    from app.devices import registry

    created = registry.create(
        Device(hostname="fw", management_ip="192.0.2.20", vendor="fortinet", platform="fortios")
    )
    assert {
        "vdom.list",
        "ha.status",
        "vpn.ipsec.list",
        "firewall.session.list",
    } <= created.supported_capabilities()
