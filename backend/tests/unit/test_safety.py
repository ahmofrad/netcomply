"""Safety evaluator matrix (CAPABILITIES.md §6.6, TESTING.md §7 write path)."""

from app.devices.base.models import InterfaceState
from app.models.inventory import Device
from app.safety.interface_safety import evaluate_interface_shutdown


def _device(protected: bool = False, reason: str | None = None) -> Device:
    return Device(
        hostname="SW-T",
        management_ip="10.9.9.1",
        vendor="fake",
        platform="fake",
        device_type="switch",
        protected=protected,
        protected_reason=reason,
    )


def _iface(**over) -> InterfaceState:
    base = dict(
        name="GigabitEthernet1/0/15",
        short_name="Gi1/0/15",
        admin_status="up",
        oper_status="down",
        mode="access",
        access_vlan=100,
    )
    base.update(over)
    return InterfaceState(**base)


def test_clean_access_port_passes():
    ev = evaluate_interface_shutdown(_device(), _iface())
    assert ev.blocked is False
    assert all(p["status"] == "PASS" for p in ev.prechecks)


def test_missing_interface_blocked():
    ev = evaluate_interface_shutdown(_device(), None)
    assert ev.blocked is True
    assert any("does not exist" in r for r in ev.block_reasons)


def test_protected_device_blocked():
    ev = evaluate_interface_shutdown(_device(protected=True, reason="core uplink"), _iface())
    assert ev.blocked is True
    assert any("protected" in r for r in ev.block_reasons)


def test_trunk_blocked():
    ev = evaluate_interface_shutdown(_device(), _iface(mode="trunk"))
    assert ev.blocked is True
    assert any("trunk" in r for r in ev.block_reasons)


def test_port_channel_member_blocked():
    ev = evaluate_interface_shutdown(
        _device(), _iface(is_port_channel_member=True, port_channel="Po1")
    )
    assert ev.blocked is True
    assert any("port-channel" in r for r in ev.block_reasons)


def test_uplink_blocked():
    ev = evaluate_interface_shutdown(_device(), _iface(is_uplink=True))
    assert ev.blocked is True
    assert any("uplink" in r for r in ev.block_reasons)


def test_management_interface_blocked():
    ev = evaluate_interface_shutdown(_device(), _iface(name="Vlan1", short_name="Vl1"))
    assert ev.blocked is True


def test_topology_block_reason_blocked():
    ev = evaluate_interface_shutdown(
        _device(),
        _iface(
            name="ether3",
            short_name="ether3",
            shutdown_block_reason="Interface is a member of bridge bridge1.",
        ),
    )
    assert ev.blocked is True
    assert any("bridge bridge1" in r for r in ev.block_reasons)
    assert any(
        p["name"] == "not_topology_member" and p["status"] == "FAIL" for p in ev.prechecks
    )


def test_multiple_reasons_combined():
    ev = evaluate_interface_shutdown(
        _device(protected=True), _iface(mode="trunk", is_port_channel_member=True)
    )
    assert len(ev.block_reasons) >= 3
