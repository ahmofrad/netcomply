"""Capability registry tests (CAP-001/003, TESTING.md §7)."""

import pytest

from app.capabilities import registry
from app.core.errors import ErrorCode, NetcomplyError


def test_known_capabilities_registered():
    names = {c.name for c in registry.all_capabilities()}
    assert {
        "device.get_facts",
        "interface.list",
        "interface.get",
        "cli.show",
        "interface.shutdown",
    } <= names


def test_unknown_capability_rejected():
    with pytest.raises(NetcomplyError) as exc:
        registry.get("network.destroy")
    assert exc.value.code == ErrorCode.UNKNOWN_CAPABILITY


def test_interface_shutdown_is_write_with_approval():
    cap = registry.get("interface.shutdown")
    assert cap.access == "write"
    assert cap.approval_required is True
    assert cap.operation_type == "change"


def test_cli_show_requires_explicit_permission():
    cap = registry.get("cli.show")
    assert cap.permission == "cli.show"


def test_parameter_validation_rejects_unknown_fields():
    with pytest.raises(NetcomplyError) as exc:
        registry.validate_parameters("interface.list", {"hacker": True})
    assert exc.value.code == ErrorCode.VALIDATION_FAILED


def test_parameter_validation_accepts_valid():
    params = registry.validate_parameters("interface.list", {"oper_status": "down"})
    assert params.oper_status == "down"


def test_parameter_enum_enforced():
    with pytest.raises(NetcomplyError):
        registry.validate_parameters("interface.list", {"oper_status": "sideways"})


def test_supported_platforms():
    cap = registry.get("interface.list")
    assert "iosxe" in cap.supported_platforms
    assert "fake" in cap.supported_platforms
