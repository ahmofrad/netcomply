"""Fake driver behavior (enables E2E without lab hardware, TESTING.md §29)."""

import pytest

from app.core.enums import CapabilityResultStatus
from app.devices.base.driver import ConnectionTarget
from app.devices.fake.driver import FakeDriver


class _Secret:
    username = "u"
    password = "p"
    enable_secret = None


@pytest.mark.asyncio
async def test_fake_driver_facts():
    driver = FakeDriver()
    target = ConnectionTarget(
        host="10.0.0.1", port=22, platform="fake", device_id="d1", hostname="SW-FAKE-01"
    )
    await driver.open(target, _Secret())
    facts = await driver.get_facts()
    await driver.close()
    assert facts.hostname == "SW-FAKE-01"
    assert facts.platform == "fake"


@pytest.mark.asyncio
async def test_fake_driver_host_key_present():
    driver = FakeDriver()
    key = await driver.get_host_key()
    assert key is not None
    assert key.key_type == "ssh-ed25519"


def test_fake_driver_declares_capabilities():
    assert "device.get_facts" in FakeDriver().supported_capabilities()


def test_capability_result_status_enum():
    result_status = CapabilityResultStatus.SUCCESS
    assert result_status.value == "SUCCESS"
