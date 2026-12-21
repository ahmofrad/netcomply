"""Backend risk classification (PRD §24). The LLM never assigns risk.

Inputs: capability base risk, device role/protection, resource criticality,
affected device/item counts, connectivity impact.
"""

from __future__ import annotations

from app.capabilities import registry as capability_registry
from app.core.enums import RiskLevel
from app.devices.base.models import InterfaceState
from app.models.inventory import Device

_ORDER = [RiskLevel.LOW, RiskLevel.MEDIUM, RiskLevel.HIGH, RiskLevel.CRITICAL]


def _max(*levels: RiskLevel) -> RiskLevel:
    return max(levels, key=_ORDER.index)


def assess_shutdown_item(device: Device, interface: InterfaceState | None) -> RiskLevel:
    """Per-item risk for interface.shutdown (CAPABILITIES.md §6.6)."""
    risk = capability_registry.get("interface.shutdown").risk  # MEDIUM base
    if device.protected or (device.role or "").lower() == "core":
        risk = _max(risk, RiskLevel.HIGH)
    if interface is not None and (
        interface.is_uplink
        or interface.mode == "trunk"
        or interface.shutdown_block_reason
    ):
        risk = _max(risk, RiskLevel.HIGH)
    return risk


# Interface-family edits that never touch forwarding: they change documentation
# (description) or reset counters. An uplink/trunk is no riskier for those, so
# topology role must not escalate them — otherwise a doc-only edit on a trunk
# plans as HIGH and can never qualify for policy auto-approval (ADR-0008).
_NON_CONNECTIVITY_CAPS = frozenset(
    {
        "interface.set_description",
        "interface.clear_counters",
    }
)


def maximum_risk(base: RiskLevel, minimum: RiskLevel | None = None) -> RiskLevel:
    return _max(base, minimum) if minimum is not None else base


def assess_interface_item(
    device: Device,
    interface: InterfaceState | None,
    capability: str,
    base: RiskLevel | None = None,
) -> RiskLevel:
    """Per-item risk for an interface-family change (PRD §24).

    Base risk always comes from the capability's own registry entry; the
    topology-aware escalation from `assess_shutdown_item` applies only to
    capabilities that can interrupt forwarding. Protected/core devices
    escalate every interface write.
    """
    base = base or capability_registry.get(capability).risk
    if capability in _NON_CONNECTIVITY_CAPS:
        if device.protected or (device.role or "").lower() == "core":
            return _max(base, RiskLevel.MEDIUM)
        return base
    return _max(assess_shutdown_item(device, interface), base)


def assess_plan(item_risks: list[RiskLevel], device_count: int, item_count: int) -> RiskLevel:
    """Plan-level blast radius (PRD §24, SECURITY.md §13)."""
    if not item_risks:
        return RiskLevel.LOW
    risk = item_risks[0]
    for r in item_risks[1:]:
        risk = _max(risk, r)
    if device_count > 10 or item_count > 48:
        risk = _max(risk, RiskLevel.HIGH)
    elif device_count > 2 or item_count > 8:
        risk = _max(risk, RiskLevel.MEDIUM)
    return risk
