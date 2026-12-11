"""Risk service tests (PRD §24)."""

from app.core.enums import RiskLevel
from app.devices.base.models import InterfaceState
from app.models.inventory import Device
from app.safety.risk import assess_interface_item, assess_plan, assess_shutdown_item


def _device(role: str = "access", protected: bool = False) -> Device:
    return Device(
        hostname="SW-R",
        management_ip="10.9.8.1",
        vendor="fake",
        platform="fake",
        device_type="switch",
        role=role,
        protected=protected,
    )


def _iface(**over) -> InterfaceState:
    base = dict(
        name="GigabitEthernet1/0/15",
        short_name="Gi1/0/15",
        admin_status="up",
        oper_status="down",
        mode="access",
    )
    base.update(over)
    return InterfaceState(**base)


def test_base_shutdown_is_medium():
    assert assess_shutdown_item(_device(), _iface()) == RiskLevel.MEDIUM


def test_core_device_elevates_to_high():
    assert assess_shutdown_item(_device(role="core"), _iface()) == RiskLevel.HIGH


def test_protected_elevates_to_high():
    assert assess_shutdown_item(_device(protected=True), _iface()) == RiskLevel.HIGH


def test_trunk_uplink_elevates_to_high():
    assert assess_shutdown_item(_device(), _iface(mode="trunk")) == RiskLevel.HIGH
    assert assess_shutdown_item(_device(), _iface(is_uplink=True)) == RiskLevel.HIGH


def test_plan_risk_scales_with_blast_radius():
    medium = RiskLevel.MEDIUM
    assert assess_plan([medium], device_count=1, item_count=1) == RiskLevel.MEDIUM
    assert assess_plan([medium], device_count=3, item_count=3) == RiskLevel.MEDIUM
    assert assess_plan([medium], device_count=11, item_count=3) == RiskLevel.HIGH
    assert assess_plan([medium], device_count=2, item_count=100) == RiskLevel.HIGH
    assert assess_plan([], device_count=0, item_count=0) == RiskLevel.LOW


def test_plan_takes_highest_item_risk():
    assert (
        assess_plan([RiskLevel.LOW, RiskLevel.HIGH, RiskLevel.MEDIUM], device_count=1, item_count=3)
        == RiskLevel.HIGH
    )


# ---------------- assess_interface_item (capability-aware, ADR-0008) ----------------


def test_set_description_on_access_port_stays_low():
    assert assess_interface_item(_device(), _iface(), "interface.set_description") == RiskLevel.LOW


def test_set_description_on_trunk_does_not_escalate():
    """A doc-only edit on a trunk/uplink must not plan as HIGH — it cannot
    affect forwarding, so topology escalation would make it permanently
    ineligible for policy auto-approval (ADR-0008)."""
    assert (
        assess_interface_item(_device(), _iface(mode="trunk"), "interface.set_description")
        == RiskLevel.LOW
    )
    assert (
        assess_interface_item(_device(), _iface(is_uplink=True), "interface.set_description")
        == RiskLevel.LOW
    )


def test_set_description_on_protected_or_core_escalates():
    assert (
        assess_interface_item(_device(protected=True), _iface(), "interface.set_description")
        == RiskLevel.MEDIUM
    )
    assert (
        assess_interface_item(_device(role="core"), _iface(), "interface.set_description")
        == RiskLevel.MEDIUM
    )


def test_connectivity_caps_keep_topology_escalation():
    """shutdown/no_shutdown/set_vlan on a trunk still escalate to HIGH."""
    assert (
        assess_interface_item(_device(), _iface(mode="trunk"), "interface.shutdown")
        == RiskLevel.HIGH
    )
    assert assess_interface_item(_device(), _iface(), "interface.set_vlan") == RiskLevel.MEDIUM


def test_connectivity_caps_use_capability_base_risk():
    """set_mode's base HIGH is preserved on a plain access port."""
    assert assess_interface_item(_device(), _iface(), "interface.set_mode") == RiskLevel.HIGH


def test_admin_base_risk_is_used_with_topology_escalation():
    assert (
        assess_interface_item(_device(), _iface(), "interface.set_description", RiskLevel.CRITICAL)
        == RiskLevel.CRITICAL
    )
    assert (
        assess_interface_item(
            _device(), _iface(mode="trunk"), "interface.shutdown", RiskLevel.MEDIUM
        )
        == RiskLevel.HIGH
    )
