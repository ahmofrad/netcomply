"""Deterministic safety evaluation for interface.write operations.

No LLM involvement (AGENTS.md §3). interface.shutdown hard-blocks on
detected/suspected uplinks, trunks, port-channel members, management
interfaces, and protected devices — no override path in v0.1
(CAPABILITIES.md §6.6).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.devices.base.models import InterfaceState
from app.models.inventory import Device

_MANAGEMENT_NAMES = ("management", "mgmt", "loopback", "vlan1")


@dataclass(frozen=True)
class SafetyEvaluation:
    blocked: bool
    block_reasons: tuple[str, ...] = field(default_factory=tuple)
    prechecks: tuple[dict, ...] = field(default_factory=tuple)


def evaluate_interface_shutdown(
    device: Device, interface: InterfaceState | None
) -> SafetyEvaluation:
    prechecks: list[dict] = []
    reasons: list[str] = []

    exists = interface is not None
    prechecks.append({"name": "interface_exists", "status": "PASS" if exists else "FAIL"})
    if interface is None:
        reasons.append("Interface does not exist on the device.")
        return SafetyEvaluation(
            blocked=True, block_reasons=tuple(reasons), prechecks=tuple(prechecks)
        )

    if device.protected:
        prechecks.append({"name": "device_not_protected", "status": "FAIL"})
        reasons.append(
            f"Device '{device.hostname}' is protected"
            + (f" ({device.protected_reason})." if device.protected_reason else ".")
        )
    else:
        prechecks.append({"name": "device_not_protected", "status": "PASS"})

    trunk = interface.mode == "trunk"
    prechecks.append({"name": "not_trunk", "status": "FAIL" if trunk else "PASS"})
    if trunk:
        reasons.append("Interface is a trunk.")

    member = interface.is_port_channel_member
    prechecks.append({"name": "not_port_channel_member", "status": "FAIL" if member else "PASS"})
    if member:
        reasons.append(
            f"Interface is a port-channel member of {interface.port_channel or 'a port-channel'}."
        )

    uplink = interface.is_uplink and not (trunk or member)
    prechecks.append({"name": "not_uplink", "status": "FAIL" if uplink else "PASS"})
    if uplink:
        reasons.append("Interface is a detected uplink.")

    mgmt = interface.name.lower().startswith(_MANAGEMENT_NAMES)
    prechecks.append({"name": "not_management", "status": "FAIL" if mgmt else "PASS"})
    if mgmt:
        reasons.append("Interface is a management interface.")

    topology = interface.shutdown_block_reason
    prechecks.append(
        {"name": "not_topology_member", "status": "FAIL" if topology else "PASS"}
    )
    if topology:
        reasons.append(topology)

    return SafetyEvaluation(
        blocked=bool(reasons), block_reasons=tuple(reasons), prechecks=tuple(prechecks)
    )
