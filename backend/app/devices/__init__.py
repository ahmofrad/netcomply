"""Device driver registry bootstrap (DEVICE_DRIVERS.md §21).

Importing this package registers all built-in drivers. Adding a driver means:
implement the contract, register here, declare supported capabilities.
"""

from app.devices.base.driver import DriverRegistry, registry
from app.devices.cisco_asa.driver import CiscoASADriver
from app.devices.cisco_fmc.driver import FmcDriver
from app.devices.cisco_ftd.driver import FtdFmcDriver
from app.devices.cisco_ftd.ssh_driver import FtdSshDriver
from app.devices.cisco_ios.driver import CiscoIOSDriver
from app.devices.cisco_ios.netconf_driver import NetconfIOSXEDriver
from app.devices.cisco_ios.restconf_driver import RestconfIOSXEDriver
from app.devices.cisco_nxos.driver import CiscoNXOSDriver
from app.devices.dahua.driver import DahuaCgiDriver, DahuaNvrDriver
from app.devices.fake.driver import FakeDriver
from app.devices.fortianalyzer.driver import FortiAnalyzerDriver
from app.devices.fortimanager.driver import FortiManagerDriver
from app.devices.fortios.driver import FortiOSDriver
from app.devices.fortiweb.driver import FortiWebDriver
from app.devices.hikvision.driver import HikvisionIsapiDriver, HikvisionNvrDriver
from app.devices.hpe_ilo.driver import HpeIloDriver
from app.devices.hpe_msa.driver import HpeMsaDriver
from app.devices.mikrotik_routeros.driver import MikroTikRouterOSDriver
from app.devices.onvif.driver import OnvifDriver

# Cisco IOS and IOS-XE platform identifiers (DEVICE_DRIVERS.md §6).
registry.register("cisco", "iosxe", CiscoIOSDriver)
registry.register("cisco", "ios", CiscoIOSDriver)
registry.register("cisco", "nxos", CiscoNXOSDriver)
registry.register("cisco", "asa", CiscoASADriver)
# IOS-XE over NETCONF (YANG over SSH subsystem, port 830) — read-only v0.3.
registry.register("cisco", "iosxe", NetconfIOSXEDriver, transport="netconf")
# IOS-XE over RESTCONF (YANG-modeled JSON over HTTPS, port 443) — read-only v0.3.
registry.register("cisco", "iosxe", RestconfIOSXEDriver, transport="restconf")

# FortiGate over the REST monitor API (DEVICE_DRIVERS.md §25).
registry.register("fortinet", "fortios", FortiOSDriver, transport="https")
registry.register("fortinet", "fortios", FortiOSDriver)

# FortiManager & FortiAnalyzer JSON-RPC appliances (DEVICE_DRIVERS.md §25d).
registry.register("fortinet", "fortimanager", FortiManagerDriver, transport="https")
registry.register("fortinet", "fortimanager", FortiManagerDriver)
registry.register("fortinet", "fortianalyzer", FortiAnalyzerDriver, transport="https")
registry.register("fortinet", "fortianalyzer", FortiAnalyzerDriver)

# FortiWeb WAF REST API (DEVICE_DRIVERS.md §25e).
registry.register("fortinet", "fortiweb", FortiWebDriver, transport="https")
registry.register("fortinet", "fortiweb", FortiWebDriver)

# Cisco Secure Firewall Threat Defense (direct SSH port 22, or FMC REST override).
registry.register("cisco", "ftd", FtdSshDriver, transport="ssh")
registry.register("cisco", "ftd", FtdFmcDriver, transport="https")

# Cisco Secure Firewall Management Center (FMC REST over HTTPS).
registry.register("cisco", "fmc", FmcDriver, transport="https")
registry.register("cisco", "fmc", FmcDriver)

# HPE ProLiant servers over the iLO Redfish API (DEVICE_DRIVERS.md §25i).
registry.register("hpe", "ilo", HpeIloDriver, transport="https")
registry.register("hpe", "ilo", HpeIloDriver)

# HPE MSA storage arrays over the HTTPS XML API (DEVICE_DRIVERS.md §25j).
registry.register("hpe", "msa", HpeMsaDriver, transport="https")
registry.register("hpe", "msa", HpeMsaDriver)

# MikroTik RouterOS routers over SSH CLI (DEVICE_DRIVERS.md §25k).
registry.register("mikrotik", "routeros", MikroTikRouterOSDriver, transport="ssh")
registry.register("mikrotik", "routeros", MikroTikRouterOSDriver)

# Hikvision ISAPI and Dahua CGI cameras over HTTPS (DEVICE_DRIVERS.md §25l).
registry.register("hikvision", "isapi", HikvisionIsapiDriver, transport="https")
registry.register("hikvision", "isapi", HikvisionIsapiDriver)
registry.register("dahua", "dahua", DahuaCgiDriver, transport="https")
registry.register("dahua", "dahua", DahuaCgiDriver)
registry.register("hikvision", "nvr", HikvisionNvrDriver, transport="https")
registry.register("hikvision", "nvr", HikvisionNvrDriver)
registry.register("dahua", "nvr", DahuaNvrDriver, transport="https")
registry.register("dahua", "nvr", DahuaNvrDriver)
# Optional read-only ONVIF cameras (opt-in NetBox mapping).
registry.register("generic", "onvif", OnvifDriver, transport="https")
registry.register("generic", "onvif", OnvifDriver)

# Development/test driver — enables E2E without lab hardware.
registry.register("fake", "fake", FakeDriver)

__all__ = ["DriverRegistry", "registry"]
