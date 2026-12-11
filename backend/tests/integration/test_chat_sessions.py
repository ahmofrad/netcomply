"""Chat session management: pagination, titles, archive (delete)."""

from __future__ import annotations

import asyncio
import itertools
import uuid

import pytest

pytestmark = pytest.mark.integration

# Deterministic per-file IP allocation (session DB persists across tests).
_ips = itertools.count(1)


async def _device(client, hostname: str, ip: str) -> None:
    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"CS {uuid.uuid4().hex[:8]}", "secret": {"username": "u", "password": "p"}},
    )
    resp = await client.post(
        "/api/v1/devices",
        json={
            "hostname": hostname,
            "management_ip": ip,
            "vendor": "fake",
            "platform": "fake",
            "device_type": "switch",
            "credential_profile_id": profile.json()["id"],
        },
    )
    assert resp.status_code == 201, resp.text


async def test_sessions_pagination(client):
    ids = []
    for _ in range(3):
        resp = await client.post("/api/v1/chat/sessions")
        ids.append(resp.json()["id"])

    page1 = (await client.get("/api/v1/chat/sessions", params={"limit": 2, "offset": 0})).json()
    assert len(page1["items"]) == 2
    assert page1["page"]["total"] >= 3
    assert page1["page"]["limit"] == 2

    page2 = (await client.get("/api/v1/chat/sessions", params={"limit": 2, "offset": 2})).json()
    assert page2["page"]["offset"] == 2
    seen = {i["id"] for i in page1["items"]}
    assert not seen & {i["id"] for i in page2["items"]}


async def test_session_title_generated_after_first_message(client):
    await _device(client, f"SW-TTL-{uuid.uuid4().hex[:4]}", f"10.94.{next(_ips)}.1")
    session = (await client.post("/api/v1/chat/sessions")).json()
    hostname = (await client.get("/api/v1/devices", params={"search": "SW-TTL"})).json()["items"][
        0
    ]["hostname"]
    await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        json={"content": f"Show me down interfaces on {hostname}"},
    )
    # Title generation runs in the background; give it a moment.
    for _ in range(50):
        sessions = (await client.get("/api/v1/chat/sessions")).json()
        entry = next(s for s in sessions["items"] if s["id"] == session["id"])
        if entry["title"]:
            break
        await asyncio.sleep(0.1)
    assert entry["title"]  # mock title: first words of the request
    assert "Show me down interfaces" in entry["title"]


async def test_rename_session(client):
    session = (await client.post("/api/v1/chat/sessions")).json()
    resp = await client.patch(
        f"/api/v1/chat/sessions/{session['id']}", json={"title": "Port audit HQ"}
    )
    assert resp.status_code == 200
    assert resp.json()["title"] == "Port audit HQ"
    sessions = (await client.get("/api/v1/chat/sessions")).json()
    entry = next(s for s in sessions["items"] if s["id"] == session["id"])
    assert entry["title"] == "Port audit HQ"


async def test_delete_session_archives_it(client):
    session = (await client.post("/api/v1/chat/sessions")).json()
    resp = await client.delete(f"/api/v1/chat/sessions/{session['id']}")
    assert resp.status_code == 204
    sessions = (await client.get("/api/v1/chat/sessions")).json()
    assert not any(s["id"] == session["id"] for s in sessions["items"])
    # Messages remain retrievable (audit preserved).
    msgs = (await client.get(f"/api/v1/chat/sessions/{session['id']}/messages")).json()
    assert msgs == []


async def test_list_shows_only_the_callers_sessions(client):
    username = f"chat-owner-{uuid.uuid4().hex[:6]}"
    created = await client.post(
        "/api/v1/users",
        json={"username": username, "password": "passw0rd!23", "roles": ["engineer"]},
    )
    assert created.status_code == 201, created.text
    admin_session = (await client.post("/api/v1/chat/sessions")).json()

    login = await client.post(
        "/api/v1/auth/login", json={"username": username, "password": "passw0rd!23"}
    )
    assert login.status_code == 200, login.text
    client.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
    try:
        listed = (await client.get("/api/v1/chat/sessions", params={"limit": 100})).json()
        assert not any(item["id"] == admin_session["id"] for item in listed["items"])
    finally:
        admin = await client.post(
            "/api/v1/auth/login", json={"username": "admin", "password": "netcomply-dev"}
        )
        client.headers["Authorization"] = f"Bearer {admin.json()['access_token']}"


async def test_archived_sessions_are_listed_separately(client):
    session = (await client.post("/api/v1/chat/sessions")).json()
    await client.delete(f"/api/v1/chat/sessions/{session['id']}")
    archived = (
        await client.get("/api/v1/chat/sessions", params={"limit": 100, "archived": "true"})
    ).json()
    assert any(item["id"] == session["id"] for item in archived["items"])
    active = (await client.get("/api/v1/chat/sessions", params={"limit": 100})).json()
    assert not any(item["id"] == session["id"] for item in active["items"])


async def test_restore_session_undoes_delete(client):
    session = (await client.post("/api/v1/chat/sessions")).json()
    await client.delete(f"/api/v1/chat/sessions/{session['id']}")
    resp = await client.post(f"/api/v1/chat/sessions/{session['id']}/restore")
    assert resp.status_code == 200, resp.text
    assert resp.json()["id"] == session["id"]
    sessions = (await client.get("/api/v1/chat/sessions")).json()
    assert any(s["id"] == session["id"] for s in sessions["items"])

