"""Interface name normalization tests (DEVICE_DRIVERS.md §10)."""

from app.devices.base.names import (
    expand_interface_name,
    interfaces_equal,
    shorten_interface_name,
)


def test_expand_short_names():
    assert expand_interface_name("Gi1/0/15") == "GigabitEthernet1/0/15"
    assert expand_interface_name("Te1/1/1") == "TenGigabitEthernet1/1/1"
    assert expand_interface_name("Fa0/1") == "FastEthernet0/1"


def test_shorten_long_names():
    assert shorten_interface_name("GigabitEthernet1/0/15") == "Gi1/0/15"
    assert shorten_interface_name("TenGigabitEthernet1/1/1") == "Te1/1/1"


def test_round_trip():
    assert shorten_interface_name(expand_interface_name("Gi1/0/15")) == "Gi1/0/15"


def test_equality_across_variants():
    assert interfaces_equal("Gi1/0/15", "GigabitEthernet1/0/15")
    assert not interfaces_equal("Gi1/0/15", "Gi1/0/16")


def test_unknown_prefix_passthrough():
    assert expand_interface_name("mgmt0") == "mgmt0"
