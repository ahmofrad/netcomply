"""Integration tests for FortiWeb WAF reads, safety guards, approvals, and verification."""

# ruff: noqa: S106 - test credentials only

from __future__ import annotations

import asyncio
import json
import uuid

import httpx
import pytest


@pytest.mark.integration
@pytest.mark.asyncio
async def test_fortiweb_waf_reads_writes_safety_and_rollback(client, monkeypatch):
    # Create credential profile
    cred_resp = await client.post(
        "/api/v1/credential-profiles",
        json={
            "name": f"waf-tok-{uuid.uuid4().hex[:6]}",
            "secret": {"username": "token", "password": "waf-tok", "enable_secret": None},
        },
    )
    assert cred_resp.status_code == 201, cred_resp.text
    cred_id = cred_resp.json()["id"]

    # Create FortiWeb WAF device
    waf_resp = await client.post(
        "/api/v1/devices",
        json={
            "hostname": "WAF-PROD-01",
            "management_ip": "10.210.1.10",
            "vendor": "fortinet",
            "platform": "fortiweb",
            "device_type": "waf",
            "role": "firewall",
            "transport": {"type": "https", "port": 443},
            "credential_profile_id": cred_id,
        },
    )
    assert waf_resp.status_code == 201, waf_resp.text
    waf_id = waf_resp.json()["id"]

    # Stateful fake FortiWeb backend behind MockTransport
    pool_members = [
        {"id": "1", "ip": "10.50.0.10", "port": 443, "status": "enable", "health": "up"},
        {"id": "2", "ip": "10.50.0.11", "port": 443, "status": "enable", "health": "up"},
    ]
    ip_list = [{"id": "10", "ip": "198.51.100.5", "type": "black-ip"}]

    def waf_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v2.0/system/status":
            return httpx.Response(
                200,
                json={
                    "results": {
                        "hostname": "WAF-PROD-01",
                        "model": "FortiWeb-1000F",
                        "version": "v7.4.2",
                    }
                },
            )
        if path == "/api/v2.0/cmdb/server-policy/server-pool":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "name": "POOL-WEB",
                            "type": "reverse-proxy",
                            "lb-algo": "round-robin",
                            "sz_pserver_list": list(pool_members),
                        }
                    ]
                },
            )
        if (
            path == "/api/v2.0/cmdb/server-policy/server-pool/pserver-list"
            and request.method == "PUT"
        ):
            sub = request.url.params.get("sub_mkey")
            body = json.loads(request.content)
            for m in pool_members:
                if m["id"] == sub:
                    m["status"] = body["status"]
                    m["health"] = "up" if body["status"] == "enable" else "down"
            return httpx.Response(200, json={"results": {}})
        if path == "/api/v2.0/cmdb/waf/ip-list":
            if request.method == "GET":
                return httpx.Response(200, json={"results": list(ip_list)})
            if request.method == "POST":
                body = json.loads(request.content)
                ip_list.append(
                    {"id": str(len(ip_list) + 20), "ip": body["ip"], "type": body["type"]}
                )
                return httpx.Response(200, json={"results": {}})
            if request.method == "DELETE":
                sub = request.url.params.get("sub_mkey")
                ip_list[:] = [e for e in ip_list if e["id"] != sub]
                return httpx.Response(200, json={"results": {}})
        if path == "/api/v2.0/cmdb/system/certificate.local":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {"name": "portal-cert", "subject": "CN=portal", "valid-to": "2025-01-01"}
                    ]
                },
            )
        return httpx.Response(404)

    from app.devices import registry as dev_registry
    from app.devices.fortiweb.driver import FortiWebDriver

    orig_create = dev_registry.create

    def fake_create(device):
        if device.platform == "fortiweb":
            return FortiWebDriver(transport=httpx.MockTransport(waf_handler))
        return orig_create(device)

    monkeypatch.setattr(dev_registry, "create", fake_create)

    async def no_hk(_host: str, _port: int):
        return None

    monkeypatch.setattr("app.devices.base.tls.get_tls_host_key", no_hk)
    monkeypatch.setattr("app.devices.fortiweb.driver.get_tls_host_key", no_hk)

    # 1. Read task via chat (SSL certs -> expired_count aggregate)
    sess = (await client.post("/api/v1/chat/sessions")).json()
    cert_msg = await client.post(
        f"/api/v1/chat/sessions/{sess['id']}/messages",
        json={"content": "Check expiring ssl certs on WAF-PROD-01"},
    )
    assert cert_msg.status_code == 201, cert_msg.text
    cert_tid = cert_msg.json()["task"]["id"]
    for _ in range(50):
        t = (await client.get(f"/api/v1/tasks/{cert_tid}")).json()
        if t["status"] in ("SUCCESS", "PARTIAL", "FAILED"):
            break
        await asyncio.sleep(0.1)
    assert t["status"] == "SUCCESS"
    cert_res = (await client.get(f"/api/v1/tasks/{cert_tid}/results")).json()
    assert cert_res["items"][0]["result_type"] == "waf_certs"
    assert cert_res["items"][0]["data"]["waf_certs"][0]["status"] == "expired"

    # 2. Write task: place 10.50.0.10 into maintenance (approved + verified + rollback metadata)
    plan_resp = await client.post(
        "/api/v1/tasks",
        json={
            "type": "CHANGE",
            "targets": {"device_ids": [waf_id]},
            "actions": [
                {
                    "capability": "waf.server_pool.set_member_status",
                    "parameters": {
                        "pool_name": "POOL-WEB",
                        "member_ip": "10.50.0.10",
                        "status": "maintain",
                    },
                }
            ],
        },
    )
    assert plan_resp.status_code == 201, plan_resp.text
    wtid = plan_resp.json()["id"]
    plan = None
    for _ in range(50):
        tb = (await client.get(f"/api/v1/tasks/{wtid}")).json()
        if tb["status"] == "AWAITING_APPROVAL":
            plan = (await client.get(f"/api/v1/tasks/{wtid}/plan")).json()
            break
        assert tb["status"] != "FAILED", tb
        await asyncio.sleep(0.1)
    assert plan is not None
    assert plan["items"][0]["status"] == "PLANNED"
    assert plan["items"][0]["rollback"]["parameters"]["status"] == "enable"

    approve_resp = await client.post(
        f"/api/v1/tasks/{wtid}/approve",
        json={"plan_version": plan["version"], "comment": "ok"},
    )
    assert approve_resp.status_code == 200, approve_resp.text
    exec_resp = await client.post(f"/api/v1/tasks/{wtid}/execute")
    assert exec_resp.status_code == 202, exec_resp.text
    for _ in range(50):
        tb = (await client.get(f"/api/v1/tasks/{wtid}")).json()
        if tb["status"] in ("SUCCESS", "PARTIAL", "FAILED"):
            break
        await asyncio.sleep(0.1)
    assert tb["status"] == "SUCCESS", tb
    assert pool_members[0]["status"] == "maintain"

    # 3. Last-healthy-member safety block: disabling the only healthy member MUST block
    block_resp = await client.post(
        "/api/v1/tasks",
        json={
            "type": "CHANGE",
            "targets": {"device_ids": [waf_id]},
            "actions": [
                {
                    "capability": "waf.server_pool.set_member_status",
                    "parameters": {
                        "pool_name": "POOL-WEB",
                        "member_ip": "10.50.0.11",
                        "status": "disable",
                    },
                }
            ],
        },
    )
    assert block_resp.status_code == 201, block_resp.text
    btid = block_resp.json()["id"]
    for _ in range(50):
        tb = (await client.get(f"/api/v1/tasks/{btid}")).json()
        if tb["status"] in ("AWAITING_APPROVAL", "FAILED"):
            bplan = (await client.get(f"/api/v1/tasks/{btid}/plan")).json()
            break
        await asyncio.sleep(0.1)
    assert bplan["items"][0]["status"] == "BLOCKED"
    assert "only healthy active member" in bplan["items"][0]["reason"]

    # 4. Management IP blacklist safety block
    mgmt_blk = await client.post(
        "/api/v1/tasks",
        json={
            "type": "CHANGE",
            "targets": {"device_ids": [waf_id]},
            "actions": [
                {
                    "capability": "waf.ip_list.add",
                    "parameters": {
                        "list_name": "default",
                        "ip": "10.210.1.10",
                        "entry_type": "black-ip",
                    },
                }
            ],
        },
    )
    assert mgmt_blk.status_code == 201, mgmt_blk.text
    mtid = mgmt_blk.json()["id"]
    for _ in range(50):
        tb = (await client.get(f"/api/v1/tasks/{mtid}")).json()
        if tb["status"] in ("AWAITING_APPROVAL", "FAILED"):
            mplan = (await client.get(f"/api/v1/tasks/{mtid}/plan")).json()
            break
        await asyncio.sleep(0.1)
    assert mplan["items"][0]["status"] == "BLOCKED"
    assert "management IP" in mplan["items"][0]["reason"]

    await client.post(f"/api/v1/devices/{waf_id}/disable")
