"""Previewable NetBox inventory import.

This is a deterministic inventory operation, not a device-write capability.
Only reviewed NetBox read tools supply untrusted data. The backend normalizes,
validates, classifies conflicts, and creates only rows from an owner-bound,
expiring preview. It never connects to or changes a network device.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Any, Literal, cast
from uuid import UUID

from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import DeviceCreate, SiteRef, TransportSpec
from app.audit.service import AuditService
from app.capabilities.registry import Capability
from app.core.config import get_settings
from app.core.enums import AuditEventType, RiskLevel
from app.core.errors import ErrorCode, NetcomplyError, ValidationFailedError
from app.integrations.mcp_client import ExternalTool, invoke_tool
from app.integrations.mcp_service import McpIntegrationService
from app.models.inventory import Device

NETBOX_SERVER = "netbox"
NETBOX_IMPORT_CAPABILITY = "netbox.inventory_import"
NETBOX_IMPORT_CONFIRM_CAPABILITY = "netbox.inventory_import_confirm"
IMPORT_PREVIEW_TTL_MINUTES = 30
IMPORT_MAX_CANDIDATES = 100


class NetboxImportParams(BaseModel):
    """Only a device-kind filter is accepted from interpreted intent."""

    model_config = ConfigDict(extra="forbid")
    device_kind: Literal[
        "switch", "firewall", "ftd", "server", "storage", "router", "camera", "nvr"
    ] = "switch"


class NetboxImportConfirmParams(BaseModel):
    """Confirmation is bound to a server-generated preview, never a client list."""

    model_config = ConfigDict(extra="forbid")
    preview_id: UUID


NETBOX_IMPORT_CAPABILITY_DEFINITION = Capability(
    name=NETBOX_IMPORT_CAPABILITY,
    version="1.0",
    description=(
        "Preview importing devices from the registered NetBox MCP server. "
        "Use for requests to list, synchronize, or add NetBox devices, firewalls, servers, "
        "storage arrays, MikroTik routers, Hikvision and Dahua cameras, and Hikvision and "
        "Dahua NVRs to local inventory. "
        "This reads NetBox only; it never connects to network devices. New devices have no "
        "credential profile until an administrator assigns one."
    ),
    operation_type="observe",
    access="read",
    risk=RiskLevel.LOW,
    permission="device.create",
    parameters_model=NetboxImportParams,
    approval_required=False,
    supported_platforms=frozenset(),
)

NETBOX_IMPORT_CONFIRM_CAPABILITY_DEFINITION = Capability(
    name=NETBOX_IMPORT_CONFIRM_CAPABILITY,
    version="1.0",
    description=(
        "Import the new devices in a current NetBox inventory preview. "
        "Use only when the user explicitly confirms a preview. Requires its exact preview_id. "
        "Creates local inventory records only; never contacts or configures network devices."
    ),
    operation_type="observe",
    access="read",
    risk=RiskLevel.LOW,
    permission="device.create",
    parameters_model=NetboxImportConfirmParams,
    approval_required=False,
    supported_platforms=frozenset(),
)


@dataclass(frozen=True)
class ImportRead:
    server: Any
    tool: Any
    arguments: dict[str, Any]
    result: dict[str, Any]


def import_capabilities() -> tuple[Capability, Capability]:
    return NETBOX_IMPORT_CAPABILITY_DEFINITION, NETBOX_IMPORT_CONFIRM_CAPABILITY_DEFINITION


def _text(value: Any, *, limit: int = 253) -> str | None:
    if isinstance(value, str):
        return value.strip()[:limit] or None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)[:limit]
    if isinstance(value, dict):
        for key in ("name", "label", "value", "slug", "display"):
            if key in value:
                return _text(value[key], limit=limit)
    return None


def _record(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _pick(row: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if row.get(key) not in (None, ""):
            return row[key]
    return None


def _management_ip(row: dict[str, Any]) -> str | None:
    raw = _pick(row, "management_ip", "primary_ip", "primary_ip4", "primary_ip6", "ip_address")
    if isinstance(raw, dict):
        raw = _pick(raw, "address", "ip", "name")
    if not isinstance(raw, str):
        return None
    try:
        interface = ipaddress.ip_interface(raw.strip())
    except ValueError:
        return None
    return str(interface.ip)


def _device_rows(structured: Any) -> list[dict[str, Any]] | None:
    if isinstance(structured, list):
        return [row for row in structured if isinstance(row, dict)]
    if not isinstance(structured, dict):
        return None
    for key in ("devices", "results", "items"):
        value = structured.get(key)
        if isinstance(value, list):
            return [row for row in value if isinstance(row, dict)]
    # A detailed single-device response is also valid source evidence.
    for key in ("device", "result"):
        if isinstance(structured.get(key), dict):
            return [structured[key]]
    if _pick(structured, "name", "hostname"):
        return [structured]
    return None


def _complete_record(row: dict[str, Any]) -> bool:
    return _management_ip(row) is not None and _pick(row, "platform", "device_type") is not None


def _switch_record(row: dict[str, Any]) -> bool:
    """Require affirmative switch evidence; never infer it from a hostname."""
    kind = (_text(_pick(row, "device_kind", "kind")) or "").lower()
    if kind == "switch":
        return True
    role = (_text(_pick(row, "role", "device_role")) or "").lower().replace("-", "_")
    return "switch" in role or role in {"access", "distribution", "core"}


def _firewall_record(row: dict[str, Any]) -> bool:
    """Require affirmative firewall or WAF evidence; never infer it from a hostname."""
    kind = (_text(_pick(row, "device_kind", "kind")) or "").lower()
    if kind in {"firewall", "waf"}:
        return True
    role = (_text(_pick(row, "role", "device_role")) or "").lower().replace("-", "_")
    return "firewall" in role or "waf" in role


def _router_record(row: dict[str, Any]) -> bool:
    kind = (_text(_pick(row, "device_kind", "kind")) or "").lower()
    if kind == "router":
        return True
    role = (_text(_pick(row, "role", "device_role")) or "").lower().replace("-", "_")
    return "router" in role


def _camera_record(row: dict[str, Any]) -> bool:
    """Require affirmative camera evidence; never infer it from a hostname."""
    kind = (_text(_pick(row, "device_kind", "kind")) or "").lower()
    if kind == "camera":
        return True
    role = (_text(_pick(row, "role", "device_role")) or "").lower().replace("-", "_")
    return "camera" in role and "nvr" not in role


def _nvr_record(row: dict[str, Any]) -> bool:
    """Require affirmative NVR/recorder evidence; never infer it from a hostname."""
    kind = (_text(_pick(row, "device_kind", "kind")) or "").lower()
    if kind in {"nvr", "recorder"}:
        return True
    role = (_text(_pick(row, "role", "device_role")) or "").lower().replace("-", "_")
    return "nvr" in role or "recorder" in role


_HIK_CAMERA_MODEL = re.compile(r"\b(?:i?ds-2(?:cd|de|df|dy|xc))[a-z0-9-]*")
_HIK_NVR_MODEL = re.compile(r"\b(?:i?ds-(?:7\d{3}|8[6-9]\d{2}|9[6]\d{2}))[a-z0-9-]*")
_DAHUA_NVR_MODEL = re.compile(r"(?:\bnvr\b|\bhcvr\b|dhi-nvr|dhi-hcvr|[a-z0-9-]*nvr[a-z0-9-]*)")


def _nvr_hostname(row: dict[str, Any]) -> str | None:
    """Read an explicit NVR link from reviewed NetBox fields only."""
    raw = _pick(row, "nvr_hostname", "nvr")
    if not raw:
        cf = row.get("custom_fields")
        if isinstance(cf, dict):
            raw = _pick(cf, "nvr_hostname", "nvr")
    if not raw:
        parent = row.get("parent_device")
        if isinstance(parent, dict) and _nvr_record(parent):
            raw = _pick(parent, "name", "hostname")
    return _text(raw, limit=253) if raw is not None else None


def _server_record(row: dict[str, Any]) -> bool:
    """Require affirmative server evidence; never infer it from a hostname."""
    kind = (_text(_pick(row, "device_kind", "kind")) or "").lower()
    if kind == "server":
        return True
    role = (_text(_pick(row, "role", "device_role")) or "").lower().replace("-", "_")
    return "server" in role


def _storage_record(row: dict[str, Any]) -> bool:
    """Require affirmative storage evidence; never infer it from a hostname."""
    kind = (_text(_pick(row, "device_kind", "kind")) or "").lower()
    if kind == "storage":
        return True
    role = (_text(_pick(row, "role", "device_role")) or "").lower().replace("-", "_")
    return "storage" in role


def _supported_msa_model(model: str | None) -> bool:
    """MSA 2040/2050/2060 arrays only; later generations are not mapped."""
    if not model or not model.strip():
        return True
    lower = model.lower()
    return any(generation in lower for generation in ("2040", "2050", "2060"))


def _management_record(row: dict[str, Any]) -> bool:
    kind = (_text(_pick(row, "device_kind", "kind")) or "").lower()
    if kind == "management":
        return True
    role = (_text(_pick(row, "role", "device_role")) or "").lower().replace("-", "_")
    if "management" in role or "fmc" in role:
        return True
    platform = (_text(row.get("platform")) or "").lower()
    device_type = (_text(_pick(row, "device_type", "type")) or "").lower()
    return platform == "fmc" or "management center" in device_type


def _is_ftd_candidate(row: dict[str, Any]) -> bool:
    device_type = (_text(_pick(row, "device_type", "type")) or "").lower()
    model = (_text(_pick(row, "model", "model_name")) or "").lower()
    if not model and isinstance(row.get("device_type"), dict):
        model = (_text(_pick(row["device_type"], "model", "display")) or "").lower()
    platform = (_text(row.get("platform")) or "").lower().replace(" ", "").replace("-", "")
    search = " ".join((platform, device_type, model))
    ftd_terms = ("threat defense", "ftdv", "firepower threat defense")
    return any(term in search for term in ftd_terms) or platform in {"ftd", "ftdv"}


def _mapping(row: dict[str, Any]) -> DeviceCreate:
    """Strict allow-listed mapping: unknown vendors/platforms are not guessed."""
    name = _text(_pick(row, "name", "hostname"))
    ip = _management_ip(row)
    if not name or not ip:
        raise ValueError("A hostname and primary management IP are required.")
    device_type = _text(_pick(row, "device_type", "type")) or ""
    model = _text(_pick(row, "model", "model_name"), limit=128)
    if not model and isinstance(row.get("device_type"), dict):
        model = _text(_pick(row["device_type"], "model", "display"), limit=128)
    manufacturer = (_text(_pick(row, "manufacturer", "vendor")) or "").lower()
    if not manufacturer and isinstance(row.get("device_type"), dict):
        manufacturer = (_text(row["device_type"].get("manufacturer")) or "").lower()
    platform = (_text(row.get("platform")) or "").lower().replace(" ", "").replace("-", "")
    search = " ".join((manufacturer, platform, device_type.lower(), (model or "").lower()))
    is_firewall = _firewall_record(row)
    is_router = _router_record(row)
    is_server = _server_record(row)
    is_storage = _storage_record(row)
    is_management = _management_record(row)
    is_msa = platform == "msa" or re.search(r"\bmsa\b", search) is not None
    is_enclosure = re.search(r"\b(d2700|d3610)\b", search) is not None
    is_hpe = (
        manufacturer in {"hpe", "hp", "hewlett packard", "hewlett-packard"}
        or "hewlett" in manufacturer
        or "proliant" in search
        or platform == "ilo"
    )
    vendor: Literal[
        "cisco", "fortinet", "hpe", "mikrotik", "hikvision", "dahua", "generic", "fake"
    ]
    is_mikrotik = "mikrotik" in manufacturer or "routeros" in search or re.search(
        r"\bccr\d", search
    ) is not None
    is_camera = _camera_record(row)
    is_nvr = _nvr_record(row)
    is_hikvision = (
        "hikvision" in manufacturer
        or platform == "isapi"
        or _HIK_CAMERA_MODEL.search(search) is not None
        or _HIK_NVR_MODEL.search(search) is not None
    )
    is_dahua = "dahua" in manufacturer or platform == "dahua"
    if is_nvr:
        if is_hikvision:
            if "hikvision" not in manufacturer or _HIK_NVR_MODEL.search(
                (model or "").lower()
            ) is None:
                raise ValueError(
                    "Only Hikvision NVR models (DS-7xxx, DS-8xxx, DS-96xx) are supported; "
                    "other Hikvision NVR models stay unsupported."
                )
            vendor, normalized_platform = "hikvision", "nvr"
        elif is_dahua:
            if "dahua" not in manufacturer or _DAHUA_NVR_MODEL.search(
                (model or "").lower()
            ) is None:
                raise ValueError(
                    "Only Dahua NVR models (NVR/HCVR) are supported; other Dahua models "
                    "stay unsupported."
                )
            vendor, normalized_platform = "dahua", "nvr"
        else:
            raise ValueError("Only Hikvision and Dahua NVRs are supported for role nvr.")
    elif is_hikvision or is_dahua:
        if not is_camera:
            raise ValueError(
                "Only role camera devices are supported for Hikvision and Dahua cameras."
            )
        if is_hikvision:
            if "hikvision" not in manufacturer or _HIK_CAMERA_MODEL.search(
                (model or "").lower()
            ) is None:
                raise ValueError(
                    "Only supported Hikvision IP camera families (DS-2CD, DS-2DE, DS-2DF, "
                    "DS-2DY, DS-2XC) are supported; other Hikvision models stay unsupported."
                )
            vendor, normalized_platform = "hikvision", "isapi"
        else:
            if "dahua" not in manufacturer:
                raise ValueError("Only Dahua cameras are supported for the Dahua platform.")
            vendor, normalized_platform = "dahua", "dahua"
    elif is_camera and get_settings().camera_onvif_import_enabled:
        # Opt-in coverage for other camera brands through the read-only ONVIF driver.
        vendor, normalized_platform = "generic", "onvif"
    elif is_mikrotik:
        if "mikrotik" not in manufacturer or not (
            platform == "routeros"
            or re.search(r"\bccr\d|\brouteros\b|\brouterboard\b", search) is not None
        ):
            raise ValueError(
                "Only MikroTik RouterOS routers with a MikroTik RouterOS/CCR model are supported."
            )
        vendor, normalized_platform = "mikrotik", "routeros"
    elif (
        platform == "fmc"
        or "firepower management center" in search
        or "secure firewall management center" in search
        or (name.lower().endswith("-fmc") or "cisco-fmc" in name.lower())
    ):
        vendor, normalized_platform = "cisco", "fmc"
    elif any(term in search for term in ("secure firewall", "threat defense")) or platform in {
        "ftd",
        "ftdv",
        "firepower",
    }:
        # Cisco Secure Firewall Threat Defense runs FTD software, not IOS-XE;
        # never map it to the cisco/iosxe driver.
        vendor, normalized_platform = "cisco", "ftd"
    elif is_msa or (is_hpe and (is_storage or is_enclosure)):
        if is_enclosure:
            raise ValueError(
                "HPE MSA expansion enclosures (D2700/D3610) have no standalone "
                "management path and are not supported. Add the parent MSA array instead."
            )
        if not is_msa or not _supported_msa_model(model):
            raise ValueError(
                "Only HPE MSA 2040, 2050, and 2060 storage arrays are supported."
            )
        vendor, normalized_platform = "hpe", "msa"
    elif is_hpe:
        if not (is_server or "proliant" in search or "ilo" in search or platform == "ilo"):
            raise ValueError(
                "Only HPE ProLiant servers are supported for the HPE iLO platform."
            )
        vendor, normalized_platform = "hpe", "ilo"
    elif "fortiweb" in search:
        vendor, normalized_platform = "fortinet", "fortiweb"
    elif any(term in search for term in ("fortinet", "fortigate", "fortios")):
        vendor, normalized_platform = "fortinet", "fortios"
    elif "asa" in platform.split() or platform in {"ciscoasa", "asa"} or "asa " in search:
        vendor, normalized_platform = "cisco", "asa"
    elif any(term in search for term in ("nxos", "nexus")):
        vendor, normalized_platform = "cisco", "nxos"
    elif any(term in search for term in ("cisco", "iosxe", "ios_xe", "catalyst", "isr", "asr")):
        if is_firewall:
            raise ValueError(
                "Only supported Cisco IOS/IOS-XE, NX-OS, ASA, FTD, FortiOS, FortiWeb, "
                "HPE iLO, HPE MSA, MikroTik RouterOS, Hikvision and Dahua cameras, and "
                "Hikvision and Dahua NVRs can be imported."
            )
        vendor = "cisco"
        normalized_platform = (
            "ios" if platform in {"ios", "ciscoios"} or "ciscoios" in search else "iosxe"
        )
    else:
        raise ValueError(
            "Only supported Cisco IOS/IOS-XE, NX-OS, ASA, FTD, FortiOS, FortiWeb, "
            "HPE iLO, HPE MSA, MikroTik RouterOS, and Hikvision and Dahua cameras "
            "can be imported."
        )
    device_type_out: Literal[
        "switch", "firewall", "router", "waf", "management", "server", "storage", "camera", "nvr"
    ] = (
        "nvr"
        if normalized_platform == "nvr"
        else "camera"
        if normalized_platform in {"isapi", "dahua", "onvif"}
        else "router"
        if normalized_platform == "routeros"
        else (
            "server"
            if normalized_platform == "ilo"
            else (
                "storage"
                if normalized_platform == "msa"
                else (
                    "management"
                    if normalized_platform in {"fmc", "fortimanager", "fortianalyzer"}
                    or is_management
                    else (
                        "waf"
                        if normalized_platform == "fortiweb"
                        else (
                            "firewall"
                            if is_firewall
                            or normalized_platform in {"fortios", "ftd", "asa"}
                            else ("router" if is_router else "switch")
                        )
                    )
                )
            )
        )
    )
    source_role = _text(_pick(row, "role", "device_role"), limit=32)
    normalized_role = (source_role or "").lower().replace("-", "_").replace(" ", "_")
    role_aliases = {
        "dist": "distribution",
        "distribution_switch": "distribution",
        "waf": "firewall",
        "router": "edge",
    }
    role: str | None = role_aliases.get(normalized_role, normalized_role)
    if role not in {
        "access",
        "core",
        "distribution",
        "edge",
        "firewall",
        "load_balancer",
        "server",
        "storage",
        "camera",
        "nvr",
        "out_of_band",
    }:
        role = None
    site = _text(row.get("site"), limit=64)
    return DeviceCreate(
        hostname=name,
        management_ip=ip,
        vendor=vendor,
        platform=normalized_platform,
        device_type=device_type_out,
        role=role,
        site=SiteRef(name=site, create=True) if site else None,
        location=_text(_pick(row, "location", "rack"), limit=256),
        tags=["netbox-import"],
        transport=TransportSpec(type="https", port=443)
        if normalized_platform
        in {
            "fortios",
            "fortiweb",
            "fortimanager",
            "fortianalyzer",
            "fmc",
            "ilo",
            "msa",
            "isapi",
            "dahua",
            "nvr",
            "onvif",
        }
        else TransportSpec(type="ssh", port=22),
        credential_profile_id=None,
        enabled=True,
    )


def _source_id(row: dict[str, Any], fallback: str) -> str:
    value = _text(_pick(row, "id", "device_id", "pk"), limit=64)
    return value or fallback


def normalize_candidates(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return device records with enough evidence to attempt strict mapping."""
    selected: list[dict[str, Any]] = []
    for row in rows:
        if (
            _switch_record(row)
            or _firewall_record(row)
            or _router_record(row)
            or _server_record(row)
            or _storage_record(row)
            or _camera_record(row)
            or _nvr_record(row)
            or _management_record(row)
        ) and _text(_pick(row, "name", "hostname")):
            selected.append(row)
    return selected


def _ftd_fmc_ips(rows: list[dict[str, Any]]) -> list[str]:
    ips: list[str] = []
    seen: set[str] = set()
    for row in rows:
        cf = row.get("custom_fields")
        if not isinstance(cf, dict):
            continue
        raw = cf.get("ftd_fmc")
        if not isinstance(raw, str) or not raw.strip():
            continue
        try:
            ip = str(ipaddress.ip_interface(raw.strip()).ip)
        except ValueError:
            continue
        if ip not in seen:
            seen.add(ip)
            ips.append(ip)
    return ips


async def _resolve_fmc_candidates(
    session: AsyncSession,
    actor: Any,
    server: Any,
    descriptors: dict[str, ExternalTool],
    fmc_ips: list[str],
) -> list[dict[str, Any]]:
    ip_tool = descriptors.get("netbox_ip_full") or descriptors.get("netbox_lookup_ip")
    if ip_tool is None or not fmc_ips:
        return []
    out: list[dict[str, Any]] = []
    for fmc_ip in fmc_ips:
        res = await invoke_tool(server, ip_tool, {"address": fmc_ip})
        await _audit_mcp_read(session, actor, server.id, ip_tool.name, res["success"])
        if not res.get("success"):
            continue
        structured = (res.get("data") or {}).get("structured")
        if not isinstance(structured, dict):
            continue
        vm_name: str | None = None
        vm_id: Any = None
        site_name: str | None = None
        dev = structured.get("device")
        if isinstance(dev, dict):
            vm_name = _text(_pick(dev, "name", "display"))
            vm_id = dev.get("id")
            site_name = _text(dev.get("site"))
        ip_records = structured.get("ip_records")
        if isinstance(ip_records, list):
            for rec in ip_records:
                if not isinstance(rec, dict):
                    continue
                assigned = rec.get("assigned_object")
                if isinstance(assigned, dict):
                    vm = assigned.get("virtual_machine") or assigned.get("device")
                    if isinstance(vm, dict):
                        vm_name = vm_name or _text(_pick(vm, "name", "display"))
                        vm_id = vm_id or vm.get("id")
        prefix = structured.get("prefix")
        if not site_name and isinstance(prefix, dict):
            site_name = _text(prefix.get("scope"))
        hostname = vm_name or ("Cisco-FMC" if len(fmc_ips) == 1 else f"Cisco-FMC-{fmc_ip}")
        out.append(
            {
                "id": f"vm-{vm_id}" if vm_id is not None else f"fmc-{fmc_ip}",
                "name": hostname,
                "primary_ip4": f"{fmc_ip}/32",
                "manufacturer": "Cisco",
                "platform": "fmc",
                "device_type": "Cisco Secure Firewall Management Center",
                "role": "management",
                "site": site_name,
            }
        )
    return out


async def preview_inventory(
    session: AsyncSession,
    actor,
    *,
    device_kind: Literal[
        "switch", "firewall", "ftd", "server", "storage", "router", "camera", "nvr"
    ] = "switch",
) -> dict[str, Any]:
    """Fetch reviewed NetBox reads, classify every candidate, but change no inventory."""
    actor.require("mcp.invoke")
    actor.require("device.create")
    integrations = McpIntegrationService(session)
    server = await integrations.by_name_for_user(NETBOX_SERVER, actor)
    if not server.enabled:
        raise NetcomplyError(
            "The NetBox MCP server is disabled.",
            code=ErrorCode.MCP_SERVER_DISABLED,
            http_status=409,
        )
    _, discovered_tools = await integrations.authorized_descriptors(actor, server.id)
    # The MCP SDK stub types this list as non-iterable; it is a normal list.
    tools = cast("list[ExternalTool]", discovered_tools)
    descriptors = {tool.name: tool for tool in tools}
    list_tool = descriptors.get("netbox_device_by_role")
    detail_tool = descriptors.get("netbox_device_full")
    if list_tool is None:
        raise ValidationFailedError(
            "The reviewed netbox_device_by_role tool is required for inventory import."
        )
    query_role = "firewall" if device_kind == "ftd" else device_kind
    arguments = _tool_arguments(list_tool, query_role)
    result = await invoke_tool(server, list_tool, arguments)
    await _audit_mcp_read(session, actor, server.id, list_tool.name, result["success"])
    if not result["success"]:
        raise ValidationFailedError(
            "NetBox did not return a device inventory. No devices were added."
        )
    structured = (result.get("data") or {}).get("structured")
    rows = _device_rows(structured)
    if rows is None:
        raise ValidationFailedError(
            "NetBox returned an unrecognized device-list shape. No devices were added."
        )
    candidates = normalize_candidates(rows)
    if device_kind == "ftd":
        candidates = [
            row for row in candidates if _is_ftd_candidate(row) or _management_record(row)
        ]
    elif device_kind == "firewall":
        candidates = [
            row for row in candidates if _firewall_record(row) or _management_record(row)
        ]
    elif device_kind == "server":
        candidates = [row for row in candidates if _server_record(row)]
    elif device_kind == "storage":
        candidates = [row for row in candidates if _storage_record(row)]
    elif device_kind == "router":
        candidates = [row for row in candidates if _router_record(row)]
    elif device_kind == "camera":
        candidates = [row for row in candidates if _camera_record(row)]
    elif device_kind == "nvr":
        candidates = [row for row in candidates if _nvr_record(row)]
    if device_kind in ("firewall", "ftd"):
        fmc_rows = await _resolve_fmc_candidates(
            session, actor, server, descriptors, _ftd_fmc_ips(candidates)
        )
        candidates.extend(fmc_rows)
    if len(candidates) > IMPORT_MAX_CANDIDATES:
        raise ValidationFailedError(
            f"The preview has more than {IMPORT_MAX_CANDIDATES} devices; "
            "narrow the NetBox inventory first."
        )
    existing = list((await session.execute(select(Device))).scalars().all())
    by_name = {row.hostname.casefold(): row for row in existing}
    by_ip = {str(row.management_ip): row for row in existing}
    candidates_out: list[dict[str, Any]] = []
    batch_by_name: dict[str, str] = {}
    batch_by_ip: dict[str, str] = {}
    for row in candidates:
        name = _text(_pick(row, "name", "hostname")) or "unnamed"
        source_id = _source_id(row, name)
        try:
            if not _complete_record(row):
                if detail_tool is None:
                    raise ValueError(
                        "Incomplete NetBox record and no reviewed netbox_device_full tool."
                    )
                detail = await _read_detail(server, detail_tool, row)
                await _audit_mcp_read(
                    session, actor, server.id, detail_tool.name, detail["success"]
                )
                if not detail["success"]:
                    raise ValueError("NetBox device details were unavailable.")
                detail_rows = _device_rows((detail.get("data") or {}).get("structured"))
                if not detail_rows:
                    raise ValueError("NetBox device details have an unrecognized shape.")
                detail_row = detail_rows[0]
                detail_name = _text(_pick(detail_row, "name", "hostname"))
                if detail_name is None or detail_name.casefold() != name.casefold():
                    raise ValueError("NetBox details did not match the requested device.")
                row = {
                    **row,
                    **{key: value for key, value in detail_row.items() if value is not None},
                }
            payload = _mapping(row)
            ip = str(payload.management_ip)
            same_name = by_name.get(payload.hostname.casefold())
            same_ip = by_ip.get(ip)
            if same_name and str(same_name.management_ip) == ip:
                status, reason = "existing", "Already in Netcomply; no changes made."
            else:
                conflicts = []
                if same_name:
                    conflicts.append(f"Hostname belongs to {same_name.management_ip}.")
                if same_ip:
                    conflicts.append(f"Management IP belongs to {same_ip.hostname}.")
                if payload.hostname.casefold() in batch_by_name:
                    conflicts.append(
                        "Hostname duplicates NetBox record "
                        f"{batch_by_name[payload.hostname.casefold()]}."
                    )
                if ip in batch_by_ip:
                    conflicts.append(f"Management IP duplicates NetBox record {batch_by_ip[ip]}.")
                if conflicts:
                    status, reason = "conflict", " ".join(conflicts)
                else:
                    status, reason = "new", "Ready to import without a credential profile."
                    batch_by_name[payload.hostname.casefold()] = source_id
                    batch_by_ip[ip] = source_id
            item: dict[str, Any] = {
                "source_id": source_id,
                "hostname": payload.hostname,
                "management_ip": ip,
                "vendor": payload.vendor,
                "platform": payload.platform,
                "device_type": payload.device_type,
                "role": payload.role,
                "site": payload.site.name if payload.site else None,
                "status": status,
                "reason": reason,
            }
            nvr_hostname = _nvr_hostname(row)
            if payload.device_type == "camera" and nvr_hostname:
                item["nvr_hostname"] = nvr_hostname
            if status == "new":
                item["device"] = payload.model_dump(mode="json")
        except (ValueError, ValidationError, NetcomplyError) as exc:
            item = {
                "source_id": source_id,
                "hostname": name,
                "management_ip": _management_ip(row),
                "status": "unsupported",
                "reason": str(exc)[:400],
            }
        candidates_out.append(item)
    new_count = sum(row["status"] == "new" for row in candidates_out)
    return {
        "source": {"server_id": str(server.id), "server_name": server.name, "tool": list_tool.name},
        "device_kind": device_kind,
        "total_remote_devices": len(rows),
        "total_switches": len(candidates_out),
        "new_count": new_count,
        "existing_count": sum(row["status"] == "existing" for row in candidates_out),
        "conflict_count": sum(row["status"] == "conflict" for row in candidates_out),
        "unsupported_count": sum(row["status"] == "unsupported" for row in candidates_out),
        "credential_profile_assigned": False,
        "device_connections_attempted": False,
        "candidates": candidates_out,
    }


def _tool_arguments(tool, role: str) -> dict[str, Any]:
    properties = tool.input_schema.get("properties", {})
    required = tool.input_schema.get("required", [])
    if not required:
        return {}
    if len(required) != 1:
        raise ValidationFailedError(
            "The NetBox role-list tool schema is not supported for automatic import."
        )
    key = required[0]
    if properties.get(key, {}).get("type") != "string" or not re.search(r"role|type|kind", key):
        raise ValidationFailedError("The NetBox role-list tool requires unsupported arguments.")
    return {key: role}


async def _read_detail(server, tool, row: dict[str, Any]) -> dict[str, Any]:
    properties = tool.input_schema.get("properties", {})
    required = tool.input_schema.get("required", [])
    if len(required) != 1:
        raise ValueError("The NetBox detail tool requires unsupported arguments.")
    key = required[0]
    spec = properties.get(key, {})
    raw = (
        _pick(row, "id", "pk")
        if spec.get("type") == "integer"
        else _pick(row, "name", "hostname", "id")
    )
    if spec.get("type") == "integer":
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ValueError(
                "NetBox did not provide the numeric device identifier needed for details."
            )
        value: Any = raw
    elif spec.get("type") == "string" and isinstance(raw, (str, int)):
        value = str(raw)
    else:
        raise ValueError("The NetBox detail tool has an unsupported device identifier.")
    return await invoke_tool(server, tool, {key: value})


async def _audit_mcp_read(session, actor, server_id, tool, success: bool) -> None:
    await AuditService(session).record(
        AuditEventType.MCP_TOOL_CALLED,
        actor_user_id=actor.id,
        metadata={
            "server_id": str(server_id),
            "tool": tool,
            "status": "SUCCESS" if success else "FAILED",
        },
    )


def public_preview(preview: dict[str, Any]) -> dict[str, Any]:
    """Never expose the internal create payload or preview ownership binding."""
    return {
        key: (
            [{k: v for k, v in item.items() if k != "device"} for item in value]
            if key == "candidates"
            else value
        )
        for key, value in preview.items()
        if key not in {"owner_user_id", "consumed_at"}
    }


def import_summary(preview: dict[str, Any], *, confirmed: bool = False) -> str:
    if confirmed:
        return (
            f"Imported {preview.get('created_count', 0)} devices from NetBox; "
            f"{preview.get('skipped_count', 0)} skipped, {preview.get('failed_count', 0)} failed. "
            "No credentials were assigned and no device connections were attempted. "
            "Existing devices and skipped records were not modified. "
            "Review the result for per-row outcomes."
        )
    return (
        f"NetBox preview: {preview['new_count']} new devices, "
        f"{preview['existing_count']} existing, {preview['conflict_count']} conflicts, "
        f"{preview['unsupported_count']} unsupported. No devices have been added yet.\n\n"
        "Review the result, then reply **Confirm NetBox import** to add only the new devices. "
        "Credentials will remain unassigned."
    )
