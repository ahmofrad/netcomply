"""NETCONF IOS-XE driver parser tests (v0.3): fixture XML captured from a
C9200L on IOS-XE 17.15.3 via the live netconf-yang server (port 830)."""

from __future__ import annotations

import pytest

from app.devices.cisco_ios.netconf_driver import (
    parse_netconf_facts,
    parse_netconf_interfaces,
)

_FACTS_XML = """<rpc-reply xmlns="urn:ietf:params:xml:ns:netconf:base:1.0" message-id="101">
  <data>
    <native xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-native">
      <version>17.15</version>
      <hostname>F10-SW-W-01</hostname>
    </native>
  </data>
</rpc-reply>"""

_STATE_XML = """<rpc-reply xmlns="urn:ietf:params:xml:ns:netconf:base:1.0" message-id="102">
  <data>
    <interfaces-state xmlns="urn:ietf:params:xml:ns:yang:ietf-interfaces">
      <interface>
        <name>GigabitEthernet1/0/1</name>
        <admin-status>up</admin-status>
        <oper-status>up</oper-status>
        <speed>1000000000</speed>
      </interface>
      <interface>
        <name>GigabitEthernet1/0/3</name>
        <admin-status>down</admin-status>
        <oper-status>down</oper-status>
        <speed>1000000000</speed>
      </interface>
      <interface>
        <name>Port-channel1</name>
        <admin-status>up</admin-status>
        <oper-status>up</oper-status>
        <speed>20000000000</speed>
      </interface>
    </interfaces-state>
  </data>
</rpc-reply>"""

_CONFIG_XML = """<rpc-reply xmlns="urn:ietf:params:xml:ns:netconf:base:1.0" message-id="103">
  <data>
    <native xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-native">
      <interface>
        <GigabitEthernet>
          <name>1/0/1</name>
          <description>AP-FLOOR2-01</description>
          <switchport-config>
            <switchport>
              <access xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-switch">
                <vlan><vlan>100</vlan></vlan>
              </access>
              <mode xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-switch"><access/></mode>
            </switchport>
          </switchport-config>
        </GigabitEthernet>
        <GigabitEthernet>
          <name>1/0/3</name>
          <description>N02</description>
          <shutdown/>
          <switchport-config>
            <switchport>
              <access xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-switch">
                <vlan><vlan>102</vlan></vlan>
              </access>
              <mode xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-switch"><access/></mode>
            </switchport>
          </switchport-config>
        </GigabitEthernet>
      </interface>
      <interface>
        <Port-channel>
          <name>1</name>
          <description>UPLINK-to-Core</description>
          <switchport-config>
            <switchport>
              <mode xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-switch"><trunk/></mode>
              <trunk xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-switch">
                <native><vlan>100</vlan></native>
              </trunk>
            </switchport>
          </switchport-config>
        </Port-channel>
      </interface>
    </native>
  </data>
</rpc-reply>"""


def test_parse_facts():
    facts = parse_netconf_facts(_FACTS_XML)
    assert facts.hostname == "F10-SW-W-01"
    assert facts.vendor == "cisco"
    assert facts.platform == "iosxe"
    assert facts.os_version == "17.15"


def test_parse_facts_missing_hostname_raises():
    from app.core.errors import ParsingFailedError

    with pytest.raises(ParsingFailedError):
        parse_netconf_facts(
            '<rpc-reply><data><native xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-native"><version>17.15</version></native></data></rpc-reply>'
        )


def test_parse_interfaces_merges_state_and_config():
    interfaces = parse_netconf_interfaces(_STATE_XML, _CONFIG_XML)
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
    assert gi3.admin_status == "down"  # from interfaces-state, not <shutdown/>
    assert gi3.mode == "access"
    assert gi3.access_vlan == 102

    po1 = by_name["Port-channel1"]
    assert po1.mode == "trunk"
    assert po1.native_vlan == 100
    assert po1.speed_mbps == 20000
    assert po1.description == "UPLINK-to-Core"


def test_parse_interfaces_without_config_still_works():
    empty_config = (
        '<rpc-reply xmlns="urn:ietf:params:xml:ns:netconf:base:1.0"><data>'
        '<native xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-native"><interface/>'
        "</native></data></rpc-reply>"
    )
    interfaces = parse_netconf_interfaces(_STATE_XML, empty_config)
    assert len(interfaces) == 3
    assert interfaces[0].mode is None
