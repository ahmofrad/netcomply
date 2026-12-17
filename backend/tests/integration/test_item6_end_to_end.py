"""Postgres integration tests for Item 6: rollbacks, PLAN/VERIFY, Vault, and policies."""

# ruff: noqa: S106 - test fixture credentials only

from __future__ import annotations

import asyncio
import uuid

import pytest
from httpx import AsyncClient

from app.devices.fake.driver import FakeDriver


async def _wait_task(client: AsyncClient, task_id: str) -> dict:
    for _ in range(80):
        resp = await client.get(f"/api/v1/tasks/{task_id}")
        data = resp.json()
        if data["status"] in {"SUCCESS", "PARTIAL", "FAILED", "AWAITING_APPROVAL", "BLOCKED"}:
            return data
        await asyncio.sleep(0.05)
    raise AssertionError(f"Task {task_id} timed out")


@pytest.mark.integration
@pytest.mark.asyncio
async def test_plan_verify_rollbacks_vault_and_multivendor_policies(
    client: AsyncClient, monkeypatch
):
    # 1. Vault-backed credential profile creation (no plaintext/Fernet password stored)
    vault_resp = await client.post(
        "/api/v1/credential-profiles",
        json={
            "name": f"vault-profile-{uuid.uuid4().hex[:6]}",
            "provider": "vault",
            "secret_reference": "network/switch-core",
            "username_hint": "netops-vault",
        },
    )
    assert vault_resp.status_code == 201, vault_resp.text
    vdata = vault_resp.json()
    assert vdata["provider"] == "vault"
    assert vdata["secret_reference"] == "network/switch-core"

    # 2. Fake device with DB credential profile for PLAN, VERIFY, and VLAN Rollback
    cred = (
        await client.post(
            "/api/v1/credential-profiles",
            json={
                "name": f"fake-item6-{uuid.uuid4().hex[:6]}",
                "secret": {"username": "admin", "password": "pw", "enable_secret": None},
            },
        )
    ).json()["id"]
    dev_resp = await client.post(
        "/api/v1/devices",
        json={
            "hostname": "SW-ITEM6-01",
            "management_ip": "10.230.1.1",
            "vendor": "fake",
            "platform": "fake",
            "device_type": "switch",
            "role": "access",
            "transport": {"type": "ssh", "port": 22},
            "credential_profile_id": cred,
        },
    )
    assert dev_resp.status_code == 201, dev_resp.text
    dev_id = dev_resp.json()["id"]

    # 3. PLAN dry-run task builds a ChangePlan with rollback_metadata and completes SUCCESS
    plan_task = await client.post(
        "/api/v1/tasks",
        json={
            "type": "PLAN",
            "targets": {"device_ids": [dev_id]},
            "actions": [
                {"capability": "vlan.create", "parameters": {"vlan_id": 610, "name": "DRYRUN610"}}
            ],
        },
    )
    assert plan_task.status_code == 201, plan_task.text
    pt_id = plan_task.json()["id"]
    pt_done = await _wait_task(client, pt_id)
    assert pt_done["task_type"] == "PLAN"
    assert pt_done["status"] == "SUCCESS", pt_done

    plan_detail = (await client.get(f"/api/v1/tasks/{pt_id}/plan")).json()
    assert plan_detail["items"][0]["status"] == "PLANNED"
    assert plan_detail["items"][0]["rollback"] == {
        "capability": "vlan.delete",
        "vlan_id": 610,
    }

    # 4. VERIFY task executes read checks through runner cleanly
    verify_task = await client.post(
        "/api/v1/tasks",
        json={
            "type": "VERIFY",
            "targets": {"device_ids": [dev_id]},
            "actions": [{"capability": "interface.list", "parameters": {}}],
        },
    )
    assert verify_task.status_code == 201, verify_task.text
    vt_done = await _wait_task(client, verify_task.json()["id"])
    assert vt_done["task_type"] == "VERIFY"
    assert vt_done["status"] == "SUCCESS", vt_done

    # 5. Execute CHANGE vlan.create and trigger 1-click Rollback -> vlan.delete
    change_task = await client.post(
        "/api/v1/tasks",
        json={
            "type": "CHANGE",
            "targets": {"device_ids": [dev_id]},
            "actions": [
                {"capability": "vlan.create", "parameters": {"vlan_id": 615, "name": "ROLLBACK615"}}
            ],
        },
    )
    assert change_task.status_code == 201, change_task.text
    ct_id = change_task.json()["id"]
    ct_await = await _wait_task(client, ct_id)
    assert ct_await["status"] == "AWAITING_APPROVAL", ct_await
    cplan = (await client.get(f"/api/v1/tasks/{ct_id}/plan")).json()
    app_resp = await client.post(
        f"/api/v1/tasks/{ct_id}/approve",
        json={"plan_version": cplan["version"], "comment": "Approve VLAN create"},
    )
    assert app_resp.status_code == 200, app_resp.text
    exec_resp = await client.post(
        f"/api/v1/tasks/{ct_id}/execute",
        json={"plan_version": cplan["version"]},
    )
    assert exec_resp.status_code in {200, 202}, exec_resp.text
    ct_done = await _wait_task(client, ct_id)
    assert ct_done["status"] == "SUCCESS", ct_done

    rb_resp = await client.post(f"/api/v1/tasks/{ct_id}/rollback")
    assert rb_resp.status_code in {200, 201, 202}, rb_resp.text
    rb_task_id = rb_resp.json()["id"]
    rb_await = await _wait_task(client, rb_task_id)
    assert rb_await["status"] == "AWAITING_APPROVAL", rb_await
    rb_plan = (await client.get(f"/api/v1/tasks/{rb_task_id}/plan")).json()
    assert rb_plan["items"][0]["capability"] == "vlan.delete"
    assert rb_plan["items"][0]["resource_id"] == "615"

    # 6. Multi-vendor compliance policy (ntp.get) on FakeDriver
    from app.devices.cisco_ios.services import NetworkServices

    monkeypatch.setattr(
        FakeDriver,
        "get_network_services",
        lambda _self: asyncio.sleep(0, result=NetworkServices(ntp_servers=())),
    )
    pol_resp = await client.post(
        "/api/v1/policies",
        json={
            "name": f"ntp-required-{uuid.uuid4().hex[:6]}",
            "description": "Every managed switch must configure NTP servers",
            "target_selector": {"devices": ["SW-ITEM6-01"]},
            "condition": {"capability": "ntp.get", "parameters": {}},
            "remediation": None,
            "enabled": True,
        },
    )
    assert pol_resp.status_code == 201, pol_resp.text
    pol_id = pol_resp.json()["id"]

    eval_resp = await client.post(f"/api/v1/policies/{pol_id}/evaluate")
    assert eval_resp.status_code == 202, eval_resp.text
    assert eval_resp.json()["findings_count"] == 1
    findings = (await client.get(f"/api/v1/policies/{pol_id}/findings")).json()["items"]
    assert findings[0]["resource_type"] == "ntp"
    assert findings[0]["status"] == "OPEN"

    # Resolve finding when NTP is configured
    monkeypatch.setattr(
        FakeDriver,
        "get_network_services",
        lambda _self: asyncio.sleep(0, result=NetworkServices(ntp_servers=("10.0.0.10",))),
    )
    eval2 = await client.post(f"/api/v1/policies/{pol_id}/evaluate")
    assert eval2.json()["findings_count"] == 0
    findings2 = (await client.get(f"/api/v1/policies/{pol_id}/findings")).json()["items"]
    assert findings2[0]["status"] == "RESOLVED"
