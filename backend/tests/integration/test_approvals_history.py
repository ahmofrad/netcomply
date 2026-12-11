"""Approvals history endpoint test: decision + approver identity + task context."""

from __future__ import annotations

import asyncio
import itertools
import uuid

import pytest

pytestmark = pytest.mark.integration

# Deterministic per-file IP allocation (session DB persists across tests).
_ips = itertools.count(1)


async def test_approvals_history_includes_approver(client):
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"AH {uuid.uuid4().hex[:8]}", "secret": {"username": "u", "password": "p"}},
    )
    device = await client.post(
        "/api/v1/devices",
        json={
            "hostname": f"SW-AH-{uuid.uuid4().hex[:4]}",
            "management_ip": f"10.95.{next(_ips)}.1",
            "vendor": "fake",
            "platform": "fake",
            "device_type": "switch",
            "site": {"name": "HQ", "create": True},
            "role": "access",
            "credential_profile_id": profile.json()["id"],
        },
    )
    hostname = device.json()["hostname"]
    session = (await client.post("/api/v1/chat/sessions")).json()
    resp = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json={"content": f"Shutdown Gi1/0/15 on {hostname}"},
    )
    task_id = resp.json()["task"]["id"]
    for _ in range(100):
        task = (await client.get(f"/api/v1/tasks/{task_id}")).json()
        if task["status"] == "AWAITING_APPROVAL":
            break
        await asyncio.sleep(0.1)
    plan = (await client.get(f"/api/v1/tasks/{task_id}/plan")).json()
    await client.post(
        f"/api/v1/tasks/{task_id}/approve",
        json={"plan_version": plan["version"], "comment": "looks good"},
    )

    history = (await client.get("/api/v1/approvals")).json()
    entry = next(i for i in history["items"] if i["task_id"] == task_id)
    assert entry["decision"] == "APPROVED"
    assert entry["comment"] == "looks good"
    assert entry["approver"] == "admin"
    assert entry["plan_version"] == 1
    assert hostname in entry["task_prompt"]
