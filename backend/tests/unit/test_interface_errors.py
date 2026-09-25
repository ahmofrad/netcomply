"""interface.errors: parser + capability sorting + summary behavior."""
from __future__ import annotations

from pathlib import Path

import pytest

from app.capabilities import registry

FIXTURES = Path(__file__).parent.parent / "fixtures" / "cisco_iosxe"


@pytest.mark.asyncio
async def test_cisco_error_counter_parsing():
    """TextFSM parses input/output/CRC counters from show interfaces."""
    from ntc_templates.parse import parse_output

    rows = parse_output(
        platform="cisco_ios",
        command="show interfaces",
        data=(FIXTURES / "show_interfaces.txt").read_text(),
    )
    by_name = {r["interface"]: r for r in rows}
    assert by_name["GigabitEthernet1/0/15"]["input_errors"] == "1204"
    assert by_name["GigabitEthernet1/0/15"]["crc"] == "1180"
    assert by_name["GigabitEthernet1/0/15"]["output_errors"] == "12"
    assert by_name["GigabitEthernet1/0/1"]["input_errors"] == "0"


def test_interface_errors_capability_registered():
    cap = registry.get("interface.errors")
    assert cap.access == "read"
    assert cap.permission == "interface.errors"


@pytest.mark.asyncio
async def test_executor_sorts_by_total_errors():
    from app.devices.base.driver import ConnectionTarget
    from app.devices.fake.driver import FakeDriver
    from app.execution.executor import execute_read_capability
    from app.models.inventory import Device

    driver = FakeDriver()
    await driver.open(
        ConnectionTarget(host="x", port=22, platform="fake", device_id="d", hostname="SW-FAKE"),
        secret=None,
    )
    device = Device(
        hostname="SW-FAKE", management_ip="10.0.0.9", vendor="fake", platform="fake"
    )
    result = await execute_read_capability(driver, device, "interface.errors", {})
    rows = result.data["interfaces"]
    totals = [r["total_errors"] for r in rows]
    assert totals == sorted(totals, reverse=True)
    assert rows[0]["short_name"] == "Gi1/0/15"
    assert rows[0]["total_errors"] == 1204 + 1180 + 12


@pytest.mark.asyncio
async def test_mock_summary_names_worst_interface():
    from app.ai.providers.mock import MockAIProvider

    summary = await MockAIProvider().summarize(
        "which interface has the most errors",
        {
            "devices": [
                {
                    "hostname": "SW-01",
                    "results": [
                        {
                            "result_type": "interface_errors",
                            "status": "SUCCESS",
                            "interfaces": {
                                "count": 3,
                                "with_errors": 1,
                                "top": [
                                    {
                                        "short_name": "Gi1/0/15",
                                        "total_errors": 2396,
                                    }
                                ],
                            },
                        }
                    ],
                }
            ]
        },
    )
    assert "Gi1/0/15 has the most errors on SW-01" in summary


@pytest.mark.asyncio
async def test_mock_interpret_maps_error_questions():
    from app.ai.providers.mock import MockAIProvider
    from app.ai.service import AIService

    service = AIService(provider=MockAIProvider())
    intent = await service.interpret(
        "What interface has the most errors on SW-01?",
        context=[],
        inventory_digest=[
            {"hostname": "SW-01", "site": "HQ", "role": "access", "platform": "fake", "tags": []}
        ],
    )
    assert intent.actions[0].capability == "interface.errors"
