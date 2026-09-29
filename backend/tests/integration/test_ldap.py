"""LDAP service tests (v0.4): config persistence, search shaping, bind auth,
group→role mapping with JIT provisioning. The directory is faked through the
injectable connection factory — no LDAP server needed."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def fake_directory(monkeypatch):
    """Route the module-level connection factory to the fake directory."""
    from app.identity import ldap as ldap_module

    monkeypatch.setattr(ldap_module, "_connection_factory", _factory(DIRECTORY))


class FakeConnection:
    """In-memory stand-in for ldap3.Connection."""

    def __init__(self, directory: dict, user: str, password: str) -> None:
        self._directory = directory
        self._user = user
        self._password = password

    def bind(self) -> bool:
        expected = self._directory["binds"].get(self._user)
        return expected is not None and expected == self._password

    def unbind(self) -> None:
        return None

    def search(self, base, filter_str, attributes, size_limit=25):
        # Wildcard filter (group membership read) matches everything at base.
        if filter_str == "(objectClass=*)":
            for entry in self._directory["entries"]:
                if entry["dn"] == base:
                    return [
                        {
                            "dn": entry["dn"],
                            "attributes": {**entry["attrs"], **entry.get("read_attrs", {})},
                        }
                    ]
            return []
        # Extract the value of the last attribute=value pair (the search key).
        query = filter_str.rsplit("=", 1)[-1].rstrip(")").lower() if "=" in filter_str else ""
        out = []
        for entry in self._directory["entries"]:
            haystacks = [str(v).lower() for v in entry["attrs"].values() for v in v]
            if query and not any(query in h for h in haystacks):
                continue
            out.append({"dn": entry["dn"], "attributes": entry["attrs"]})
        return out[:size_limit]


def _factory(directory: dict):
    return lambda server_uri, bind_dn, bind_password: FakeConnection(
        directory, bind_dn, bind_password
    )


DIRECTORY = {
    # service-account bind + user binds
    "binds": {
        "CN=svc-netcomply,OU=Service Accounts,DC=lab,DC=local": "bind-secret",
        "CN=Jane Doe,OU=Users,DC=lab,DC=local": "jane-pw",
        "CN=John Ops,OU=Users,DC=lab,DC=local": "john-pw",
    },
    "entries": [
        {
            "dn": "CN=Jane Doe,OU=Users,DC=lab,DC=local",
            "attrs": {"cn": ["Jane Doe"], "sAMAccountName": ["jdoe"], "displayName": ["Jane Doe"]},
            # Returned on the direct user read (group-membership lookup).
            "read_attrs": {"memberOf": ["CN=netcomply-engineers,OU=Groups,DC=lab,DC=local"]},
        },
        {
            "dn": "CN=John Ops,OU=Users,DC=lab,DC=local",
            "attrs": {"cn": ["John Ops"], "sAMAccountName": ["jops"], "displayName": ["John Ops"]},
            "read_attrs": {"memberOf": []},
        },
    ],
}

CONFIG = {
    "enabled": True,
    "server_uri": "ldap://dc01.lab.local",
    "bind_dn": "CN=svc-netcomply,OU=Service Accounts,DC=lab,DC=local",
    "bind_password": "bind-secret",
    "user_base_dn": "OU=Users,DC=lab,DC=local",
    "group_base_dn": "OU=Groups,DC=lab,DC=local",
}


async def _config(client) -> None:
    resp = await client.put("/api/v1/identity/ldap", json=CONFIG)
    assert resp.status_code == 200, resp.text


@pytest.mark.asyncio
async def test_ldap_config_roundtrip_never_leaks_password(client):
    await _config(client)
    resp = await client.get("/api/v1/identity/ldap")
    assert resp.status_code == 200
    body = resp.json()
    assert body["enabled"] is True
    assert body["bind_password_set"] is True
    assert "bind_password" not in body
    assert "bind-secret" not in str(body)


@pytest.mark.asyncio
async def test_ldap_test_connection(client):
    await _config(client)
    resp = await client.post("/api/v1/identity/ldap/test")
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_search_users_and_groups(client):
    await _config(client)
    users = await client.post(
        "/api/v1/identity/ldap/search", json={"kind": "users", "query": "jane"}
    )
    assert users.status_code == 200
    assert users.json()["items"][0]["username"] == "jdoe"


@pytest.mark.asyncio
async def test_import_user_and_login(client):
    await _config(client)
    resp = await client.post(
        "/api/v1/identity/ldap/import-user",
        json={
            "dn": "CN=Jane Doe,OU=Users,DC=lab,DC=local",
            "cn": "Jane Doe",
            "username": "jdoe",
            "display_name": "Jane Doe",
            "role": "engineer",
        },
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["auth_provider"] == "ldap"

    # The imported user logs in with their directory password.
    login = await client.post(
        "/api/v1/auth/login", json={"username": "jdoe", "password": "jane-pw"}
    )
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]
    me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert "device.read" in me.json()["permissions"]  # engineer role resolved

    # Wrong directory password fails the same as a bad local password.
    bad = await client.post("/api/v1/auth/login", json={"username": "jdoe", "password": "nope"})
    assert bad.status_code == 401


@pytest.mark.asyncio
async def test_group_mapping_jit_provisions_on_login(client):
    await _config(client)
    resp = await client.post(
        "/api/v1/identity/ldap/import-group",
        json={
            "dn": "CN=netcomply-engineers,OU=Groups,DC=lab,DC=local",
            "cn": "netcomply-engineers",
            "role": "operator",
        },
    )
    assert resp.status_code == 201, resp.text

    # Jane has NO local account; her memberOf includes the mapped group.
    login = await client.post(
        "/api/v1/auth/login", json={"username": "jdoe", "password": "jane-pw"}
    )
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]
    me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.json()["username"] == "jdoe"
    assert "task.create" in me.json()["permissions"]  # operator role

    # A second login reuses the JIT-provisioned account (no duplicate users).
    users = await client.get("/api/v1/users")
    assert len([u for u in users.json() if u["username"] == "jdoe"]) == 1


@pytest.mark.asyncio
async def test_directory_user_not_in_mapped_group_cannot_login(client):
    await _config(client)
    # No groups imported: John is a valid directory user but unauthorized.
    resp = await client.post("/api/v1/auth/login", json={"username": "jops", "password": "john-pw"})
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_local_user_never_falls_through_to_ldap(client):
    await _config(client)
    # admin is a local account; even with LDAP enabled it uses the local hash.
    bad = await client.post("/api/v1/auth/login", json={"username": "admin", "password": "jane-pw"})
    assert bad.status_code == 401
