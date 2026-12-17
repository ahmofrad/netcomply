"""End-to-end tests for multi-round cross-device agent_loop and conversational Q&A."""

from __future__ import annotations

import asyncio
import itertools
import uuid

import pytest
from sqlalchemy import select

pytestmark = pytest.mark.integration

_ips = itertools.count(1)


async def _device(client, hostname: str, ip: str, role: str = "access") -> str:
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={
            "name": f"AIOps {uuid.uuid4().hex[:8]}",
            "secret": {"username": "u", "password": "p"},
        },
    )
    assert profile.status_code == 201, profile.text
    resp = await client.post(
        "/api/v1/devices",
        json={
            "hostname": hostname,
            "management_ip": ip,
            "vendor": "fake",
            "platform": "fake",
            "device_type": "switch",
            "role": role,
            "credential_profile_id": profile.json()["id"],
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _wait_terminal(client, task_id: str, timeout_seconds: float = 15.0) -> dict:
    for _ in range(int(timeout_seconds * 10)):
        resp = await client.get(f"/api/v1/tasks/{task_id}")
        body = resp.json()
        if body["status"] in {"SUCCESS", "PARTIAL", "FAILED", "CANCELLED", "UNSUPPORTED"}:
            return body
        await asyncio.sleep(0.1)
    raise AssertionError(f"Task {task_id} did not finish within {timeout_seconds}s")


async def test_multi_round_cross_device_agent_loop_surfaces_in_chat(client):
    suffix = uuid.uuid4().hex[:6]
    core = f"SW-CORE-{suffix}"
    access = f"SW-ACC-{suffix}"
    await _device(client, core, f"10.210.{next(_ips)}.1", role="core")
    await _device(client, access, f"10.210.{next(_ips)}.1", role="access")

    session = (await client.post("/api/v1/chat/sessions")).json()
    resp = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json={"content": f"Where is IP 10.10.1.21 on {core}?"},
    )
    assert resp.status_code == 201, resp.text
    task = resp.json()["task"]
    assert task is not None

    final = await _wait_terminal(client, task["id"])
    assert final["status"] == "SUCCESS"

    # Follow-ups linked via parent_task_id and exposed via ?include_followups=true.
    res = (await client.get(f"/api/v1/tasks/{task['id']}/results?include_followups=true")).json()
    assert res["items"][0]["result_type"] == "arp_entries"
    assert len(res["followups"]) >= 2
    caps = [cap for f in res["followups"] for cap in f["capabilities"]]
    assert "mac.list" in caps
    assert "interface.summary" in caps

    from app.database.session import get_sessionmaker
    from app.models.tasks import Task

    async with get_sessionmaker()() as db:
        children = (
            (await db.execute(select(Task).where(Task.parent_task_id == uuid.UUID(task["id"]))))
            .scalars()
            .all()
        )
        assert len(children) >= 2
        assert all(c.source == "agent_loop" for c in children)

    # Chat message carries synthesized answer + followup_tasks metadata.
    messages = (await client.get(f"/api/v1/chat/sessions/{session['id']}/messages")).json()
    assistant = next(m for m in messages if m["role"] == "assistant" and m["task_id"] == task["id"])
    assert "Follow-up round 1:" in assistant["content"]
    assert "84b8.02aa.bb01" in assistant["content"]
    assert assistant["metadata"]["followup_tasks"]


async def test_conversational_qa_answers_without_creating_task(client):
    suffix = uuid.uuid4().hex[:6]
    sw = f"SW-QA-{suffix}"
    await _device(client, sw, f"10.211.{next(_ips)}.1")
    session = (await client.post("/api/v1/chat/sessions")).json()

    first = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json={"content": f"Show me down interfaces on {sw}"},
    )
    assert first.status_code == 201
    await _wait_terminal(client, first.json()["task"]["id"])

    # Ask an analytical follow-up over existing session results.
    qa = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json={"content": "Explain the previous results"},
    )
    assert qa.status_code == 201, qa.text
    body = qa.json()
    assert body["task"] is None
    assert body["assistant_message"]["task_id"] is None
    assert "matching interface(s)" in body["assistant_message"]["content"]
    assert body["assistant_message"]["metadata"]["mode"] == "answer"

    # Ask about capabilities without targeting a device.
    caps_qa = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json={"content": "What capabilities do you support?"},
    )
    assert caps_qa.status_code == 201
    assert caps_qa.json()["task"] is None
    assert "registered capabilities" in caps_qa.json()["assistant_message"]["content"]

    audit = (await client.get("/api/v1/audit-events?limit=50")).json()
    assert any(e["event_type"] == "chat.answered" for e in audit["items"])
