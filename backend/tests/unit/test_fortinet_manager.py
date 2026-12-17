"""Unit tests for FortiManager & FortiAnalyzer JSON-RPC client and drivers."""

# ruff: noqa: S106, S107 - test fixture credentials only

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from app.devices import registry
from app.devices.base.driver import ConnectionTarget
from app.devices.fortianalyzer.driver import FortiAnalyzerDriver
from app.devices.fortimanager.driver import FortiManagerDriver
from app.models.inventory import Device


def _secret(username: str = "api_admin", password: str = "secret") -> SimpleNamespace:
    return SimpleNamespace(username=username, password=password, enable_secret=None)


@pytest.mark.asyncio
async def test_fortimanager_driver_jsonrpc_session_and_reads():
    calls: list[tuple[str, str]] = []
    expired_once = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal expired_once
        body = json.loads(request.content)
        param = (body.get("params") or [{}])[0]
        url = param.get("url", "")
        method = body.get("method", "")
        calls.append((method, url))

        if url == "/sys/login/user":
            return httpx.Response(
                200,
                json={
                    "id": body["id"],
                    "session": "fmg-sess-1",
                    "result": [{"status": {"code": 0, "message": "OK"}}],
                },
            )
        if url == "/sys/logout":
            return httpx.Response(200, json={"id": body["id"], "result": [{"status": {"code": 0}}]})
        if url == "/sys/status":
            return httpx.Response(
                200,
                json={
                    "id": body["id"],
                    "result": [
                        {
                            "status": {"code": 0},
                            "data": {
                                "Hostname": "FMG-CORE",
                                "Platform Full Name": "FortiManager-VM64",
                                "Serial Number": "FMG-VMTM0001",
                                "Version": "v7.4.3-build2480",
                            },
                        }
                    ],
                },
            )
        if url == "/dvmdb/adom":
            # Simulate session expiry once to verify automatic re-login.
            if not expired_once:
                expired_once = True
                return httpx.Response(
                    200,
                    json={
                        "id": body["id"],
                        "result": [{"status": {"code": -11, "message": "Session expired"}}],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "id": body["id"],
                    "result": [
                        {
                            "status": {"code": 0},
                            "data": [{"name": "root", "os_ver": "7.4", "mr": 4, "state": 1}],
                        }
                    ],
                },
            )
        if url == "/dvmdb/adom/root/device":
            return httpx.Response(
                200,
                json={
                    "id": body["id"],
                    "result": [
                        {
                            "status": {"code": 0},
                            "data": [
                                {
                                    "name": "FW-HQ-01",
                                    "hostname": "FW-HQ-01",
                                    "ip": "10.0.0.10",
                                    "sn": "FG180F001",
                                    "platform_str": "FortiGate-1800F",
                                    "os_ver": "7.2",
                                    "conn_status": 1,
                                    "conf_status": 1,
                                    "vdom": [{"name": "root"}, {"name": "dmz"}],
                                }
                            ],
                        }
                    ],
                },
            )
        if url == "/pm/pkg/adom/root":
            return httpx.Response(
                200,
                json={
                    "id": body["id"],
                    "result": [
                        {
                            "status": {"code": 0},
                            "data": [
                                {
                                    "name": "default",
                                    "type": "pkg",
                                    "scope member": [{"name": "FW-HQ-01", "vdom": "root"}],
                                }
                            ],
                        }
                    ],
                },
            )
        if url == "/pm/config/adom/root/pkg/default/firewall/policy":
            return httpx.Response(
                200,
                json={
                    "id": body["id"],
                    "result": [
                        {
                            "status": {"code": 0},
                            "data": [
                                {
                                    "policyid": 100,
                                    "name": "Permit-Web",
                                    "status": "enable",
                                    "action": "accept",
                                    "srcintf": ["lan"],
                                    "dstintf": ["wan1"],
                                    "srcaddr": ["all"],
                                    "dstaddr": ["all"],
                                    "service": ["HTTPS"],
                                    "utm-status": "enable",
                                    "av-profile": ["default"],
                                }
                            ],
                        }
                    ],
                },
            )
        if url == "/securityconsole/install/preview":
            return httpx.Response(
                200,
                json={
                    "id": body["id"],
                    "result": [
                        {
                            "status": {"code": 0},
                            "data": {
                                "cli_preview": "config firewall policy\nedit 100\nnext\nend",
                                "status": "ok",
                            },
                        }
                    ],
                },
            )
        return httpx.Response(404)

    driver = FortiManagerDriver(transport=httpx.MockTransport(handler))
    await driver.open(
        ConnectionTarget(
            host="192.0.2.30",
            port=443,
            platform="fortimanager",
            device_id="fmg1",
            hostname="FMG-CORE",
        ),
        _secret(),
    )
    facts = await driver.get_facts()
    assert facts.hostname == "FMG-CORE"
    assert facts.platform == "fortimanager"

    adoms = await driver.list_adoms()
    assert adoms == [{"name": "root", "os_ver": "7.4", "mr": 4, "state": 1, "desc": ""}]
    assert calls.count(("exec", "/sys/login/user")) == 2  # initial + re-login on -11

    devs = await driver.list_managed_devices("root")
    assert devs[0]["vdoms"] == ["root", "dmz"]

    pkgs = await driver.list_packages("root")
    assert pkgs[0]["scope_targets"] == ["FW-HQ-01:root"]

    pols = await driver.get_firewall_policies(adom="root")
    assert pols[0]["policy_id"] == 100
    assert pols[0]["av_profile"] == "default"

    prev = await driver.install_preview(adom="root", device="FW-HQ-01", vdom="root")
    assert "config firewall policy" in prev["preview_text"]

    await driver.close()
    assert ("exec", "/sys/logout") in calls


@pytest.mark.asyncio
async def test_fortianalyzer_driver_logsearch_and_registry():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        param = (body.get("params") or [{}])[0]
        url = param.get("url", "")
        if url == "/sys/status":
            return httpx.Response(
                200,
                json={
                    "id": body["id"],
                    "result": [
                        {
                            "status": {"code": 0},
                            "data": {
                                "Hostname": "FAZ-CORE",
                                "Platform Full Name": "FortiAnalyzer-VM64",
                                "Serial Number": "FAZ-VMTM0002",
                                "Version": "v7.4.3",
                            },
                        }
                    ],
                },
            )
        if url == "/dvmdb/adom/root/device":
            return httpx.Response(
                200,
                json={
                    "id": body["id"],
                    "result": [
                        {
                            "status": {"code": 0},
                            "data": [
                                {
                                    "name": "FW-HQ-01",
                                    "ip": "10.0.0.10",
                                    "sn": "FG180F001",
                                    "conn_status": 1,
                                    "log_status": 1,
                                }
                            ],
                        }
                    ],
                },
            )
        if url == "/logview/adom/root/logsearch":
            return httpx.Response(
                200,
                json={"id": body["id"], "result": [{"status": {"code": 0}, "data": {"tid": 999}}]},
            )
        if url == "/logview/adom/root/logsearch/999":
            return httpx.Response(
                200,
                json={
                    "id": body["id"],
                    "result": [
                        {
                            "status": {"code": 0},
                            "data": {
                                "percentage": 100,
                                "data": [
                                    {
                                        "date": "2026-12-16",
                                        "time": "12:01:00",
                                        "devname": "FW-HQ-01",
                                        "srcip": "10.1.1.10",
                                        "dstip": "203.0.113.5",
                                        "dstport": 443,
                                        "service": "HTTPS",
                                        "action": "deny",
                                        "policyid": 0,
                                        "level": "notice",
                                        "msg": "Denied by implicit policy",
                                    }
                                ],
                            },
                        }
                    ],
                },
            )
        return httpx.Response(404)

    driver = FortiAnalyzerDriver(transport=httpx.MockTransport(handler))
    await driver.open(
        ConnectionTarget(
            host="192.0.2.40",
            port=443,
            platform="fortianalyzer",
            device_id="faz1",
            hostname="FAZ-CORE",
        ),
        _secret(username="token", password="faz-token"),
    )
    facts = await driver.get_facts()
    assert facts.hostname == "FAZ-CORE"

    devs = await driver.list_logging_devices("root")
    assert devs[0]["name"] == "FW-HQ-01"

    logs = await driver.search_logs(adom="root", logtype="traffic", filter_expr="srcip==10.1.1.10")
    assert len(logs) == 1
    assert logs[0]["action"] == "deny"
    assert logs[0]["srcip"] == "10.1.1.10"

    sys_logs = await driver.get_logs(count=5)
    assert len(sys_logs) == 1
    assert sys_logs[0].facility == "FW-HQ-01"
    await driver.close()

    # Registry checks for both platforms
    fmg = registry.create(
        Device(
            hostname="fmg",
            management_ip="192.0.2.30",
            vendor="fortinet",
            platform="fortimanager",
            transport_type="https",
        )
    )
    faz = registry.create(
        Device(
            hostname="faz",
            management_ip="192.0.2.40",
            vendor="fortinet",
            platform="fortianalyzer",
            transport_type="https",
        )
    )
    assert isinstance(fmg, FortiManagerDriver)
    assert isinstance(faz, FortiAnalyzerDriver)
