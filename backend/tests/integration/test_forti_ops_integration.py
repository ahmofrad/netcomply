"""Integration tests for Item 2: multi-VDOM FortiGate, FortiManager, and FortiAnalyzer."""

from __future__ import annotations

import json
import uuid

import httpx
import pytest


@pytest.mark.integration
@pytest.mark.asyncio
async def test_multi_vdom_fortigate_and_fortinet_managers_end_to_end(client, monkeypatch):
    # Create credential profile (API token)
    cred_resp = await client.post(
        "/api/v1/credential-profiles",
        json={
            "name": f"forti-tok-{uuid.uuid4().hex[:6]}",
            "secret": {"username": "token", "password": "tok-value", "enable_secret": None},
        },
    )
    assert cred_resp.status_code in (200, 201), cred_resp.text
    cred_id = cred_resp.json()["id"]

    # Create FortiGate with explicit VDOM
    fg_resp = await client.post(
        "/api/v1/devices",
        json={
            "hostname": "FW-VDOM-01",
            "management_ip": "10.200.1.10",
            "vendor": "fortinet",
            "platform": "fortios",
            "device_type": "firewall",
            "role": "firewall",
            "vdom": "dmz",
            "transport": {"type": "https", "port": 443},
            "credential_profile_id": cred_id,
        },
    )
    assert fg_resp.status_code == 201, fg_resp.text
    fg = fg_resp.json()
    assert fg["vdom"] == "dmz"

    # Create FortiManager and FortiAnalyzer devices
    fmg_resp = await client.post(
        "/api/v1/devices",
        json={
            "hostname": "FMG-01",
            "management_ip": "10.200.1.20",
            "vendor": "fortinet",
            "platform": "fortimanager",
            "device_type": "management",
            "transport": {"type": "https", "port": 443},
            "credential_profile_id": cred_id,
        },
    )
    assert fmg_resp.status_code == 201, fmg_resp.text
    assert fmg_resp.json()["platform"] == "fortimanager"

    faz_resp = await client.post(
        "/api/v1/devices",
        json={
            "hostname": "FAZ-01",
            "management_ip": "10.200.1.30",
            "vendor": "fortinet",
            "platform": "fortianalyzer",
            "device_type": "management",
            "transport": {"type": "https", "port": 443},
            "credential_profile_id": cred_id,
        },
    )
    assert faz_resp.status_code == 201, faz_resp.text
    assert faz_resp.json()["platform"] == "fortianalyzer"

    # Fake HTTP transports wired via driver registry patch
    def fg_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/monitor/system/status":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "results": {"hostname": "FW-VDOM-01", "model": "FG100F"},
                    "serial": "FG100F1",
                    "version": "v7.4.3",
                },
            )
        if request.url.path == "/api/v2/monitor/vpn/ipsec":
            assert request.url.params.get("vdom") == "dmz"
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "results": [
                        {
                            "name": "VPN-HQ",
                            "rgwy": "198.51.100.1",
                            "proxyid": [
                                {
                                    "p2name": "VPN-HQ-P2",
                                    "status": "up",
                                    "incoming_bytes": 100,
                                    "outgoing_bytes": 200,
                                }
                            ],
                        }
                    ],
                },
            )
        if request.url.path == "/api/v2/monitor/system/resource/usage":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "results": {"cpu": [{"current": 9}], "mem": [{"used": 1000, "total": 4000}]},
                },
            )
        return httpx.Response(404, json={"status": "error"})

    def fmg_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        url = (body.get("params") or [{}])[0].get("url", "")
        if url == "/sys/status":
            return httpx.Response(
                200,
                json={
                    "id": body["id"],
                    "result": [
                        {"status": {"code": 0}, "data": {"Hostname": "FMG-01", "Version": "v7.4.3"}}
                    ],
                },
            )
        if url == "/dvmdb/adom":
            return httpx.Response(
                200,
                json={
                    "id": body["id"],
                    "result": [
                        {"status": {"code": 0}, "data": [{"name": "root", "os_ver": "7.4"}]}
                    ],
                },
            )
        return httpx.Response(404)

    def faz_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        url = (body.get("params") or [{}])[0].get("url", "")
        if url == "/sys/status":
            return httpx.Response(
                200,
                json={
                    "id": body["id"],
                    "result": [
                        {"status": {"code": 0}, "data": {"Hostname": "FAZ-01", "Version": "v7.4.3"}}
                    ],
                },
            )
        if url == "/logview/adom/root/logsearch":
            return httpx.Response(
                200,
                json={"id": body["id"], "result": [{"status": {"code": 0}, "data": {"tid": 7}}]},
            )
        if url == "/logview/adom/root/logsearch/7":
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
                                        "time": "10:00:00",
                                        "devname": "FW-VDOM-01",
                                        "srcip": "10.0.0.5",
                                        "dstip": "1.1.1.1",
                                        "action": "accept",
                                        "msg": "traffic ok",
                                    }
                                ],
                            },
                        }
                    ],
                },
            )
        return httpx.Response(404)

    from app.devices import registry as dev_registry
    from app.devices.fortianalyzer.driver import FortiAnalyzerDriver
    from app.devices.fortimanager.driver import FortiManagerDriver
    from app.devices.fortios.driver import FortiOSDriver

    orig_create = dev_registry.create

    def fake_create(device):
        if device.platform == "fortios":
            return FortiOSDriver(transport=httpx.MockTransport(fg_handler))
        if device.platform == "fortimanager":
            return FortiManagerDriver(transport=httpx.MockTransport(fmg_handler))
        if device.platform == "fortianalyzer":
            return FortiAnalyzerDriver(transport=httpx.MockTransport(faz_handler))
        return orig_create(device)

    monkeypatch.setattr(dev_registry, "create", fake_create)

    async def _no_tls_host_key(_host: str, _port: int):
        return None

    monkeypatch.setattr("app.devices.base.tls.get_tls_host_key", _no_tls_host_key)
    monkeypatch.setattr("app.devices.fortios.driver.get_tls_host_key", _no_tls_host_key)
    monkeypatch.setattr("app.devices.fortimanager.driver.get_tls_host_key", _no_tls_host_key)
    monkeypatch.setattr("app.devices.fortianalyzer.driver.get_tls_host_key", _no_tls_host_key)

    import asyncio

    session = (await client.post("/api/v1/chat/sessions")).json()

    async def run_chat(prompt: str) -> tuple[dict, dict]:
        resp = await client.post(
            f"/api/v1/chat/sessions/{session['id']}/messages",
            json={"content": prompt},
        )
        assert resp.status_code == 201, resp.text
        task_id = resp.json()["task"]["id"]
        for _ in range(100):
            task_body = (await client.get(f"/api/v1/tasks/{task_id}")).json()
            if task_body["status"] in ("SUCCESS", "PARTIAL", "FAILED"):
                res_body = (await client.get(f"/api/v1/tasks/{task_id}/results")).json()
                return task_body, res_body
            await asyncio.sleep(0.1)
        raise AssertionError(f"Task {task_id} timed out")

    fg_task, fg_res = await run_chat("Check ipsec vpn on FW-VDOM-01")
    assert fg_task["status"] == "SUCCESS", fg_task
    assert fg_res["items"][0]["result_type"] == "vpn_tunnels"
    assert fg_res["items"][0]["data"]["vpn_tunnels"][0]["vdom"] == "dmz"

    fmg_task, fmg_res = await run_chat("List adoms on FMG-01")
    assert fmg_task["status"] == "SUCCESS", fmg_task
    assert fmg_res["items"][0]["result_type"] == "fmg_adoms"

    faz_task, faz_res = await run_chat("Search traffic logs on FAZ-01")
    assert faz_task["status"] == "SUCCESS", faz_task
    assert faz_res["items"][0]["result_type"] == "faz_logs"
    assert faz_res["items"][0]["data"]["faz_logs"][0]["devname"] == "FW-VDOM-01"

    for did in (fg["id"], fmg_resp.json()["id"], faz_resp.json()["id"]):
        await client.post(f"/api/v1/devices/{did}/disable")
