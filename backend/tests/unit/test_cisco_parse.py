"""Parser tests for the Cisco driver (fixture-driven, TESTING.md §8-§9)."""

from pathlib import Path

import pytest

from app.core.errors import ParsingFailedError
from app.devices.cisco_ios.driver import CiscoIOSDriver

FIXTURES = Path(__file__).parent.parent / "fixtures" / "cisco_iosxe"


def test_parse_show_version_fixture():
    text = (FIXTURES / "show_version.txt").read_text()
    facts = CiscoIOSDriver._parse_show_version(text)
    assert facts.hostname == "SW-HQ-01"
    assert facts.vendor == "cisco"
    assert facts.platform == "iosxe"
    assert facts.model == "C9200L-48P-4G"
    assert facts.serial_number == "FCW2436D0AB"
    assert facts.os_version == "17.09.04a"
    assert facts.uptime_seconds == (2 * 604800) + (3 * 86400) + (14 * 3600) + (22 * 60)


def test_parse_show_version_without_hostname_fails():
    with pytest.raises(ParsingFailedError):
        CiscoIOSDriver._parse_show_version("Cisco IOS XE Software, Version 17.09.04a\n")


def test_parse_uptime_minimal():
    facts = CiscoIOSDriver._parse_show_version(
        "SW1 uptime is 5 minutes\nModel Number: C9300\n"
        "System Serial Number: ABC123\nCisco IOS XE Software, Version 17.12.1\n"
    )
    assert facts.hostname == "SW1"
    assert facts.uptime_seconds == 300
    assert facts.model == "C9300"
