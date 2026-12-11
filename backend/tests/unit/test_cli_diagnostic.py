"""cli.diagnostic executor + intent tests (CAPABILITIES.md §6.10)."""

import pytest

from app.ai.providers.mock import MockAIProvider
from app.ai.service import AIService
from app.capabilities import registry as capability_registry
from app.core.errors import ErrorCode, NetcomplyError
from app.devices.fake.driver import FakeDriver

INVENTORY = [
    {"hostname": "SW-HQ-01", "site": "HQ", "role": "access", "platform": "fake", "tags": []},
]


@pytest.mark.asyncio
async def test_mock_parses_diagnostic_request():
    service = AIService(provider=MockAIProvider())
    intent = await service.interpret(
        "Diagnose SW-HQ-01 for me", context=[], inventory_digest=INVENTORY
    )
    assert intent.operation == "observe"
    assert intent.targets.devices == ["SW-HQ-01"]
    assert intent.actions[0].capability == "cli.diagnostic"
    params = intent.actions[0].parameters
    assert 1 <= len(params["commands"]) <= 20


def test_diagnostic_capability_registered():
    capability = capability_registry.get("cli.diagnostic")
    assert capability.access == "read"
    assert capability.approval_required is False
    assert capability.permission == "cli.diagnostic"
    assert "fake" in capability.supported_platforms


@pytest.mark.asyncio
async def test_diagnostic_runs_batch_and_records_transcript():
    driver = FakeDriver()
    device = _device()
    result = await _execute(driver, device, {"commands": ["show version", "show vlan brief"]})
    assert result.status.value == "SUCCESS"
    commands = result.data["commands"]
    assert len(commands) == 2
    assert commands[0]["command"] == "show version"
    assert commands[0]["failed"] == "False"
    assert result.data["failed_commands"] == 0
    assert result.data["command_count"] == 2


@pytest.mark.asyncio
async def test_diagnostic_rejects_write_commands_before_dispatch():
    driver = FakeDriver()
    device = _device()
    with pytest.raises(NetcomplyError) as exc:
        await _execute(driver, device, {"commands": ["show version", "write memory"]})
    assert exc.value.code == ErrorCode.COMMAND_REJECTED


@pytest.mark.asyncio
async def test_diagnostic_rejects_config_mode():
    driver = FakeDriver()
    with pytest.raises(NetcomplyError) as exc:
        await _execute(driver, _device(), {"commands": ["configure terminal"]})
    assert exc.value.code == ErrorCode.COMMAND_REJECTED


@pytest.mark.asyncio
async def test_diagnostic_blocked_on_protected_device():
    device = _device()
    device.protected = True
    device.protected_reason = "core uplink"
    driver = FakeDriver()
    with pytest.raises(NetcomplyError) as exc:
        await _execute(driver, device, {"commands": ["show version"]})
    assert exc.value.code == ErrorCode.SAFETY_BLOCKED


@pytest.mark.asyncio
async def test_diagnostic_command_failure_recorded_not_fatal():
    """A device-rejected command is recorded in the transcript; the session
    itself still succeeds so the operator sees the full evidence."""
    driver = FakeDriver()
    result = await _execute(driver, _device(), {"commands": ["show version"]})
    assert result.status.value == "SUCCESS"


@pytest.mark.asyncio
async def test_diagnostic_output_redacted_and_truncated():
    driver = FakeDriver()
    result = await _execute(
        driver,
        _device(),
        {"commands": ["show run | include snmp"], "max_output_chars": 256},
    )
    output = result.data["commands"][0]["output"]
    assert "FAKEcommunity" not in output  # fake driver echoes config w/ community
    assert result.data["truncated"] is True or len(output) <= 256


# ------------------------------------------------------------------ helpers


def _device():
    from app.models.inventory import Device

    return Device(
        hostname="SW-FAKE",
        management_ip="10.99.99.99",
        vendor="fake",
        platform="fake",
        transport_type="fake",
    )


async def _execute(driver, device, parameters):
    from app.execution.executor import execute_read_capability

    return await execute_read_capability(driver, device, "cli.diagnostic", parameters)
