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
    if interface is not None and (interface.is_uplink or interface.mode == "trunk"):
        risk = _max(risk, RiskLevel.HIGH)
    return risk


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
