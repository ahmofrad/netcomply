"""interface.summary + system.get_clock capability tests (CAPABILITIES.md §7)."""

import pytest

from app.ai.providers.mock import MockAIProvider
from app.ai.service import AIService
from app.capabilities import registry as capability_registry
from app.devices.fake.driver import FakeDriver

INVENTORY = [
    {"hostname": "SW-HQ-01", "site": "HQ", "role": "access", "platform": "fake", "tags": []},
]


def _device():
    from app.models.inventory import Device

    return Device(
        hostname="SW-FAKE",
        management_ip="10.99.99.99",
        vendor="fake",
        platform="fake",
        transport_type="fake",
    )


async def _execute(capability, parameters):
    from app.execution.executor import execute_read_capability

    driver = FakeDriver()
    return await execute_read_capability(driver, _device(), capability, parameters)


def test_capabilities_registered():
    summary = capability_registry.get("interface.summary")
    assert summary.access == "read"
    assert summary.approval_required is False
    clock = capability_registry.get("system.get_clock")
    assert clock.access == "read"


@pytest.mark.asyncio
async def test_summary_sorted_worst_first():
    result = await _execute("interface.summary", {})
    assert result.status.value == "SUCCESS"
    rows = result.data["interfaces"]
    assert len(rows) > 0
    totals = [r["input_errors"] + r["output_errors"] + r["crc_errors"] for r in rows]
    assert totals == sorted(totals, reverse=True)


@pytest.mark.asyncio
async def test_summary_errors_only_filters():
    all_rows = (await _execute("interface.summary", {})).data["interfaces"]
    dirty = (await _execute("interface.summary", {"errors_only": True})).data["interfaces"]
    assert all(r["input_errors"] + r["output_errors"] + r["crc_errors"] > 0 for r in dirty)
    assert len(dirty) <= len(all_rows)


@pytest.mark.asyncio
async def test_clock_status_shape():
    result = await _execute("system.get_clock", {})
    assert result.status.value == "SUCCESS"
    clock = result.data["clock"]
    assert clock["ntp_synced"] is True
    assert clock["timezone"] == "UTC"


@pytest.mark.asyncio
async def test_mock_parses_crc_question_as_summary():
    service = AIService(provider=MockAIProvider())
    intent = await service.interpret(
        "Any CRC errors on SW-HQ-01?", context=[], inventory_digest=INVENTORY
    )
    assert intent.actions[0].capability == "interface.summary"
    assert intent.actions[0].parameters.get("errors_only") is True


@pytest.mark.asyncio
async def test_mock_parses_clock_question():
    service = AIService(provider=MockAIProvider())
    intent = await service.interpret(
        "Is the clock synced on SW-HQ-01?", context=[], inventory_digest=INVENTORY
    )
    assert intent.actions[0].capability == "system.get_clock"


@pytest.mark.asyncio
async def test_mock_plain_errors_keeps_interface_errors():
    service = AIService(provider=MockAIProvider())
    intent = await service.interpret(
        "Show me interface errors on SW-HQ-01", context=[], inventory_digest=INVENTORY
    )
    assert intent.actions[0].capability == "interface.errors"
