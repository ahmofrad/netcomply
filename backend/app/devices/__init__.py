"""Device driver registry bootstrap (DEVICE_DRIVERS.md §21).

Importing this package registers all built-in drivers. Adding a driver means:
implement the contract, register here, declare supported capabilities.
"""

from app.devices.base.driver import DriverRegistry, registry
from app.devices.cisco_ftd.driver import FtdFmcDriver
from app.devices.cisco_ios.driver import CiscoIOSDriver
from app.devices.cisco_ios.netconf_driver import NetconfIOSXEDriver
from app.devices.cisco_ios.restconf_driver import RestconfIOSXEDriver
from app.devices.fake.driver import FakeDriver
from app.devices.fortios.driver import FortiOSDriver

# Cisco IOS and IOS-XE platform identifiers (DEVICE_DRIVERS.md §6).
registry.register("cisco", "iosxe", CiscoIOSDriver)
registry.register("cisco", "ios", CiscoIOSDriver)
# IOS-XE over NETCONF (YANG over SSH subsystem, port 830) — read-only v0.3.
registry.register("cisco", "iosxe", NetconfIOSXEDriver, transport="netconf")
# IOS-XE over RESTCONF (YANG-modeled JSON over HTTPS, port 443) — read-only v0.3.
registry.register("cisco", "iosxe", RestconfIOSXEDriver, transport="restconf")

# FortiGate over the REST monitor API (DEVICE_DRIVERS.md §25).
registry.register("fortinet", "fortios", FortiOSDriver, transport="https")
registry.register("fortinet", "fortios", FortiOSDriver)

# Cisco Secure Firewall Threat Defense managed by FMC (DEVICE_DRIVERS.md §25c).
registry.register("cisco", "ftd", FtdFmcDriver, transport="https")

# Development/test driver — enables E2E without lab hardware.
registry.register("fake", "fake", FakeDriver)

__all__ = ["DriverRegistry", "registry"]
