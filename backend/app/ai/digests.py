"""Generalized, bounded, redacted result digests for summarization, agent_loop, and Q&A.

Every capability result passes through `digest_result_item` before reaching an
AI provider. Exact aggregates and counts are computed over the FULL payload,
then row lists are capped and redacted so prompts stay within budget while
preserving actionable values (MACs, IPs, ports, neighbors, policy IDs).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from app.core.security import redact_deep, redact_text

# Result types whose payloads hold a list of normalized records under a single
# primary key; generic fallback caps at 25 rows while reporting exact full count.
_DIGEST_LIST_TYPES = {
    "neighbors",
    "vlans",
    "mac_entries",
    "arp_entries",
    "spanning_tree",
    "logs",
    "inventory",
    "stack",
    "err_disabled",
    "power",
    "interfaces",
    "routes",
    "routing_neighbors",
    "dhcp_bindings",
    "redundancy",
    "port_security",
    "policies",
    "span_sessions",
    "dot1x_sessions",
    "transceivers",
    "bundles",
    "acls",
    "vrfs",
    "firewall_policies",
    "firewall_sessions",
    "vpn_tunnels",
    "vdoms",
    "vips",
    "firewall_services",
    "fmg_adoms",
    "fmg_devices",
    "fmg_packages",
    "faz_devices",
    "faz_logs",
    "waf_policies",
    "waf_server_pools",
    "waf_virtual_servers",
    "waf_certs",
    "waf_attack_logs",
    "waf_traffic_logs",
    "waf_ip_lists",
}


def _count_by(rows: Sequence[dict[str, Any]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        val = row.get(key)
        if val not in (None, ""):
            s = str(val)
            counts[s] = counts.get(s, 0) + 1
    return counts


def _digest_interfaces(payload: dict[str, Any]) -> dict[str, Any]:
    interfaces = payload.get("interfaces") or []
    by_oper = _count_by(interfaces, "oper_status")
    by_admin = _count_by(interfaces, "admin_status")
    out: dict[str, Any] = {
        "count": len(interfaces),
        "by_oper_status": by_oper,
        "by_admin_status": by_admin,
        "sample": [
            {
                "short_name": i.get("short_name") or i.get("name"),
                "admin_status": i.get("admin_status"),
                "oper_status": i.get("oper_status"),
                "mode": i.get("mode"),
                "access_vlan": i.get("access_vlan"),
                "description": i.get("description"),
            }
            for i in interfaces[:15]
            if isinstance(i, dict)
        ],
    }
    # interface.summary includes crc_errors/input_errors/output_errors
    if interfaces and isinstance(interfaces[0], dict) and "crc_errors" in interfaces[0]:
        with_errors = [
            i
            for i in interfaces
            if isinstance(i, dict)
            and (
                (i.get("input_errors") or 0)
                + (i.get("output_errors") or 0)
                + (i.get("crc_errors") or 0)
            )
            > 0
        ]
        out["with_errors"] = len(with_errors)
        out["error_sample"] = [
            {
                "short_name": i.get("short_name") or i.get("name"),
                "input_errors": i.get("input_errors") or 0,
                "output_errors": i.get("output_errors") or 0,
                "crc_errors": i.get("crc_errors") or 0,
                "oper_status": i.get("oper_status"),
            }
            for i in with_errors[:10]
        ]
    return out


def _digest_firewall_policies(payload: dict[str, Any]) -> dict[str, Any]:
    policies = payload.get("firewall_policies") or []
    by_utm: dict[str, int] = {}
    by_av: dict[str, int] = {}
    by_action: dict[str, int] = {}
    disabled_count = 0
    unlogged_count = 0
    missing_av: list[int] = []
    missing_av_rows: list[dict[str, Any]] = []
    for p in policies:
        if not isinstance(p, dict):
            continue
        utm = p.get("utm_status") or ""
        if utm:
            by_utm[utm] = by_utm.get(utm, 0) + 1
        av = p.get("av_profile") or ""
        if av:
            by_av[av] = by_av.get(av, 0) + 1
        else:
            pid = p.get("policy_id")
            if pid is not None:
                missing_av.append(pid)
            if len(missing_av_rows) < 100:
                missing_av_rows.append(
                    {
                        "policy_id": pid,
                        "name": p.get("name"),
                        "action": p.get("action"),
                        "status": p.get("status"),
                        "utm_status": p.get("utm_status"),
                    }
                )
        action = p.get("action") or ""
        if action:
            by_action[action] = by_action.get(action, 0) + 1
        if str(p.get("status", "")).lower() == "disable":
            disabled_count += 1
        if str(p.get("log_traffic", "")).lower() in ("", "disable"):
            unlogged_count += 1

    # No unfiltered sample: aggregates + missing_av_policies answer both
    # "how many" and "which", and duplicating 25 raw rows would blow the
    # summarizer's input budget.
    return {
        "count": len(policies),
        "by_utm_status": by_utm,
        "by_av_profile": by_av,
        "by_action": by_action,
        "disabled_count": disabled_count,
        "unlogged_count": unlogged_count,
        "missing_av_profile": len(missing_av),
        "missing_av_policy_ids": missing_av,
        "missing_av_policies": missing_av_rows,
    }


def digest_result_item(result_type: str, status: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Compact one task-result payload for the AI summarizer and agent_loop."""
    item: dict[str, Any] = {"result_type": result_type, "status": status}
    if result_type == "interface_errors":
        interfaces = payload.get("interfaces") or []
        item["interfaces"] = {
            "count": len(interfaces),
            "with_errors": sum(1 for i in interfaces if (i.get("total_errors") or 0) > 0),
            "top": interfaces[:10],
        }
    elif result_type == "interfaces":
        item["interfaces"] = _digest_interfaces(payload)
    elif result_type == "firewall_policies":
        item["firewall_policies"] = _digest_firewall_policies(payload)
    elif result_type == "waf_certs":
        certs = payload.get("waf_certs") or []
        expiring = [
            c
            for c in certs
            if isinstance(c, dict) and c.get("status") in {"expired", "expiring_soon"}
        ]
        item["waf_certs_count"] = len(certs)
        item["expired_count"] = sum(
            1 for c in certs if isinstance(c, dict) and c.get("status") == "expired"
        )
        item["expiring_soon_count"] = sum(
            1 for c in certs if isinstance(c, dict) and c.get("status") == "expiring_soon"
        )
        item["expiring_certs"] = expiring[:25]
        item["waf_certs"] = certs[:25]
    elif result_type == "waf_server_pools":
        pools = payload.get("waf_server_pools") or []
        unhealthy = [
            p
            for p in pools
            if isinstance(p, dict) and (p.get("healthy_count") or 0) < (p.get("member_count") or 0)
        ]
        item["waf_server_pools_count"] = len(pools)
        item["unhealthy_pools_count"] = len(unhealthy)
        item["unhealthy_pools"] = [p.get("name") for p in unhealthy[:25]]
        item["waf_server_pools"] = pools[:25]
    elif result_type == "mac_entries":
        entries = payload.get("mac_entries") or []
        vlans = sorted(
            {
                int(e["vlan_id"])
                for e in entries
                if isinstance(e, dict) and isinstance(e.get("vlan_id"), int)
            }
        )
        ports = sorted(
            {str(e.get("port")) for e in entries if isinstance(e, dict) and e.get("port")}
        )
        item["mac_entries_count"] = len(entries)
        item["vlans"] = vlans[:20]
        item["ports"] = ports[:25]
        item["mac_entries"] = entries[:25]
    elif result_type == "arp_entries":
        entries = payload.get("arp_entries") or []
        item["arp_entries_count"] = len(entries)
        item["interfaces"] = sorted(
            {str(e.get("interface")) for e in entries if isinstance(e, dict) and e.get("interface")}
        )[:20]
        item["arp_entries"] = entries[:25]
    elif result_type == "neighbors":
        rows = payload.get("neighbors") or []
        item["neighbors_count"] = len(rows)
        item["protocols"] = _count_by(rows, "protocol")
        item["neighbor_hostnames"] = [
            r.get("neighbor_hostname")
            for r in rows[:25]
            if isinstance(r, dict) and r.get("neighbor_hostname")
        ]
        item["neighbors"] = rows[:25]
    elif result_type == "routes":
        rows = payload.get("routes") or []
        item["routes_count"] = len(rows)
        item["by_protocol"] = _count_by(rows, "protocol")
        item["routes"] = rows[:25]
    elif result_type == "routing_neighbors":
        rows = payload.get("neighbors") or []
        unhealthy = [
            r
            for r in rows
            if isinstance(r, dict)
            and str(r.get("state", "")).lower() not in {"full", "established", "2way", "up"}
        ]
        item["neighbors_count"] = len(rows)
        item["by_protocol"] = _count_by(rows, "protocol")
        item["by_state"] = _count_by(rows, "state")
        item["unhealthy_neighbors"] = unhealthy[:15]
        item["neighbors"] = rows[:25]
    elif result_type == "err_disabled":
        rows = payload.get("interfaces") or []
        item["interfaces_count"] = len(rows)
        item["by_reason"] = _count_by(rows, "reason")
        item["interfaces"] = rows[:25]
    elif result_type == "logs":
        rows = payload.get("logs") or []
        item["logs_count"] = len(rows)
        item["by_severity"] = _count_by(rows, "severity")
        item["logs"] = [
            {
                "timestamp": r.get("timestamp"),
                "severity": r.get("severity"),
                "mnemonic": r.get("mnemonic"),
                "message": redact_text(str(r.get("message", "")))[:200],
            }
            for r in rows[:20]
            if isinstance(r, dict)
        ]
    elif result_type == "resources":
        res = payload.get("resources") or {}
        if isinstance(res, dict):
            summary = dict(res)
            total = res.get("memory_total_bytes")
            used = res.get("memory_used_bytes")
            if isinstance(total, (int, float)) and total > 0 and isinstance(used, (int, float)):
                summary["memory_used_pct"] = round((used / total) * 100, 1)
            item["resources"] = summary
        else:
            item["resources"] = res
    elif result_type == "environment":
        env = payload.get("environment") or {}
        if isinstance(env, dict):
            psus = env.get("power_supplies") or []
            item["environment"] = {
                **env,
                "psu_count": len(psus),
                "psu_non_ok": [
                    p
                    for p in psus
                    if isinstance(p, dict)
                    and str(p.get("status", "")).lower() not in {"ok", "good", "normal", "up"}
                ][:10],
            }
        else:
            item["environment"] = env
    elif result_type == "transceivers":
        rows = payload.get("transceivers") or []
        item["transceivers_count"] = len(rows)
        item["transceivers"] = rows[:25]
    elif result_type == "users":
        item["users"] = payload.get("users") or []
    elif result_type == "facts":
        item["facts"] = payload.get("facts") or {}
    elif result_type in {"cli_output", "config"}:
        key = "output" if result_type == "cli_output" else "config"
        if result_type == "cli_output" and "command" in payload:
            item["command"] = payload["command"]
        item[key] = redact_text(str(payload.get(key, "")))[:1200]
    elif result_type == "diagnostic_session":
        commands = []
        for c in payload.get("commands") or []:
            if isinstance(c, dict):
                copy_c = dict(c)
                if isinstance(copy_c.get("output"), str):
                    copy_c["output"] = redact_text(copy_c["output"])[:400]
                commands.append(copy_c)
        item["commands"] = {
            "command_count": payload.get("command_count", len(commands)),
            "failed_commands": payload.get("failed_commands", 0),
            "truncated": payload.get("truncated", False),
            "list": commands[:10],
        }
    elif result_type == "backup":
        item.update(payload)
    elif result_type in {
        "clock",
        "services",
        "aaa",
        "vtp",
        "license",
        "config_diff",
        "ha_status",
        "policy_lookup",
        "fmg_install_preview",
    }:
        item.update(payload)
    elif result_type in _DIGEST_LIST_TYPES:
        for key, value in payload.items():
            if isinstance(value, list):
                item[f"{key}_count"] = len(value)
                item[key] = value[:25]
            else:
                item[key] = value
    elif result_type == "error":
        item.update({k: v for k, v in payload.items() if k in {"error_code", "message"}})
    else:
        # Generic safe fallback for any newly added result_type.
        for key, value in payload.items():
            if isinstance(value, list):
                item[f"{key}_count"] = len(value)
                item[key] = value[:15]
            elif isinstance(value, str):
                item[key] = redact_text(value)[:500]
            else:
                item[key] = value
    return redact_deep(item)


def shrink_digest(digest: dict[str, Any]) -> dict[str, Any]:
    """Return a smaller, still-valid copy of the summarizer digest.

    Row-level lists are dropped at any depth while aggregates, counts, and
    scalar metrics survive so oversize digests degrade cleanly without invalid JSON.
    """
    drop = {
        "sample",
        "error_sample",
        "missing_av_policies",
        "top",
        "mac_entries",
        "arp_entries",
        "neighbors",
        "routes",
        "logs",
        "transceivers",
        "firewall_sessions",
        "vpn_tunnels",
        "vips",
        "firewall_services",
        "faz_logs",
        "fmg_devices",
        "fmg_packages",
        "waf_certs",
        "waf_server_pools",
        "waf_attack_logs",
        "waf_traffic_logs",
        "waf_virtual_servers",
        "waf_policies",
        "waf_ip_lists",
        "list",
    }

    def _slim(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: _slim(v) for k, v in value.items() if k not in drop}
        if isinstance(value, list):
            return [_slim(v) for v in value]
        return value

    return _slim(digest)


def build_followup_evidence(
    rows: Sequence[Any],
    device_names: Mapping[uuid.UUID, str],
    *,
    round_index: int = 0,
    max_items: int = 12,
    max_chars: int = 4500,
) -> dict[str, Any]:
    """Build a bounded, redacted, value-bearing round digest for agent_loop."""
    entries: list[dict[str, Any]] = []
    for row in rows[:max_items]:
        did = getattr(row, "device_id", None)
        hostname = device_names.get(did, "unknown") if did is not None else "external"
        payload = getattr(row, "result_json", None) or {}
        digested = digest_result_item(
            getattr(row, "result_type", "data"),
            getattr(row, "status", "UNKNOWN"),
            payload,
        )
        entries.append({"hostname": hostname, **digested})

    bundle: dict[str, Any] = {"round": round_index, "items": entries}
    encoded = json.dumps(bundle, default=str)
    if len(encoded) > max_chars:
        bundle = shrink_digest(bundle)
        encoded = json.dumps(bundle, default=str)
        if len(encoded) > max_chars:
            # Trim tail items deterministically while preserving valid JSON.
            trimmed: list[dict[str, Any]] = []
            for entry in entries:
                candidate = {"round": round_index, "items": trimmed + [shrink_digest(entry)]}
                if len(json.dumps(candidate, default=str)) > max_chars:
                    break
                trimmed.append(shrink_digest(entry))
            bundle = {"round": round_index, "items": trimmed, "truncated": True}
    return redact_deep(bundle)


def build_session_results_digest(
    tasks_with_results: Sequence[tuple[Any, Sequence[Any]]],
    device_names: Mapping[uuid.UUID, str],
    *,
    max_tasks: int = 3,
    max_chars: int = 6000,
) -> list[dict[str, Any]]:
    """Build bounded, redacted prior task digests for conversational Q&A turns."""
    out: list[dict[str, Any]] = []
    for task, rows in tasks_with_results[:max_tasks]:
        devices_list: list[dict[str, Any]] = []
        by_dev: dict[str, dict[str, Any]] = {}
        for row in rows[:15]:
            did = getattr(row, "device_id", None)
            hostname = device_names.get(did, "unknown") if did is not None else "external"
            bucket = by_dev.setdefault(hostname, {"hostname": hostname, "results": []})
            bucket["results"].append(
                digest_result_item(
                    getattr(row, "result_type", "data"),
                    getattr(row, "status", "UNKNOWN"),
                    getattr(row, "result_json", None) or {},
                )
            )
        devices_list = list(by_dev.values())
        task_entry = {
            "task_id": str(task.id),
            "task_type": task.task_type,
            "status": task.status,
            "prompt": redact_text(str(task.original_prompt or ""))[:200],
            "devices": devices_list,
        }
        candidate = out + [task_entry]
        if len(json.dumps(candidate, default=str)) > max_chars:
            shrunk_entry = {
                **task_entry,
                "devices": shrink_digest({"devices": devices_list})["devices"],
            }
            if len(json.dumps(out + [shrunk_entry], default=str)) <= max_chars:
                out.append(shrunk_entry)
            break
        out.append(task_entry)
    return redact_deep(out)
