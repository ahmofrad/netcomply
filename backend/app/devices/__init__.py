"""Device driver registry bootstrap (DEVICE_DRIVERS.md §21).

Importing this package registers all built-in drivers. Adding a driver means:
implement the contract, register here, declare supported capabilities.
"""

from app.devices.base.driver import DriverRegistry, registry
from app.devices.cisco_ios.driver import CiscoIOSDriver
from app.devices.fake.driver import FakeDriver
from app.devices.fortios.driver import FortiOSDriver

# Cisco IOS and IOS-XE platform identifiers (DEVICE_DRIVERS.md §6).
registry.register("cisco", "iosxe", CiscoIOSDriver)
registry.register("cisco", "ios", CiscoIOSDriver)

# FortiGate over the REST monitor API (DEVICE_DRIVERS.md §25) — read-only v0.2.
registry.register("fortinet", "fortios", FortiOSDriver)

# Development/test driver — enables E2E without lab hardware.
registry.register("fake", "fake", FakeDriver)

__all__ = ["DriverRegistry", "registry"]
