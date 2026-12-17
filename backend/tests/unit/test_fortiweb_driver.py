"""Unit tests for FortiWeb WAF REST driver (reads, cert expiry, writes, auth)."""

# ruff: noqa: S501, S106, S107 - mock transports and fake credentials in tests

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from app.core.errors import AuthenticationFailedError
from app.devices import registry
from app.devices.base.driver import ConnectionTarget
from app.devices.fortiweb.driver import FortiWebDriver
from app.models.inventory import Device


def _secret(username: str = "token", password: str = "waf-tok") -> SimpleNamespace:
    return SimpleNamespace(username=username, password=password, enable_secret=None)


def _target() -> ConnectionTarget:
    return ConnectionTarget(
        host="192.0.2.50",
        port=443,
        platform="fortiweb",
        device_id="waf-1",
        hostname="WAF-EDGE-01",
    )


@pytest.mark.asyncio
async def test_fortiweb_token_login_fallback_and_reads():
    future_date = (datetime.now(UTC) + timedelta(days=90)).strftime("%Y-%m-%d")
    soon_date = (datetime.now(UTC) + timedelta(days=10)).strftime("%Y-%m-%d")
    expired_date = (datetime.now(UTC) - timedelta(days=5)).strftime("%Y-%m-%d")

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v2.0/user/login":
            return httpx.Response(200, json={"token": "session-tok-456"})
        if path == "/api/v2.0/system/status":
            if request.headers.get("authorization") != "Bearer session-tok-456":
                return httpx.Response(401, json={"error": "unauth"})
            return httpx.Response(
                200,
                json={
                    "results": {
                        "hostname": "WAF-EDGE-01",
                        "model": "FortiWeb-1000E",
                        "serial": "FV1KE00001",
                        "version": "v7.4.2",
                        "build": 1024,
                        "uptime": 86400,
                        "system_time": "2026-12-16 12:00:00",
                        "timezone": "UTC",
                    }
                },
            )
        if path == "/api/v2.0/system/status.performance":
            return httpx.Response(
                200, json={"results": {"cpu": 23, "memory_total": 16000000, "memory_used": 6000000}}
            )
        if path == "/api/v2.0/cmdb/system/network.interface":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {"name": "port1", "status": "up", "link_status": "up", "speed": 1000},
                        {"name": "port2", "status": "down", "link_status": "down"},
                    ]
                },
            )
        if path == "/api/v2.0/cmdb/server-policy/vserver":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "name": "VS-PORTAL",
                            "ip": "203.0.113.100",
                            "interface": "port1",
                            "status": "enable",
                            "ssl": "enable",
                        }
                    ]
                },
            )
        if path == "/api/v2.0/cmdb/server-policy/server-pool":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "name": "POOL-API",
                            "type": "reverse-proxy",
                            "lb-algo": "round-robin",
                            "sz_pserver_list": [
                                {
                                    "id": "1",
                                    "ip": "10.50.1.10",
                                    "port": 443,
                                    "status": "enable",
                                    "health": "up",
                                },
                                {
                                    "id": "2",
                                    "ip": "10.50.1.11",
                                    "port": 443,
                                    "status": "disable",
                                    "health": "down",
                                },
                            ],
                        }
                    ]
                },
            )
        if path == "/api/v2.0/cmdb/server-policy/policy":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "name": "POL-API-PROD",
                            "status": "enable",
                            "vserver": "VS-PORTAL",
                            "service-pool": "POOL-API",
                            "web-protection-profile": "Inline Standard",
                            "monitor-mode": "disable",
                        }
                    ]
                },
            )
        if path == "/api/v2.0/cmdb/system/certificate.local":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "name": "cert-ok",
                            "subject": "CN=api.example.com",
                            "valid-to": future_date,
                        },
                        {
                            "name": "cert-soon",
                            "subject": "CN=portal.example.com",
                            "valid-to": soon_date,
                        },
                        {
                            "name": "cert-exp",
                            "subject": "CN=legacy.example.com",
                            "valid-to": expired_date,
                        },
                    ]
                },
            )
        if path == "/api/v2.0/log/attack":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "date": "2026-12-16",
                            "time": "12:01:00",
                            "src": "198.51.100.77",
                            "http_host": "api.example.com",
                            "http_url": "/login?token=abc123",
                            "policy": "POL-API-PROD",
                            "action": "Alert_Deny",
                            "main_type": "SQL Injection",
                            "severity": "High",
                        }
                    ]
                },
            )
        if path == "/api/v2.0/cmdb/waf/ip-list":
            return httpx.Response(
                200,
                json={"results": [{"id": "1", "ip": "198.51.100.77", "type": "black-ip"}]},
            )
        if path == "/api/v2.0/cmdb/system/ha":
            return httpx.Response(
                200, json={"results": {"mode": "active-passive", "group-name": "WAF-HA"}}
            )
        if path == "/api/v2.0/system/status.ha":
            return httpx.Response(
                200,
                json={
                    "results": {
                        "sync_status": "in-sync",
                        "members": [{"hostname": "WAF-1", "role": "primary"}],
                    }
                },
            )
        return httpx.Response(404)

    driver = FortiWebDriver(transport=httpx.MockTransport(handler))
    await driver.open(_target(), _secret(username="admin", password="pw"))
    facts = await driver.get_facts()
    assert facts.platform == "fortiweb"
    assert facts.serial_number == "FV1KE00001"

    res = await driver.get_resources()
    assert res.cpu_5_sec_pct == 23

    vs = await driver.list_waf_virtual_servers()
    assert vs[0]["name"] == "VS-PORTAL"

    pools = await driver.list_waf_server_pools()
    assert pools[0]["member_count"] == 2
    assert pools[0]["healthy_count"] == 1

    policies = await driver.get_waf_policies()
    assert policies[0]["name"] == "POL-API-PROD"

    certs = await driver.list_waf_certs()
    statuses = {c["name"]: c["status"] for c in certs}
    assert statuses == {"cert-ok": "valid", "cert-soon": "expiring_soon", "cert-exp": "expired"}

    attacks = await driver.get_waf_attack_logs(action="Alert_Deny")
    assert len(attacks) == 1
    assert attacks[0]["attack_type"] == "SQL Injection"

    iplist = await driver.get_waf_ip_list("default")
    assert iplist[0]["ip"] == "198.51.100.77"

    ha = await driver.get_ha_status()
    assert ha["mode"] == "active-passive"
    assert ha["sync_status"] == "in-sync"
    await driver.close()

    # Registry check
    created = registry.create(
        Device(
            hostname="waf",
            management_ip="192.0.2.50",
            vendor="fortinet",
            platform="fortiweb",
            transport_type="https",
        )
    )
    assert isinstance(created, FortiWebDriver)


@pytest.mark.asyncio
async def test_fortiweb_writes_and_auth_error():
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.path == "/api/v2.0/system/status":
            if request.headers.get("authorization") != "Bearer good":
                return httpx.Response(401)
            return httpx.Response(200, json={"results": {"hostname": "WAF"}})
        return httpx.Response(200, json={"results": {}})

    driver = FortiWebDriver(transport=httpx.MockTransport(handler))
    with pytest.raises(AuthenticationFailedError):
        await driver.open(_target(), _secret(username="token", password="bad"))

    await driver.open(_target(), _secret(username="token", password="good"))
    await driver.set_waf_pool_member_status("POOL-API", "1", "maintain")
    await driver.add_waf_ip_list_entry("default", "203.0.113.5", "black-ip")
    await driver.remove_waf_ip_list_entry("default", "1")
    await driver.set_waf_policy_status("POL-API-PROD", False)
    assert ("PUT", "/api/v2.0/cmdb/server-policy/server-pool/pserver-list") in calls
    assert ("POST", "/api/v2.0/cmdb/waf/ip-list") in calls
    assert ("DELETE", "/api/v2.0/cmdb/waf/ip-list") in calls
    assert ("PUT", "/api/v2.0/cmdb/server-policy/policy/POL-API-PROD") in calls
    await driver.close()


def test_netbox_maps_fortiweb_to_waf():
    from app.inventory.netbox_import import _mapping, normalize_candidates

    row = {
        "name": "WAF-EDGE-01",
        "primary_ip4": {"address": "10.210.1.10/24"},
        "device_type": {"model": "FortiWeb-1000F", "manufacturer": {"name": "Fortinet"}},
        "platform": {"slug": "fortiweb"},
        "role": {"slug": "firewall"},
    }
    assert len(normalize_candidates([row])) == 1
    mapped = _mapping(row)
    assert mapped.vendor == "fortinet"
    assert mapped.platform == "fortiweb"
    assert mapped.device_type == "waf"
    assert mapped.transport.type == "https"
    assert mapped.transport.port == 443
