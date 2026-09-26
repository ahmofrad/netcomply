"""Risk service tests (PRD §24)."""

from app.core.enums import RiskLevel
from app.devices.base.models import InterfaceState
from app.models.inventory import Device
from app.safety.risk import assess_plan, assess_shutdown_item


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
