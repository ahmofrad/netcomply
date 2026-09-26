"""Cisco interface parsing tests — fixture-driven (TESTING.md §8-§9)."""

from pathlib import Path

from app.devices.cisco_ios.interfaces import apply_filters, parse_interfaces

FIXTURES = Path(__file__).parent.parent / "fixtures" / "cisco_iosxe"


def _parsed():
    return parse_interfaces(
        (FIXTURES / "show_interfaces_status.txt").read_text(),
        (FIXTURES / "show_interfaces_switchport.txt").read_text(),
        (FIXTURES / "show_etherchannel_summary.txt").read_text(),
    )


def test_parse_normalizes_interfaces():
    interfaces = _parsed()
    by_name = {i.name: i for i in interfaces}

    gi15 = by_name["GigabitEthernet1/0/15"]
    assert gi15.short_name == "Gi1/0/15"
    assert gi15.description == "User-Desk"
    assert gi15.admin_status == "up"
    assert gi15.oper_status == "down"
    assert gi15.mode == "access"
    assert gi15.access_vlan == 100
    assert gi15.is_uplink is False

    disabled = by_name["GigabitEthernet1/0/3"]
    assert disabled.admin_status == "down"
    assert disabled.oper_status == "down"


def test_trunk_and_port_channel_marked_uplink():
    interfaces = _parsed()
    by_name = {i.name: i for i in interfaces}

    uplink = by_name["GigabitEthernet1/0/48"]
    assert uplink.mode == "trunk"
    assert uplink.is_port_channel_member is True
    assert uplink.port_channel == "Po1"
    assert uplink.is_uplink is True


def test_access_port_not_uplink():
    interfaces = _parsed()
    gi1 = {i.name: i for i in interfaces}["GigabitEthernet1/0/1"]
    assert gi1.mode == "access"
    assert gi1.is_uplink is False


def test_speed_and_duplex():
    interfaces = _parsed()
    by_name = {i.name: i for i in interfaces}
    assert by_name["GigabitEthernet1/0/1"].speed_mbps == 100
    assert by_name["GigabitEthernet1/0/1"].duplex == "full"
    assert by_name["TenGigabitEthernet1/1/1"].speed_mbps == 10000


def test_full_description_merged_from_description_table():
    """'show interfaces status' truncates Name; the description table carries
    the full text (needed for set_description verification)."""
    interfaces = parse_interfaces(
        (FIXTURES / "show_interfaces_status.txt").read_text(),
        (FIXTURES / "show_interfaces_switchport.txt").read_text(),
        (FIXTURES / "show_etherchannel_summary.txt").read_text(),
        (FIXTURES / "show_interfaces_description.txt").read_text(),
    )
    by_name = {i.name: i for i in interfaces}
    assert (
        by_name["GigabitEthernet1/0/2"].description
        == "User-Desk-A with a very long full description"
    )
    assert by_name["GigabitEthernet1/0/3"].description is None  # empty stays None


def test_filters():
    interfaces = _parsed()
    down = apply_filters(interfaces, {"oper_status": "down"})
    assert all(i.oper_status == "down" for i in down)
    trunks = apply_filters(interfaces, {"mode": "trunk"})
    assert all(i.mode == "trunk" for i in trunks)
    vlan120 = apply_filters(interfaces, {"vlan": 120})
    assert all(i.access_vlan == 120 for i in vlan120)
