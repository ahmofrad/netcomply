"""Wave-6 compliance reads: ACLs, VRFs, and Smart Licensing status.

All three use ntc-templates (fixture-tested); the ACL template emits a header
row per ACL with empty entry fields — those are folded into the normalized
ACL objects here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ntc_templates.parse import parse_output

from app.devices.cisco_ios.reads import _send


@dataclass(frozen=True)
class AclEntry:
    line: int | None
    action: str
    protocol: str
    source: str
    destination: str
    log: bool
    matches: int | None


@dataclass(frozen=True)
class Acl:
    name: str
    acl_type: str
    entries: tuple[AclEntry, ...]


def _endpoint(row: dict[str, Any], side: str) -> str:
    """Normalize a template src/dst endpoint into readable text."""
    if row.get(f"{side}_any"):
        return "any"
    if row.get(f"{side}_host"):
        return f"host {row[f'{side}_host']}"
    network = row.get(f"{side}_network") or ""
    wildcard = row.get(f"{side}_wildcard") or ""
    return f"{network} {wildcard}".strip() or "any"


async def get_acls(conn: Any, name: str | None = None) -> list[Acl]:
    rows = parse_output(
        platform="cisco_ios",
        command="show ip access-lists",
        data=await _send(conn, "show ip access-lists"),
    )
    acls: dict[str, Acl] = {}
    for row in rows or []:
        acl_name = row.get("acl_name") or ""
        if not acl_name or (name and acl_name != name):
            continue
        acl = acls.get(acl_name)
        if acl is None:
            acl = Acl(name=acl_name, acl_type=row.get("acl_type") or "", entries=())
            acls[acl_name] = acl
        if not row.get("line_num"):
            continue  # header row, not an entry
        acls[acl_name] = Acl(
            name=acl.name,
            acl_type=acl.acl_type,
            entries=acl.entries
            + (
                AclEntry(
                    line=int(row["line_num"]),
                    action=row.get("action") or "",
                    protocol=row.get("protocol") or "",
                    source=_endpoint(row, "src"),
                    destination=_endpoint(row, "dst"),
                    log=bool(row.get("log")),
                    matches=int(row["matches"]) if (row.get("matches") or "").isdigit() else None,
                ),
            ),
        )
    return list(acls.values())


@dataclass(frozen=True)
class Vrf:
    name: str
    default_rd: str
    protocols: str
    interfaces: tuple[str, ...]


async def list_vrfs(conn: Any) -> list[Vrf]:
    rows = parse_output(
        platform="cisco_ios", command="show vrf", data=await _send(conn, "show vrf")
    )
    return [
        Vrf(
            name=row.get("name", ""),
            default_rd=row.get("default_rd", ""),
            protocols=row.get("protocols", ""),
            interfaces=tuple(row.get("interfaces") or []),
        )
        for row in rows or []
    ]


@dataclass(frozen=True)
class LicenseStatus:
    smart_licensing_enabled: bool
    registration_status: str
    authorization_status: str
    smart_account: str | None
    virtual_account: str | None
    transport_type: str | None


async def get_license_status(conn: Any) -> LicenseStatus:
    rows = parse_output(
        platform="cisco_ios",
        command="show license status",
        data=await _send(conn, "show license status"),
    )
    row = rows[0] if rows else {}
    return LicenseStatus(
        smart_licensing_enabled=(row.get("sl_enabled") or "").upper() == "ENABLED",
        registration_status=row.get("reg_status") or "",
        authorization_status=(row.get("license_auth") or "").strip(),
        smart_account=(row.get("smart_acct") or "").strip() or None,
        virtual_account=(row.get("virt_acct") or "").strip() or None,
        transport_type=(row.get("transport_type") or "").strip() or None,
    )


_VLAN_SPEC_PART_RE = re.compile(r"^(\d+)(?:-(\d+))?$")


def expand_vlan_spec(spec: str) -> set[int]:
    """Expand a Cisco VLAN list spec ('1-3,5,7-9') into a set of IDs."""
    vlans: set[int] = set()
    for part in spec.split(","):
        m = _VLAN_SPEC_PART_RE.match(part.strip())
        if not m:
            continue
        start = int(m.group(1))
        end = int(m.group(2)) if m.group(2) else start
        vlans.update(range(start, end + 1))
    return vlans
