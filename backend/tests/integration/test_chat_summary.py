"""Chat summary integration: assistant message gets an operator-facing
summary after task completion, with deterministic fallback."""

from __future__ import annotations

import asyncio
import itertools
import uuid

import pytest

pytestmark = pytest.mark.integration

# Deterministic per-file IP allocation (session DB persists across tests).
_ips = itertools.count(1)


async def test_assistant_message_updated_with_summary(client):
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"Sum {uuid.uuid4().hex[:8]}", "secret": {"username": "u", "password": "p"}},
    )
    device = await client.post(
        "/api/v1/devices",
        json={
            "hostname": f"SW-SUM-{uuid.uuid4().hex[:4]}",
            "management_ip": f"10.90.{next(_ips)}.1",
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
        json={"content": f"Show me down interfaces on {hostname}"},
    )
    task_id = resp.json()["task"]["id"]
    for _ in range(150):
        task = (await client.get(f"/api/v1/tasks/{task_id}")).json()
        if task["status"] in {"SUCCESS", "PARTIAL", "FAILED"}:
            break
        await asyncio.sleep(0.1)
    assert task["status"] == "SUCCESS"

    messages = (await client.get(f"/api/v1/chat/sessions/{session['id']}/messages")).json()
    assistant = next(m for m in messages if m["role"] == "assistant" and m["task_id"] == task_id)
    # The placeholder text is replaced by an actual result summary.
    assert "created" not in assistant["content"].lower()
    assert "matching interface(s)" in assistant["content"]
    # The summary update is written server-side; re-fetch messages after
    # completion to see the final assistant content.
    fresh = (await client.get(f"/api/v1/chat/sessions/{session['id']}/messages")).json()
    assistant_after = next(m for m in fresh if m["role"] == "assistant" and m["task_id"] == task_id)
    assert "matching interface(s)" in assistant_after["content"]
    # Status comes from the task endpoint (authoritative), not the message.
    final_task = (await client.get(f"/api/v1/tasks/{task_id}")).json()
    assert final_task["status"] == "SUCCESS"
