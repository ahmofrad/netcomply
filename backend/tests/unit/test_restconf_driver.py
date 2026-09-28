"""RESTCONF IOS-XE driver parser tests (v0.3): JSON shapes captured from a
C9200L on IOS-XE 17.15.3 via the live restconf server (port 443)."""

from __future__ import annotations

import pytest

from app.devices.cisco_ios.restconf_driver import (
    parse_restconf_facts,
    parse_restconf_interfaces,
)

_FACTS = {
    "Cisco-IOS-XE-native:hostname": "F10-SW-W-01",
    "Cisco-IOS-XE-native:version": "17.15",
}

_STATE = {
    "ietf-interfaces:interfaces-state": {
        "interface": [
            {
                "name": "GigabitEthernet1/0/1",
                "type": "iana-if-type:ethernetCsmacd",
                "admin-status": "up",
                "oper-status": "up",
                "speed": "1000000000",
            },
            {
                "name": "GigabitEthernet1/0/3",
                "type": "iana-if-type:ethernetCsmacd",
                "admin-status": "down",
                "oper-status": "down",
                "speed": "1000000000",
            },
            {
                "name": "Port-channel1",
                "type": "iana-if-type:ieee8023adLag",
                "admin-status": "up",
                "oper-status": "up",
                "speed": "20000000000",
            },
        ]
    }
}

_CONFIG = {
    "Cisco-IOS-XE-native:interface": {
        "GigabitEthernet": [
            {
                "name": "1/0/1",
                "description": "AP-FLOOR2-01",
                "switchport-config": {
                    "switchport": {
                        "Cisco-IOS-XE-switch:access": {"vlan": {"vlan": 100}},
                        "Cisco-IOS-XE-switch:mode": {"access": {}},
                    }
                },
            },
            {
                "name": "1/0/3",
                "description": "N02",
                "shutdown": [None],
                "switchport-config": {
                    "switchport": {
                        "Cisco-IOS-XE-switch:access": {"vlan": {"vlan": 102}},
                        "Cisco-IOS-XE-switch:mode": {"access": {}},
                    }
                },
            },
        ],
        "Port-channel": [
            {
                "name": "1",
                "description": "UPLINK-to-Core",
                "switchport-config": {
                    "switchport": {
                        "Cisco-IOS-XE-switch:mode": {"trunk": {}},
                        "Cisco-IOS-XE-switch:trunk": {"native": {"vlan": 100}},
                    }
                },
            }
        ],
    }
}


def test_parse_facts():
    facts = parse_restconf_facts(_FACTS)
    assert facts.hostname == "F10-SW-W-01"
    assert facts.vendor == "cisco"
    assert facts.platform == "iosxe"
    assert facts.os_version == "17.15"


def test_parse_facts_missing_hostname_raises():
    from app.core.errors import ParsingFailedError

    with pytest.raises(ParsingFailedError):
        parse_restconf_facts({"Cisco-IOS-XE-native:version": "17.15"})


def test_parse_interfaces_merges_state_and_config():
    interfaces = parse_restconf_interfaces(_STATE, _CONFIG)
    by_name = {i.name: i for i in interfaces}
    assert set(by_name) == {"GigabitEthernet1/0/1", "GigabitEthernet1/0/3", "Port-channel1"}

    gi1 = by_name["GigabitEthernet1/0/1"]
    assert gi1.admin_status == "up"
    assert gi1.oper_status == "up"
    assert gi1.speed_mbps == 1000
    assert gi1.description == "AP-FLOOR2-01"
    assert gi1.mode == "access"
    assert gi1.access_vlan == 100

    gi3 = by_name["GigabitEthernet1/0/3"]
    assert gi3.admin_status == "down"
    assert gi3.mode == "access"
    assert gi3.access_vlan == 102

    po1 = by_name["Port-channel1"]
    assert po1.mode == "trunk"
    assert po1.native_vlan == 100
    assert po1.speed_mbps == 20000
    assert po1.description == "UPLINK-to-Core"


def test_parse_interfaces_without_config_still_works():
    interfaces = parse_restconf_interfaces(_STATE, {"Cisco-IOS-XE-native:interface": {}})
    assert len(interfaces) == 3
    assert interfaces[0].mode is None
