"""Deterministic NetBox import mapping and request-boundary tests."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.inventory.netbox_import import (
    NetboxImportConfirmParams,
    NetboxImportParams,
    _management_ip,
    _mapping,
    _switch_record,
    normalize_candidates,
    public_preview,
)
from app.inventory.netbox_import_tasks import netbox_import_request


def test_switch_requires_structured_role_not_hostname():
    assert _switch_record({"name": "SW-01", "role": {"slug": "access-switch"}})
    assert not _switch_record({"name": "SW-01", "role": {"slug": "server"}})
    assert not _switch_record({"name": "core-switch-01"})


async def test_real_netbox_string_detail_identifier_uses_hostname(monkeypatch):
    invoke = AsyncMock(return_value={"success": True, "data": {"structured": {}}})
    monkeypatch.setattr("app.inventory.netbox_import.invoke_tool", invoke)
    from app.inventory.netbox_import import _read_detail

    tool = SimpleNamespace(
        input_schema={
            "type": "object",
            "properties": {"identifier": {"type": "string"}},
            "required": ["identifier"],
        }
    )
    await _read_detail(SimpleNamespace(), tool, {"id": 10852, "name": "Ahvaz-SW"})
    invoke.assert_awaited_once()
    assert invoke.await_args.args[2] == {"identifier": "Ahvaz-SW"}


def test_primary_ip_prefix_is_removed_and_invalid_addresses_fail():
    assert _management_ip({"primary_ip4": {"address": "10.20.30.40/24"}}) == "10.20.30.40"
    assert _management_ip({"primary_ip": "not-an-address"}) is None


def test_cisco_netbox_record_maps_without_credentials():
    payload = _mapping(
        {
            "id": 42,
            "name": "SW-HQ-02",
            "primary_ip4": {"address": "10.20.30.40/24"},
            "device_type": {
                "model": "C9200L-24P-4G",
                "manufacturer": {"name": "Cisco"},
            },
            "platform": {"slug": "iosxe"},
            "role": {"slug": "distribution"},
            "site": {"name": "HQ"},
        }
    )
    assert payload.vendor == "cisco"
    assert payload.platform == "iosxe"
    assert payload.role == "distribution"
    assert payload.credential_profile_id is None
    assert payload.tags == ["netbox-import"]


def test_cisco_ftd_firewall_maps_to_ftd_not_iosxe():
    payload = _mapping(
        {
            "id": 10688,
            "name": "HQ-FTD-01",
            "primary_ip4": {"address": "172.31.250.200/32"},
            "device_type": {
                "model": "Cisco Secure Firewall 3110 Threat Defense",
                "display": "Cisco Secure Firewall 3110 Threat Defense",
                "manufacturer": {"name": "Cisco"},
            },
            "platform": None,
            "role": {"slug": "firewall", "name": "Firewall"},
            "site": {"name": "HQ"},
        }
    )
    assert payload.vendor == "cisco"
    assert payload.platform == "ftd"
    assert payload.device_type == "firewall"
    assert payload.role == "firewall"
    assert payload.transport.type == "ssh"
    assert payload.transport.port == 22


def test_cisco_fmc_maps_to_management_https():
    payload = _mapping(
        {
            "id": "vm-354",
            "name": "Cisco-FMC",
            "primary_ip4": {"address": "192.168.16.143/32"},
            "manufacturer": "Cisco",
            "platform": "fmc",
            "device_type": "Cisco Secure Firewall Management Center",
            "role": "management",
            "site": {"name": "Afranet"},
        }
    )
    assert payload.vendor == "cisco"
    assert payload.platform == "fmc"
    assert payload.device_type == "management"
    assert payload.transport.type == "https"
    assert payload.transport.port == 443


def test_firewall_and_server_roles_are_candidates_but_unknown_role_is_not():
    rows = [
        {"name": "HQ-FTD-01", "role": {"slug": "firewall"}},
        {"name": "HQ-FW-01", "role": "firewall"},
        {"name": "HQ-SRV-01", "role": {"slug": "server"}},
        {"name": "HQ-SAN-01", "role": {"slug": "storage"}},
        {"name": "HQ-OTHER-01", "role": {"slug": "printer"}},
    ]
    assert [r["name"] for r in normalize_candidates(rows)] == [
        "HQ-FTD-01",
        "HQ-FW-01",
        "HQ-SRV-01",
        "HQ-SAN-01",
    ]


def test_cisco_asa_firewall_maps_to_asa():
    payload = _mapping(
        {
            "name": "FW-ASA-01",
            "primary_ip4": "10.20.30.41/24",
            "device_type": {
                "model": "ASA 5525-X",
                "manufacturer": {"name": "Cisco"},
            },
            "role": {"slug": "firewall"},
        }
    )
    assert payload.vendor == "cisco"
    assert payload.platform == "asa"
    assert payload.device_type == "firewall"


def test_unknown_cisco_firewall_model_is_not_guessed_as_iosxe():
    with pytest.raises(ValueError, match="Only supported"):
        _mapping(
            {
                "name": "OLD-PIX-01",
                "primary_ip4": "10.20.30.42/24",
                "device_type": {
                    "model": "PIX 515E",
                    "manufacturer": {"name": "Cisco"},
                },
                "role": {"slug": "firewall"},
            }
        )


def test_cisco_nxos_and_router_netbox_mapping():
    nx = _mapping(
        {
            "name": "SPINE-01",
            "primary_ip4": "10.20.30.50/24",
            "device_type": {"model": "Nexus 93180YC-FX", "manufacturer": {"name": "Cisco"}},
            "platform": {"slug": "nxos"},
            "role": {"slug": "core"},
        }
    )
    assert nx.platform == "nxos"
    assert nx.device_type == "switch"

    rtr = _mapping(
        {
            "name": "RTR-WAN-01",
            "primary_ip4": "10.20.30.51/24",
            "device_type": {"model": "ISR4431", "manufacturer": {"name": "Cisco"}},
            "platform": {"slug": "iosxe"},
            "role": {"slug": "router"},
        }
    )
    assert rtr.platform == "iosxe"
    assert rtr.device_type == "router"


def test_unknown_role_does_not_create_a_risk_classification():
    payload = _mapping(
        {
            "name": "SW-HQ-02",
            "primary_ip4": "10.20.30.40/24",
            "manufacturer": "Cisco",
            "platform": "ios",
            "role": "top-of-rack",
        }
    )
    assert payload.role is None
    assert payload.platform == "ios"


def test_unsupported_platform_is_not_guessed():
    with pytest.raises(ValueError, match="Only supported"):
        _mapping(
            {
                "name": "SW-HQ-02",
                "primary_ip4": "10.20.30.40/24",
                "manufacturer": "Juniper",
                "platform": "junos",
            }
        )


def test_duplicate_switch_names_remain_visible_for_conflict_classification():
    rows = [
        {"name": "SW-HQ-01", "role": "access"},
        {"name": "sw-hq-01", "role": "access"},
    ]
    assert len(normalize_candidates(rows)) == 2


def test_public_preview_excludes_owner_and_consumption_binding():
    preview = public_preview(
        {
            "preview_id": "p",
            "owner_user_id": "private",
            "consumed_at": "private",
            "expires_at": "public",
            "candidates": [{"hostname": "SW-01", "device": {"hostname": "private"}}],
        }
    )
    assert "owner_user_id" not in preview
    assert "consumed_at" not in preview
    assert preview["expires_at"] == "public"
    assert preview["candidates"] == [{"hostname": "SW-01"}]


def test_intent_params_forbid_arbitrary_records_and_credentials():
    with pytest.raises(ValidationError):
        NetboxImportParams.model_validate({"device_kind": "switch", "devices": []})
    with pytest.raises(ValidationError):
        NetboxImportConfirmParams.model_validate(
            {"preview_id": "00000000-0000-0000-0000-000000000000", "credential_profile_id": "x"}
        )


def test_hpe_proliant_server_maps_to_ilo_and_https():
    payload = _mapping(
        {
            "id": 42,
            "name": "SRV-HQ-01",
            "primary_ip4": {"address": "10.30.0.10/24"},
            "device_type": {
                "model": "ProLiant DL380 Gen10",
                "manufacturer": {"name": "HPE"},
            },
            "platform": None,
            "role": {"slug": "server", "name": "Server"},
            "site": {"name": "HQ"},
        }
    )
    assert payload.vendor == "hpe"
    assert payload.platform == "ilo"
    assert payload.device_type == "server"
    assert payload.role == "server"
    assert payload.transport.model_dump() == {"type": "https", "port": 443}
    assert payload.credential_profile_id is None


def test_non_hpe_server_is_unsupported():
    with pytest.raises(ValueError, match="Only supported"):
        _mapping(
            {
                "name": "SRV-DELL-01",
                "primary_ip4": {"address": "10.30.0.11/24"},
                "device_type": {
                    "model": "PowerEdge R740",
                    "manufacturer": {"name": "Dell"},
                },
                "role": {"slug": "server", "name": "Server"},
            }
        )


def test_hpe_msa_array_maps_to_storage_and_https():
    payload = _mapping(
        {
            "id": 55,
            "name": "SAN-HQ-01",
            "primary_ip4": {"address": "10.40.0.10/24"},
            "device_type": {
                "model": "HPE MSA 2050 SAN",
                "manufacturer": {"name": "HPE"},
            },
            "platform": None,
            "role": {"slug": "storage", "name": "Storage"},
            "site": {"name": "HQ"},
        }
    )
    assert payload.vendor == "hpe"
    assert payload.platform == "msa"
    assert payload.device_type == "storage"
    assert payload.role == "storage"
    assert payload.transport.model_dump() == {"type": "https", "port": 443}
    assert payload.credential_profile_id is None


@pytest.mark.parametrize(
    "model,message",
    [
        ("HPE MSA D2700", "expansion enclosures"),
        ("HP MSA D3610", "expansion enclosures"),
        ("HPE MSA 2062", "Only HPE MSA 2040, 2050, and 2060"),
    ],
)
def test_msa_enclosures_and_other_generations_are_rejected(model, message):
    with pytest.raises(ValueError, match=message):
        _mapping(
            {
                "name": "SAN-UNSUPPORTED",
                "primary_ip4": {"address": "10.40.0.11/24"},
                "device_type": {
                    "model": model,
                    "manufacturer": {"name": "HPE"},
                },
                "role": {"slug": "storage", "name": "Storage"},
            }
        )


def test_non_hpe_storage_is_unsupported():
    with pytest.raises(ValueError, match="Only supported"):
        _mapping(
            {
                "name": "SAN-DELL-01",
                "primary_ip4": {"address": "10.40.0.12/24"},
                "device_type": {
                    "model": "PowerVault ME5",
                    "manufacturer": {"name": "Dell"},
                },
                "role": {"slug": "storage", "name": "Storage"},
            }
        )


def test_mikrotik_ccr_router_maps_to_routeros_edge_ssh():
    payload = _mapping(
        {
            "id": 77,
            "name": "CCR-HQ-01",
            "primary_ip4": {"address": "10.60.0.1/24"},
            "device_type": {
                "model": "CCR1016-12G",
                "manufacturer": {"name": "MikroTik"},
            },
            "platform": {"slug": "routeros"},
            "role": {"slug": "router", "name": "Router"},
            "site": {"name": "HQ"},
        }
    )
    assert payload.vendor == "mikrotik"
    assert payload.platform == "routeros"
    assert payload.device_type == "router"
    assert payload.role == "edge"
    assert payload.transport.model_dump() == {"type": "ssh", "port": 22}
    assert payload.credential_profile_id is None


def test_other_router_vendors_and_non_routeros_mikrotik_are_unsupported():
    with pytest.raises(ValueError, match="Only supported"):
        _mapping(
            {
                "name": "RTR-JUNOS-01",
                "primary_ip4": {"address": "10.60.0.2/24"},
                "device_type": {
                    "model": "MX204",
                    "manufacturer": {"name": "Juniper"},
                },
                "platform": {"slug": "junos"},
                "role": {"slug": "router", "name": "Router"},
            }
        )
    with pytest.raises(ValueError, match="Only MikroTik RouterOS"):
        _mapping(
            {
                "name": "RTR-MIKROTIK-02",
                "primary_ip4": {"address": "10.60.0.3/24"},
                "device_type": {
                    "model": "hEX S",
                    "manufacturer": {"name": "MikroTik"},
                },
                "platform": None,
                "role": {"slug": "router", "name": "Router"},
            }
        )


def test_router_without_management_ip_is_unsupported():
    with pytest.raises(ValueError, match="hostname and primary management IP"):
        _mapping(
            {
                "name": "CCR-NO-IP",
                "primary_ip4": None,
                "device_type": {
                    "model": "CCR1016-12G",
                    "manufacturer": {"name": "MikroTik"},
                },
                "platform": {"slug": "routeros"},
                "role": {"slug": "router", "name": "Router"},
            }
        )


def test_hikvision_and_dahua_cameras_map_to_https_camera_drivers():
    hik = _mapping(
        {
            "id": 90,
            "name": "CAM-FRONT-01",
            "primary_ip4": {"address": "10.61.0.10/24"},
            "device_type": {
                "model": "DS-2CD2143G2-I",
                "manufacturer": {"name": "Hikvision"},
            },
            "platform": None,
            "role": {"slug": "camera", "name": "Camera"},
            "site": {"name": "HQ"},
        }
    )
    assert hik.vendor == "hikvision"
    assert hik.platform == "isapi"
    assert hik.device_type == "camera"
    assert hik.role == "camera"
    assert hik.transport.model_dump() == {"type": "https", "port": 443}
    assert hik.credential_profile_id is None

    dahua = _mapping(
        {
            "id": 91,
            "name": "CAM-GATE-01",
            "primary_ip4": {"address": "10.61.0.11/24"},
            "device_type": {
                "model": "IPC-HFW2431S-S-S2",
                "manufacturer": {"name": "Dahua"},
            },
            "platform": None,
            "role": {"slug": "camera", "name": "Camera"},
        }
    )
    assert dahua.vendor == "dahua"
    assert dahua.platform == "dahua"
    assert dahua.device_type == "camera"
    assert dahua.role == "camera"
    assert dahua.transport.model_dump() == {"type": "https", "port": 443}


def test_other_camera_vendors_and_non_ds2cd_hikvision_are_unsupported():
    with pytest.raises(ValueError, match="Only supported"):
        _mapping(
            {
                "name": "CAM-AXIS-01",
                "primary_ip4": {"address": "10.61.0.12/24"},
                "device_type": {"model": "P3265-LVE", "manufacturer": {"name": "Axis"}},
                "role": {"slug": "camera", "name": "Camera"},
            }
        )
    with pytest.raises(ValueError, match="Only supported Hikvision IP camera"):
        _mapping(
            {
                "name": "NVR-HIK-01",
                "primary_ip4": {"address": "10.61.0.13/24"},
                "device_type": {
                    "model": "DS-7608NI-K2",
                    "manufacturer": {"name": "Hikvision"},
                },
                "role": {"slug": "camera", "name": "Camera"},
            }
        )
    with pytest.raises(ValueError, match="role camera"):
        _mapping(
            {
                "name": "HIK-NONCAM-01",
                "primary_ip4": {"address": "10.61.0.14/24"},
                "device_type": {
                    "model": "DS-2CD2143G2-I",
                    "manufacturer": {"name": "Hikvision"},
                },
                "role": {"slug": "switch", "name": "Switch"},
            }
        )


def test_expanded_hikvision_camera_families_and_nvrs_map():
    ptz = _mapping(
        {
            "name": "CAM-PTZ-01",
            "primary_ip4": {"address": "10.61.0.20/24"},
            "device_type": {
                "model": "DS-2DE4425IW-DE",
                "manufacturer": {"name": "Hikvision"},
            },
            "role": {"slug": "camera"},
        }
    )
    assert ptz.platform == "isapi"
    assert ptz.device_type == "camera"

    hik_nvr = _mapping(
        {
            "name": "NVR-HQ-01",
            "primary_ip4": {"address": "10.61.0.21/24"},
            "device_type": {
                "model": "DS-7608NI-K2",
                "manufacturer": {"name": "Hikvision"},
            },
            "role": {"slug": "nvr"},
        }
    )
    assert hik_nvr.vendor == "hikvision"
    assert hik_nvr.platform == "nvr"
    assert hik_nvr.device_type == "nvr"
    assert hik_nvr.role == "nvr"
    assert hik_nvr.transport.model_dump() == {"type": "https", "port": 443}

    dahua_nvr = _mapping(
        {
            "name": "NVR-HQ-02",
            "primary_ip4": {"address": "10.61.0.22/24"},
            "device_type": {
                "model": "DHI-NVR5216-16P-4KS2E",
                "manufacturer": {"name": "Dahua"},
            },
            "role": {"slug": "nvr"},
        }
    )
    assert dahua_nvr.vendor == "dahua"
    assert dahua_nvr.platform == "nvr"
    assert dahua_nvr.device_type == "nvr"


def test_nvr_link_field_is_read_only_from_explicit_netbox_data():
    from app.inventory.netbox_import import _nvr_hostname

    assert _nvr_hostname({"name": "CAM-01"}) is None
    assert _nvr_hostname({"custom_fields": {"nvr": "NVR-HQ-01"}}) == "NVR-HQ-01"
    assert _nvr_hostname({"nvr_hostname": "NVR-HQ-02"}) == "NVR-HQ-02"
    assert _nvr_hostname({"custom_fields": {"nvr": " "}}) is None


def test_intent_params_accept_switch_firewall_ftd_server_storage_router_camera_or_nvr():
    assert NetboxImportParams.model_validate({}).device_kind == "switch"
    assert NetboxImportParams.model_validate({"device_kind": "switch"}).device_kind == "switch"
    assert NetboxImportParams.model_validate({"device_kind": "firewall"}).device_kind == "firewall"
    assert NetboxImportParams.model_validate({"device_kind": "ftd"}).device_kind == "ftd"
    assert NetboxImportParams.model_validate({"device_kind": "server"}).device_kind == "server"
    assert NetboxImportParams.model_validate({"device_kind": "storage"}).device_kind == "storage"
    assert NetboxImportParams.model_validate({"device_kind": "router"}).device_kind == "router"
    assert NetboxImportParams.model_validate({"device_kind": "camera"}).device_kind == "camera"
    assert NetboxImportParams.model_validate({"device_kind": "nvr"}).device_kind == "nvr"
    with pytest.raises(ValidationError):
        NetboxImportParams.model_validate({"device_kind": "printer"})


@pytest.mark.parametrize(
    "message,expected",
    [
        ("Import devices from NetBox", "switch"),
        ("Import switches from NetBox", "switch"),
        ("Add NetBox switches to devices", "switch"),
        ("Import firewalls from NetBox", "firewall"),
        ("Import firewall devices from NetBox", "firewall"),
        ("Add NetBox FTDs to devices", "ftd"),
        ("Import 4 FTDs and 1 FMC from NetBox", "ftd"),
        ("Import servers from NetBox", "server"),
        ("Add NetBox ProLiant servers to devices", "server"),
        ("Import storage from NetBox", "storage"),
        ("Add NetBox MSA arrays to devices", "storage"),
        ("Import routers from NetBox", "router"),
        ("Add NetBox MikroTik routers to devices", "router"),
        ("Import cameras from NetBox", "camera"),
        ("Add NetBox Hikvision cameras to devices", "camera"),
        ("Add NetBox Dahua cameras to devices", "camera"),
        ("Import NVRs from NetBox", "nvr"),
        ("Add NetBox recorders to devices", "nvr"),
        ("Confirm NetBox import", False),
        ("List devices from NetBox", None),
        ("Import switches from another CMDB", None),
    ],
)
def test_explicit_chat_workflow_recognition(message, expected):
    assert netbox_import_request(message) is expected
