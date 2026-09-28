"""Registry behavior: unknown platforms must fail explicitly (no guessing)."""

import pytest

from app.core.errors import ErrorCode, NetcomplyError
from app.devices import registry
from app.models.inventory import Device


def _device(vendor: str, platform: str) -> Device:
    return Device(
        hostname="x",
        management_ip="10.0.0.99",
        vendor=vendor,
        platform=platform,
        device_type="switch",
    )


def test_registry_resolves_cisco_iosxe():
    driver = registry.create(_device("cisco", "iosxe"))
    assert driver.supported_capabilities()


def test_registry_case_insensitive():
    driver = registry.create(_device("Cisco", "IOSXE"))
    assert driver is not None


def test_registry_unknown_platform_rejected():
    with pytest.raises(NetcomplyError) as excinfo:
        registry.create(_device("juniper", "junos"))
    assert excinfo.value.code == ErrorCode.UNSUPPORTED_CAPABILITY


def test_registry_fortios_registered():
    driver = registry.create(_device("fortinet", "fortios"))
    assert "device.get_facts" in driver.supported_capabilities()


def test_registry_transport_selects_netconf_driver():
    from app.devices.cisco_ios.netconf_driver import NetconfIOSXEDriver

    device = _device("cisco", "iosxe")
    device.transport_type = "netconf"
    device.transport_port = 830
    driver = registry.create(device)
    assert isinstance(driver, NetconfIOSXEDriver)
    assert "interface.list" in driver.supported_capabilities()


def test_registry_ssh_default_unchanged():
    from app.devices.cisco_ios.driver import CiscoIOSDriver

    device = _device("cisco", "iosxe")
    device.transport_type = "ssh"
    assert isinstance(registry.create(device), CiscoIOSDriver)


def test_registry_fake_driver_registered():
    driver = registry.create(_device("fake", "fake"))
    assert "device.get_facts" in driver.supported_capabilities()
