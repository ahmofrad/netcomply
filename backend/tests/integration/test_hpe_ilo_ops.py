"""HPE ProLiant iLO integration tests: API create, health read, and power write flow.

Uses httpx.MockTransport instead of a live iLO. No network device is contacted.
"""

# ruff: noqa: S106 - test fixture credentials only

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest

pytestmark = pytest.mark.integration


async def _wait(client, task_id: str, states: set[str], timeout_seconds: float = 20.0) -> dict:
    body: dict = {}
    for _ in range(int(timeout_seconds * 10)):
        body = (await client.get(f"/api/v1/tasks/{task_id}")).json()
        if body["status"] in states:
            return body
        await asyncio.sleep(0.1)
    raise AssertionError(f"Task {task_id} stuck at {body.get('status')}")


class _FakeIlo:
    def __init__(self) -> None:
        self.power_state = "On"
        self.resets: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/redfish/v1/Systems/1/":
            return httpx.Response(
                200,
                json={
                    "Id": "1",
                    "Manufacturer": "HPE",
                    "Model": "ProLiant DL380 Gen10",
                    "SerialNumber": "CZJ1234567",
                    "PowerState": self.power_state,
                    "BiosVersion": "U30 v2.80",
                    "Status": {"Health": "OK", "State": "Enabled"},
                    "MemorySummary": {"Status": {"HealthRollup": "OK"}},
                    "ProcessorSummary": {"Status": {"HealthRollup": "OK"}},
                    "Actions": {
                        "#ComputerSystem.Reset": {
                            "target": "/redfish/v1/Systems/1/Actions/ComputerSystem.Reset"
                        }
                    },
                },
            )
        if path == "/redfish/v1/Systems/1/Actions/ComputerSystem.Reset":
            import json

            body = json.loads(request.content) if request.content else {}
            reset_type = body.get("ResetType", "")
            self.resets.append(reset_type)
            if reset_type == "GracefulShutdown":
                self.power_state = "Off"
            elif reset_type == "On":
                self.power_state = "On"
            return httpx.Response(204)
        if path == "/redfish/v1/Managers/1/":
            return httpx.Response(200, json={"Id": "1", "FirmwareVersion": "2.78"})
        if path == "/redfish/v1/Chassis/1/":
            return httpx.Response(200, json={"Id": "1"})
        if path == "/redfish/v1/Chassis/1/Power/":
            return httpx.Response(
                200,
                json={
                    "PowerControl": [{"PowerConsumedWatts": 210}],
                    "PowerSupplies": [
                        {"Name": "PS1", "Status": {"Health": "OK", "State": "Enabled"}}
                    ],
                },
            )
        if path == "/redfish/v1/Chassis/1/Thermal/":
            return httpx.Response(200, json={"Temperatures": []})
        if path == "/redfish/v1/Systems/1/EthernetInterfaces/":
            return httpx.Response(
                200,
                json={"Members": [{"@odata.id": "/redfish/v1/Systems/1/EthernetInterfaces/1/"}]},
            )
        if path == "/redfish/v1/Systems/1/EthernetInterfaces/1/":
            return httpx.Response(
                200,
                json={
                    "Id": "1",
                    "Description": "NIC Port 1",
                    "InterfaceEnabled": True,
                    "LinkStatus": "LinkUp",
                    "SpeedMbps": 1000,
                    "Status": {"State": "Enabled", "Health": "OK"},
                },
            )
        return httpx.Response(404, json={"error": {"message": "not found"}})


async def test_create_server_device_accepts_ilo_https(client):
    resp = await client.post(
        "/api/v1/devices",
        json={
            "hostname": f"SRV-ILO-{uuid.uuid4().hex[:6]}",
            "management_ip": f"10.44.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}",
            "vendor": "hpe",
            "platform": "ilo",
            "device_type": "server",
            "role": "server",
            "transport": {"type": "https", "port": 443},
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["vendor"] == "hpe"
    assert body["platform"] == "ilo"
    assert body["device_type"] == "server"
    assert body["role"] == "server"


async def test_ilo_health_read_and_power_off_approval_flow(client, monkeypatch):
    from app.devices import registry as dev_registry
    from app.devices.hpe_ilo.driver import HpeIloDriver

    fake = _FakeIlo()

    async def no_sleep(_seconds: float) -> None:
        return None

    orig_create = dev_registry.create

    def fake_create(device):
        if device.platform == "ilo":
            return HpeIloDriver(
                transport=httpx.MockTransport(fake.handler),
                sleep=no_sleep,
                power_timeout_seconds=2,
                power_poll_seconds=0.01,
            )
        return orig_create(device)

    monkeypatch.setattr(dev_registry, "create", fake_create)

    async def no_hk(_host: str, _port: int):
        return None

    monkeypatch.setattr("app.devices.hpe_ilo.driver.get_tls_host_key", no_hk)

    cred = (
        await client.post(
            "/api/v1/credential-profiles",
            json={
                "name": f"ilo-{uuid.uuid4().hex[:6]}",
                "secret": {"username": "ilo-user", "password": "secret"},
            },
        )
    ).json()["id"]
    suffix = uuid.uuid4().hex[:6]
    created = await client.post(
        "/api/v1/devices",
        json={
            "hostname": f"SRV-OPS-{suffix}",
            "management_ip": f"10.45.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}",
            "vendor": "hpe",
            "platform": "ilo",
            "device_type": "server",
            "role": "server",
            "transport": {"type": "https", "port": 443},
            "credential_profile_id": cred,
        },
    )
    assert created.status_code == 201, created.text
    device_id = created.json()["id"]

    # Read health through the standard OBSERVE task.
    read_task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "OBSERVE",
                "targets": {"device_ids": [device_id]},
                "actions": [{"capability": "system.get_health", "parameters": {}}],
            },
        )
    ).json()
    read_final = await _wait(client, read_task["id"], {"SUCCESS", "FAILED"})
    assert read_final["status"] == "SUCCESS", read_final.get("error_message")
    results = (await client.get(f"/api/v1/tasks/{read_task['id']}/results")).json()
    health = results["items"][0]["data"]["health"]
    assert health["health"] == "OK"
    assert health["power_state"] == "On"
    assert health["model"] == "ProLiant DL380 Gen10"

    # Power off: plan -> approval -> execute -> verify.
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "CHANGE",
                "targets": {"device_ids": [device_id]},
                "actions": [{"capability": "server.power_off", "parameters": {}}],
            },
        )
    ).json()
    planned = await _wait(client, task["id"], {"AWAITING_APPROVAL", "FAILED"})
    assert planned["status"] == "AWAITING_APPROVAL", planned
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    item = plan["items"][0]
    assert item["status"] == "PLANNED"
    assert item["proposed"] == {"power_state": "Off"}
    assert item["rollback"] == {"capability": "server.power_on"}
    assert plan["risk"] == "HIGH"

    approved = await client.post(
        f"/api/v1/tasks/{task['id']}/approve",
        json={"plan_version": plan["version"], "comment": "approved for test"},
    )
    assert approved.status_code == 200, approved.text
    executed = await client.post(f"/api/v1/tasks/{task['id']}/execute")
    assert executed.status_code == 202, executed.text
    final = await _wait(client, task["id"], {"SUCCESS", "PARTIAL", "FAILED"})
    assert final["status"] == "SUCCESS", final
    after = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    assert after["items"][0]["status"] == "VERIFIED"
    assert fake.resets == ["GracefulShutdown"]
    assert fake.power_state == "Off"


async def test_protected_server_power_off_is_blocked_in_plan(client, monkeypatch):
    from app.devices import registry as dev_registry
    from app.devices.hpe_ilo.driver import HpeIloDriver

    fake = _FakeIlo()

    async def no_sleep(_seconds: float) -> None:
        return None

    orig_create = dev_registry.create

    def fake_create(device):
        if device.platform == "ilo":
            return HpeIloDriver(
                transport=httpx.MockTransport(fake.handler),
                sleep=no_sleep,
                power_timeout_seconds=2,
                power_poll_seconds=0.01,
            )
        return orig_create(device)

    monkeypatch.setattr(dev_registry, "create", fake_create)

    async def no_hk(_host: str, _port: int):
        return None

    monkeypatch.setattr("app.devices.hpe_ilo.driver.get_tls_host_key", no_hk)

    cred = (
        await client.post(
            "/api/v1/credential-profiles",
            json={
                "name": f"ilo-{uuid.uuid4().hex[:6]}",
                "secret": {"username": "ilo-user", "password": "secret"},
            },
        )
    ).json()["id"]
    created = await client.post(
        "/api/v1/devices",
        json={
            "hostname": f"SRV-PROT-{uuid.uuid4().hex[:6]}",
            "management_ip": f"10.46.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}",
            "vendor": "hpe",
            "platform": "ilo",
            "device_type": "server",
            "role": "server",
            "transport": {"type": "https", "port": 443},
            "credential_profile_id": cred,
            "protected": True,
            "protected_reason": "production database server",
        },
    )
    assert created.status_code == 201, created.text
    task = (
        await client.post(
            "/api/v1/tasks",
            json={
                "type": "CHANGE",
                "targets": {"device_ids": [created.json()["id"]]},
                "actions": [{"capability": "server.power_off", "parameters": {}}],
            },
        )
    ).json()
    planned = await _wait(client, task["id"], {"AWAITING_APPROVAL", "FAILED"})
    assert planned["status"] == "AWAITING_APPROVAL"
    plan = (await client.get(f"/api/v1/tasks/{task['id']}/plan")).json()
    item = plan["items"][0]
    assert item["status"] == "BLOCKED"
    assert "protected" in item["reason"].lower()
    assert fake.resets == []
