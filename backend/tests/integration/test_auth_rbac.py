"""Auth + RBAC enforcement tests (SECURITY.md §5-§6, TESTING.md §25).

Default test client is an authenticated admin (see conftest). These tests
exercise the negative space: no token, bad password, wrong role, disabled user,
capability permission enforcement.
"""

from __future__ import annotations

import itertools
import uuid

import pytest

pytestmark = pytest.mark.integration

# Deterministic per-file IP allocation (session DB persists across tests).
_ips = itertools.count(1)


async def _login(client, username: str, password: str) -> str:
    resp = await client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def _with_token(client, token: str):
    client.headers["Authorization"] = f"Bearer {token}"
    return client


async def _create_user(client, username: str, roles: list[str]) -> None:
    resp = await client.post(
        "/api/v1/users",
        json={"username": username, "password": "passw0rd!23", "roles": roles},
    )
    assert resp.status_code == 201, resp.text


async def test_login_success_and_me(client):
    token = await _login(client, "admin", "netcomply-dev")
    assert token
    me = await client.get("/api/v1/auth/me")
    assert me.status_code == 200
    body = me.json()
    assert body["username"] == "admin"
    assert "task.approve" in body["permissions"]
    assert "cli.show" in body["permissions"]


async def test_login_bad_password(client):
    resp = await client.post(
        "/api/v1/auth/login", json={"username": "admin", "password": "wrong-password"}
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "AUTHENTICATION_FAILED"


async def test_unauthenticated_denied(unauthed_client):
    resp = await unauthed_client.get("/api/v1/devices")
    assert resp.status_code == 401
    create = await unauthed_client.post(
        "/api/v1/devices",
        json={"hostname": "X", "management_ip": "10.1.1.1", "vendor": "fake", "platform": "fake"},
    )
    assert create.status_code == 401


async def test_viewer_cannot_create_device(client):
    username = f"viewer-{uuid.uuid4().hex[:6]}"
    await _create_user(client, username, ["viewer"])
    token = await _login(client, username, "passw0rd!23")
    client.headers["Authorization"] = f"Bearer {token}"
    try:
        resp = await client.post(
            "/api/v1/devices",
            json={
                "hostname": f"SW-RBAC-{uuid.uuid4().hex[:4]}",
                "management_ip": "10.77.1.1",
                "vendor": "fake",
                "platform": "fake",
            },
        )
        assert resp.status_code == 403
        assert resp.json()["error"]["code"] == "PERMISSION_DENIED"
        # ...but can read inventory.
        assert (await client.get("/api/v1/devices")).status_code == 200
    finally:
        await _restore_admin(client)


async def test_operator_denied_cli_show_capability(client):
    """cli.show is not in the operator permission set (SECURITY.md §11)."""
    username = f"operator-{uuid.uuid4().hex[:6]}"
    await _create_user(client, username, ["operator"])
    token = await _login(client, username, "passw0rd!23")

    profile = await client.post(
        "/api/v1/credential-profiles",
        json={"name": f"RBAC {uuid.uuid4().hex[:6]}", "secret": {"username": "u", "password": "p"}},
    )
    device = await client.post(
        "/api/v1/devices",
        json={
            "hostname": f"SW-CLI-{uuid.uuid4().hex[:4]}",
            "management_ip": f"10.77.2.{next(_ips)}",
            "vendor": "fake",
            "platform": "fake",
            "credential_profile_id": profile.json()["id"],
        },
    )
    assert device.status_code == 201  # operator cannot create devices; do it as admin
    client.headers["Authorization"] = f"Bearer {token}"
    try:
        session = await client.post("/api/v1/chat/sessions")
        assert session.status_code == 201  # operators can create tasks
        resp = await client.post(
            f"/api/v1/chat/sessions/{session.json()['id']}/messages",
            json={"content": f"Run show version on {device.json()['hostname']}"},
        )
        task_id = resp.json()["task"]["id"]
        import asyncio

        for _ in range(100):
            task = (await client.get(f"/api/v1/tasks/{task_id}")).json()
            if task["status"] in {"SUCCESS", "FAILED"}:
                break
            await asyncio.sleep(0.1)
        assert task["status"] == "FAILED"
        assert task["error_code"] == "PERMISSION_DENIED"
    finally:
        await _restore_admin(client)


async def test_engineer_cannot_approve(client):
    username = f"engineer-{uuid.uuid4().hex[:6]}"
    await _create_user(client, username, ["engineer"])
    token = await _login(client, username, "passw0rd!23")
    client.headers["Authorization"] = f"Bearer {token}"
    try:
        resp = await client.post(
            "/api/v1/tasks/00000000-0000-0000-0000-000000000000/approve",
            json={"plan_version": 1},
        )
        assert resp.status_code == 403
    finally:
        await _restore_admin(client)


async def test_disabled_user_token_rejected(client):
    username = f"disabled-{uuid.uuid4().hex[:6]}"
    await _create_user(client, username, ["engineer"])
    token = await _login(client, username, "passw0rd!23")
    # Disable the account; the previously issued token must stop working.
    list_resp = await client.get("/api/v1/users")
    user_id = next(u["id"] for u in list_resp.json() if u["username"] == username)
    await client.post(f"/api/v1/users/{user_id}/disable")
    client.headers["Authorization"] = f"Bearer {token}"
    try:
        resp = await client.get("/api/v1/devices")
        assert resp.status_code == 401
    finally:
        await _restore_admin(client)


async def test_enable_restores_sign_in(client):
    username = f"reenable-{uuid.uuid4().hex[:6]}"
    await _create_user(client, username, ["engineer"])
    list_resp = await client.get("/api/v1/users")
    user_id = next(u["id"] for u in list_resp.json() if u["username"] == username)
    assert (await client.post(f"/api/v1/users/{user_id}/disable")).status_code == 200
    resp = await client.post(f"/api/v1/users/{user_id}/enable")
    assert resp.status_code == 200, resp.text
    assert resp.json()["enabled"] is True
    # Old tokens stay dead, but the account can sign in again.
    await _login(client, username, "passw0rd!23")
    await _restore_admin(client)


async def test_admin_can_change_roles_and_reset_password(client):
    username = f"editable-{uuid.uuid4().hex[:6]}"
    await _create_user(client, username, ["viewer"])
    users = (await client.get("/api/v1/users")).json()
    user_id = next(u["id"] for u in users if u["username"] == username)

    resp = await client.patch(
        f"/api/v1/users/{user_id}", json={"roles": ["engineer"], "password": "n3w-passw0rd!"}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["roles"] == ["engineer"]
    await _login(client, username, "n3w-passw0rd!")

    events = (
        await client.get("/api/v1/audit-events", params={"event_type": "user.updated"})
    ).json()
    assert any(
        (event.get("metadata") or {}).get("username") == username for event in events["items"]
    )
    await _restore_admin(client)


async def test_password_reset_invalidates_old_tokens(client):
    username = f"rotate-{uuid.uuid4().hex[:6]}"
    await _create_user(client, username, ["engineer"])
    old_token = await _login(client, username, "passw0rd!23")
    users = (await client.get("/api/v1/users")).json()
    user_id = next(u["id"] for u in users if u["username"] == username)

    reset = await client.patch(f"/api/v1/users/{user_id}", json={"password": "n3w-passw0rd!"})
    assert reset.status_code == 200, reset.text

    client.headers["Authorization"] = f"Bearer {old_token}"
    try:
        assert (await client.get("/api/v1/devices")).status_code == 401
    finally:
        await _restore_admin(client)
    await _login(client, username, "n3w-passw0rd!")
    await _restore_admin(client)


async def test_admin_cannot_change_own_roles(client):
    me = (await client.get("/api/v1/auth/me")).json()
    resp = await client.patch(f"/api/v1/users/{me['id']}", json={"roles": ["viewer"]})
    assert resp.status_code == 422


async def test_user_disable_and_enable_are_audited(client):
    username = f"audited-{uuid.uuid4().hex[:6]}"
    await _create_user(client, username, ["viewer"])
    users = (await client.get("/api/v1/users")).json()
    user_id = next(u["id"] for u in users if u["username"] == username)
    await client.post(f"/api/v1/users/{user_id}/disable")
    await client.post(f"/api/v1/users/{user_id}/enable")
    for event_type in ("user.disabled", "user.enabled"):
        events = (
            await client.get("/api/v1/audit-events", params={"event_type": event_type})
        ).json()
        assert any(
            (event.get("metadata") or {}).get("username") == username
            for event in events["items"]
        ), f"missing {event_type} audit event"


async def test_admin_cannot_disable_self(client):
    me = (await client.get("/api/v1/auth/me")).json()
    resp = await client.post(f"/api/v1/users/{me['id']}/disable")
    assert resp.status_code == 422


async def _restore_admin(client):
    token = await _login(client, "admin", "netcomply-dev")
    client.headers["Authorization"] = f"Bearer {token}"
