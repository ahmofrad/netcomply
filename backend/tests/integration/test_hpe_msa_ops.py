"""HPE MSA storage integration tests: device create, read-only capabilities, permissions.

Uses httpx.MockTransport instead of a live MSA array. No storage device is contacted.
"""

# ruff: noqa: S106 - test fixture credentials only

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest

pytestmark = pytest.mark.integration

_SUCCESS = {
    "response-type": "success",
    "response-type-numeric": "0",
    "return-code": "0",
}


def _prop_xml(props: dict[str, str]) -> str:
    return "".join(f'<PROPERTY name="{key}">{value}</PROPERTY>' for key, value in props.items())


def _xml(props: dict[str, str], rows: list[dict[str, str]] | None = None) -> str:
    wrapper = _prop_xml({**_SUCCESS, **props})
    if rows is None:
        return f"<RESPONSE><OBJECT>{wrapper}</OBJECT></RESPONSE>"
    nested = "".join(f"<OBJECT>{_prop_xml(row)}</OBJECT>" for row in rows)
    return f"<RESPONSE><OBJECT>{wrapper}{nested}</OBJECT></RESPONSE>"


async def _wait(client, task_id: str, states: set[str], timeout_seconds: float = 20.0) -> dict:
    body: dict = {}
    for _ in range(int(timeout_seconds * 10)):
        body = (await client.get(f"/api/v1/tasks/{task_id}")).json()
        if body["status"] in states:
            return body
        await asyncio.sleep(0.1)
    raise AssertionError(f"Task {task_id} stuck at {body.get('status')}")


class _FakeMsa:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []
        self.write_commands: list[str] = []
        self.current_key = "sess-1"
        self.issued = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append((request.method, path))
        if path == "/api/login":
            self.issued += 1
            self.current_key = f"sess-{self.issued}"
            return httpx.Response(200, text=_xml({"sessionKey": self.current_key}))
        if path == "/api/login/exit":
            return httpx.Response(200, text=_xml({}))
        if path.startswith("/api/show/"):
            command = path.rsplit("/", 1)[-1]
            if not command.isalpha():
                self.write_commands.append(command)
                return httpx.Response(400, text="write not allowed")
            if request.headers.get("sessionkey") != self.current_key:
                return httpx.Response(401, text="session expired")
            if command == "system":
                return httpx.Response(
                    200,
                    text=_xml(
                        {
                            "name": "msa-lab",
                            "vendor-name": "HPE",
                            "product-id": "HPE MSA 2050 SAN",
                            "midplane-serial-number": "2M12345678",
                            "health": "OK",
                            "health-reason": "",
                            "enclosures": "2",
                        }
                    ),
                )
            if command == "controllers":
                return httpx.Response(
                    200,
                    text=_xml(
                        {},
                        [
                            {
                                "controller-id": "A",
                                "status": "Operational",
                                "serial-number": "SN-A",
                                "fw-version": "GL225P001",
                            },
                            {
                                "controller-id": "B",
                                "status": "Operational",
                                "serial-number": "SN-B",
                                "fw-version": "GL225P001",
                            },
                        ],
                    ),
                )
            if command == "enclosures":
                return httpx.Response(
                    200,
                    text=_xml(
                        {},
                        [
                            {
                                "enclosure-id": "0A",
                                "model": "HPE MSA 2050",
                                "serial-number": "ENC-A",
                                "health": "OK",
                                "status": "Operational",
                            }
                        ],
                    ),
                )
            if command == "pools":
                return httpx.Response(
                    200,
                    text=_xml(
                        {},
                        [
                            {
                                "name": "A",
                                "serial-number": "POOL-A",
                                "total-size": "5.4TB",
                                "available-size": "2.1TB",
                                "health": "OK",
                                "status": "Online",
                                "disks": "12",
                                "volumes": "1",
                            }
                        ],
                    ),
                )
            if command == "volumes":
                return httpx.Response(
                    200,
                    text=_xml(
                        {},
                        [
                            {
                                "name": "VOL1",
                                "pool": "A",
                                "size": "1.0TB",
                                "health": "OK",
                                "status": "Available",
                            }
                        ],
                    ),
                )
            if command == "disks":
                return httpx.Response(
                    200,
                    text=_xml(
                        {},
                        [
                            {
                                "id": "0.1",
                                "enclosure": "0A",
                                "slot": "1",
                                "model": "ST1000",
                                "serial-number": "DISK1",
                                "size": "1.0TB",
                                "usage": "Member",
                                "health": "OK",
                                "status": "Operational",
                            }
                        ],
                    ),
                )
        return httpx.Response(404, text="not found")


def _patch_driver(monkeypatch, fake: _FakeMsa) -> None:
    from app.devices import registry as dev_registry
    from app.devices.hpe_msa.driver import HpeMsaDriver

    orig_create = dev_registry.create

    def fake_create(device):
        if device.platform == "msa":
            return HpeMsaDriver(transport=httpx.MockTransport(fake.handler))
        return orig_create(device)

    monkeypatch.setattr(dev_registry, "create", fake_create)

    async def no_hk(_host: str, _port: int):
        return None

    monkeypatch.setattr("app.devices.hpe_msa.driver.get_tls_host_key", no_hk)


async def _create_msa_device(client, *, role: str = "storage") -> str:
    cred = (
        await client.post(
            "/api/v1/credential-profiles",
            json={
                "name": f"msa-{uuid.uuid4().hex[:6]}",
                "secret": {"username": "monitor", "password": "secret"},
            },
        )
    ).json()["id"]
    created = await client.post(
        "/api/v1/devices",
        json={
            "hostname": f"MSA-OPS-{uuid.uuid4().hex[:6]}",
            "management_ip": f"10.47.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}",
            "vendor": "hpe",
            "platform": "msa",
            "device_type": "storage",
            "role": role,
            "transport": {"type": "https", "port": 443},
            "credential_profile_id": cred,
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["vendor"] == "hpe"
    assert body["platform"] == "msa"
    assert body["device_type"] == "storage"
    assert body["role"] == "storage"
    return body["id"]


async def test_create_storage_device_accepts_msa_https(client):
    device_id = await _create_msa_device(client)
    fetched = (await client.get(f"/api/v1/devices/{device_id}")).json()
    assert fetched["platform"] == "msa"
    assert fetched["transport"] == {"type": "https", "port": 443}


async def test_msa_reads_only_and_rejects_storage_writes(client, monkeypatch):
    fake = _FakeMsa()
    _patch_driver(monkeypatch, fake)
    device_id = await _create_msa_device(client)

    results_by_capability: dict[str, dict] = {}
    for capability in (
        "device.get_facts",
        "storage.get_health",
        "storage.list_pools",
        "storage.list_volumes",
        "storage.list_disks",
    ):
        task = (
            await client.post(
                "/api/v1/tasks",
                json={
                    "type": "OBSERVE",
                    "targets": {"device_ids": [device_id]},
                    "actions": [{"capability": capability, "parameters": {}}],
                },
            )
        ).json()
        final = await _wait(client, task["id"], {"SUCCESS", "FAILED"})
        assert final["status"] == "SUCCESS", (capability, final.get("error_message"))
        result = (await client.get(f"/api/v1/tasks/{task['id']}/results")).json()["items"][0]
        results_by_capability[capability] = result["data"]

    facts = results_by_capability["device.get_facts"]["facts"]
    assert facts["vendor"] == "hpe"
    assert facts["platform"] == "msa"
    assert facts["model"] == "HPE MSA 2050 SAN"
    assert facts["serial_number"] == "2M12345678"
    assert facts["os_version"] == "GL225P001"

    health = results_by_capability["storage.get_health"]["health"]
    assert health["health"] == "OK"
    assert health["disks_total"] == 1
    assert health["disks_failed"] == 0
    assert health["pools_total"] == 1
    assert health["volumes_total"] == 1

    pools = results_by_capability["storage.list_pools"]["pools"]
    assert pools[0]["name"] == "A"
    assert pools[0]["total_capacity"] == "5.4TB"
    assert results_by_capability["storage.list_volumes"]["volumes"][0]["name"] == "VOL1"
    assert results_by_capability["storage.list_disks"]["disks"][0]["serial_number"] == "DISK1"

    # Audit trail exists for the read task.
    audit = (
        await client.get(f"/api/v1/audit-events?task_id={task['id']}")
    ).json()
    event_types = {row["event_type"] for row in audit["items"]}
    assert "task.created" in event_types
    assert "execution.completed" in event_types

    # No write path or non-GET request was sent to the array.
    assert fake.write_commands == []
    assert all(method == "GET" for method, _ in fake.requests)
    for _, path in fake.requests:
        assert path.startswith("/api/show/") or path.startswith("/api/login")
        if path.startswith("/api/show/"):
            assert path.rsplit("/", 1)[-1] in {
                "system",
                "controllers",
                "enclosures",
                "pools",
                "volumes",
                "disks",
            }

    # Storage write capabilities do not exist; the request is rejected.
    rejected = await client.post(
        "/api/v1/tasks",
        json={
            "type": "OBSERVE",
            "targets": {"device_ids": [device_id]},
            "actions": [{"capability": "storage.create_volume", "parameters": {}}],
        },
    )
    assert rejected.status_code in {400, 422}, rejected.text


async def test_storage_permissions_allow_operator_reads_and_deny_viewer_tasks(
    client, monkeypatch
):
    fake = _FakeMsa()
    _patch_driver(monkeypatch, fake)
    device_id = await _create_msa_device(client)

    suffix = uuid.uuid4().hex[:6]
    for username, role in ((f"msa-view-{suffix}", "viewer"), (f"msa-op-{suffix}", "operator")):
        created = await client.post(
            "/api/v1/users",
            json={"username": username, "password": "test-password-123", "roles": [role]},
        )
        assert created.status_code == 201, created.text

    viewer_login = (
        await client.post(
            "/api/v1/auth/login",
            json={"username": f"msa-view-{suffix}", "password": "test-password-123"},
        )
    ).json()["access_token"]
    viewer_headers = {"Authorization": f"Bearer {viewer_login}"}
    viewer_me = (await client.get("/api/v1/auth/me", headers=viewer_headers)).json()
    assert {
        "storage.get_health",
        "storage.list_pools",
        "storage.list_volumes",
        "storage.list_disks",
    }.issubset(set(viewer_me["permissions"]))
    viewer_task = await client.post(
        "/api/v1/tasks",
        headers=viewer_headers,
        json={
            "type": "OBSERVE",
            "targets": {"device_ids": [device_id]},
            "actions": [{"capability": "storage.list_pools", "parameters": {}}],
        },
    )
    assert viewer_task.status_code == 403

    operator_login = (
        await client.post(
            "/api/v1/auth/login",
            json={"username": f"msa-op-{suffix}", "password": "test-password-123"},
        )
    ).json()["access_token"]
    operator_headers = {"Authorization": f"Bearer {operator_login}"}
    operator_task = await client.post(
        "/api/v1/tasks",
        headers=operator_headers,
        json={
            "type": "OBSERVE",
            "targets": {"device_ids": [device_id]},
            "actions": [{"capability": "storage.list_pools", "parameters": {}}],
        },
    )
    assert operator_task.status_code == 201, operator_task.text
    final = await _wait(client, operator_task.json()["id"], {"SUCCESS", "FAILED"})
    assert final["status"] == "SUCCESS", final.get("error_message")
