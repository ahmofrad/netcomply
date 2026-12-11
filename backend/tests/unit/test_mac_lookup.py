"""MAC lookup validation and Cisco separator normalization.

These tests use parsed fixture-shaped rows only; no production device is
contacted. The original chat failure and dotted/colon mismatch are regression
coverage for a real operator MAC-port lookup.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.ai.prompts import system_prompt
from app.ai.providers.mock import MockAIProvider
from app.capabilities.registry import MacListParams
from app.devices.cisco_ios import reads


@pytest.mark.parametrize(
    "value",
    ["30:F6:EF:6C:A2:87", "30-F6-EF-6C-A2-87", "30f6.ef6c.a287", "30F6EF6CA287"],
)
def test_mac_list_accepts_common_formats_and_normalizes(value: str):
    assert MacListParams(mac_address=value).mac_address == "30f6.ef6c.a287"


@pytest.mark.parametrize("value", ["30:F6:EF:6C:A2", "not-a-mac", "30:F6:EF:6C:A2:8G", ""])
def test_mac_list_rejects_malformed_addresses(value: str):
    with pytest.raises(ValueError):
        MacListParams(mac_address=value)


async def test_mock_mac_lookup_passes_the_mac_as_a_capability_parameter():
    intent = await MockAIProvider().interpret(
        "Check which switch and which port is this MAC address connected to? 30:F6:EF:6C:A2:87",
        context=[],
        inventory_digest=[],
    )
    assert intent["actions"][0]["capability"] == "mac.list"
    assert intent["actions"][0]["parameters"] == {"mac_address": "30:F6:EF:6C:A2:87"}


def test_real_ai_prompt_specifies_the_mac_address_parameter():
    assert 'mac.list: mac_address, vlan, interface' in system_prompt()
    assert '"mac_address":"30:F6:EF:6C:A2:87"' in system_prompt()


@pytest.mark.parametrize(
    "filter_value",
    ["30:F6:EF:6C:A2:87", "30-F6-EF-6C-A2-87", "30f6.ef6c.a287"],
)
async def test_cisco_mac_filter_matches_dotted_table_entries(
    monkeypatch: pytest.MonkeyPatch, filter_value: str
):
    async def send(_conn: Any, _command: str) -> str:
        return "parsed fixture output"

    def parse(_command: str, _output: str) -> list[dict[str, Any]]:
        return [
            {
                "destination_address": "30f6.ef6c.a287",
                "destination_port": ["GigabitEthernet1/0/47"],
                "vlan_id": "109",
                "type": "DYNAMIC",
            },
            {
                "destination_address": "aabb.ccdd.eeff",
                "destination_port": ["GigabitEthernet1/0/1"],
                "vlan_id": "10",
                "type": "DYNAMIC",
            },
        ]

    monkeypatch.setattr(reads, "_send", send)
    monkeypatch.setattr(reads, "_parse", parse)
    entries = await reads.list_mac_table(object(), mac_address=filter_value)
    assert len(entries) == 1
    assert entries[0].mac_address == "30f6.ef6c.a287"
    assert entries[0].port == "Gi1/0/47"
    assert entries[0].vlan_id == 109
