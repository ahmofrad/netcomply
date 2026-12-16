"""Deterministic mock AI provider for development and tests.

This is NOT an LLM. It pattern-matches a small set of request shapes so the
full pipeline (schema validation, capability checks, resolution, execution,
audit) can be exercised without an external provider. A real provider
implements the same Protocol and its output passes through the identical
validation path.
"""

from __future__ import annotations

import re
from typing import Any

_INTERFACE_RE = re.compile(
    r"\b(Gi(?:gabitEthernet)?\s?\d+(?:/\d+)+|Te\d+(?:/\d+)+|Fa\d+(?:/\d+)+)\b",
    re.IGNORECASE,
)
_ON_RE = re.compile(r"\b(?:on|of|for)\s+([A-Za-z0-9][A-Za-z0-9\-_.]*)")
_SHOW_CMD_RE = re.compile(r"\b(?:run|execute)\s+(show\s+[a-z0-9 \-\./]+?)\s*$", re.IGNORECASE)
_TAG_RE = re.compile(r"\btag(?:ged)?\s+([a-z0-9\-_]+)", re.IGNORECASE)
_MAC_RE = re.compile(
    r"(?<![0-9A-Fa-f])(?:[0-9A-Fa-f]{2}([:-])[0-9A-Fa-f]{2}(?:\1[0-9A-Fa-f]{2}){4}"
    r"|(?:[0-9A-Fa-f]{4}\.){2}[0-9A-Fa-f]{4})(?![0-9A-Fa-f])"
)


class MockAIProvider:
    name = "mock"

    async def interpret(
        self,
        message: str,
        *,
        context: list[dict[str, Any]],
        inventory_digest: list[dict[str, Any]],
    ) -> dict[str, Any]:
        text = message.strip()
        lower = text.lower()

        # CHAT-004: conversational references ("shutdown those two ports")
        # inherit interfaces/targets from the most recent user message in
        # bounded context. Backend still resolves and renders them explicitly.
        reference_text = text
        if ("those" in lower or "them" in lower or "these" in lower) and context:
            for entry in reversed(context):
                if entry.get("role") == "user" and (_INTERFACE_RE.search(entry.get("content", ""))):
                    reference_text = f"{text} {entry['content']}"
                    break

        targets = self._targets(reference_text, reference_text.lower(), inventory_digest)
        reason = f"Mock interpretation of: {text[:120]}"

        if "no shutdown" in lower or "no-shutdown" in lower or "unshut" in lower:
            interfaces = _INTERFACE_RE.findall(reference_text)
            actions = [
                {
                    "capability": "interface.no_shutdown",
                    "parameters": {"interface": i.replace(" ", "")},
                }
                for i in interfaces
            ]
            return {
                "intent_version": "1.0",
                "operation": "change",
                "targets": targets,
                "actions": actions,
                "reason": reason,
            }

        if "shutdown" in lower or "shut " in lower:
            interfaces = _INTERFACE_RE.findall(reference_text)
            actions = [
                {
                    "capability": "interface.shutdown",
                    "parameters": {"interface": i.replace(" ", "")},
                }
                for i in interfaces
            ]
            if not actions:
                actions = [{"capability": "interface.shutdown", "parameters": {}}]
            return {
                "intent_version": "1.0",
                "operation": "change",
                "targets": targets,
                "actions": actions,
                "reason": reason,
            }

        show_cmd = _SHOW_CMD_RE.search(text)
        if show_cmd:
            # The capture may include a trailing target clause ("... on SW01");
            # split it off — the target belongs to targets, not the command.
            command = re.split(r"\s+on\s+", show_cmd.group(1).strip(), maxsplit=1)[0]
            return {
                "intent_version": "1.0",
                "operation": "observe",
                "targets": targets,
                "actions": [{"capability": "cli.show", "parameters": {"command": command}}],
                "reason": reason,
            }

        # Diagnostic-session phrasing: "diagnose/dig into <device>" with no
        # specific known topic — hand the operator a bounded batch of the
        # standard health commands over one recorded session.
        if re.search(r"\b(diagnos\w*|troubleshoot\w*|dig into|health check)\b", lower):
            return {
                "intent_version": "1.0",
                "operation": "observe",
                "targets": targets,
                "actions": [
                    {
                        "capability": "cli.diagnostic",
                        "parameters": {
                            "commands": [
                                "show version",
                                "show interfaces status | include notconnect",
                                "show interfaces | include errors",
                                "show spanning-tree summary",
                                "show logging | begin Console logging",
                            ]
                        },
                    }
                ],
                "reason": reason,
            }

        # CRC / "sick ports" phrasing prefers the merged health view; plain
        # "errors" keeps the legacy interface.errors capability.
        if "crc" in lower or "sick" in lower or "which ports" in lower:
            return _observe(
                "interface.summary",
                {"errors_only": True},
                targets,
                reason,
            )
        if "error" in lower:
            return {
                "intent_version": "1.0",
                "operation": "observe",
                "targets": targets,
                "actions": [{"capability": "interface.errors", "parameters": {}}],
                "reason": reason,
            }

        if "ntp" in lower:
            return _observe("ntp.get", {}, targets, reason)
        if "dns" in lower or "name server" in lower or "name-server" in lower:
            return _observe("dns.get", {}, targets, reason)
        if "syslog" in lower or "log server" in lower:
            return _observe("syslog.get_servers", {}, targets, reason)
        if "snmp" in lower or "communit" in lower:
            return _observe("snmp.get_community", {}, targets, reason)
        if "port-security" in lower or "port security" in lower or "portsecurity" in lower:
            return _observe("port_security.list", {}, targets, reason)
        if "qos" in lower or "policy map" in lower or "policy-map" in lower:
            return _observe("qos.list", {}, targets, reason)
        if "tacacs" in lower or "radius" in lower or re.search(r"\baaa\b", lower):
            return _observe("security.get_aaa", {}, targets, reason)
        if "dot1x" in lower or "802.1x" in lower or "authentication session" in lower:
            return _observe("dot1x.list", {}, targets, reason)
        if "monitor session" in lower or re.search(r"\bspan\b", lower):
            return _observe("span.list", {}, targets, reason)
        if "transceiver" in lower or "optic" in lower or re.search(r"\bsfp\b", lower):
            return _observe("interface.get_transceiver", {}, targets, reason)
        if re.search(r"\bvtp\b", lower):
            return _observe("vtp.get", {}, targets, reason)
        if "etherchannel" in lower or "port-channel" in lower or "port channel" in lower:
            return _observe("etherchannel.list", {}, targets, reason)
        if "access list" in lower or "access-list" in lower or re.search(r"\bacl\b", lower):
            return _observe("acl.list", {}, targets, reason)
        if re.search(r"\bvrf\b", lower):
            return _observe("vrf.list", {}, targets, reason)
        if "license" in lower or "licence" in lower or "smart licensing" in lower:
            return _observe("license.get", {}, targets, reason)
        if "firewall" in lower and ("polic" in lower or "rule" in lower):
            return _observe("firewall.policy.list", {}, targets, reason)

        # A MAC endpoint-location question is more specific than the generic
        # "connected to" neighbor heuristic and must preserve the MAC filter.
        mac_match = _MAC_RE.search(text)
        if "mac" in lower and mac_match is not None:
            return _observe(
                "mac.list",
                {"mac_address": mac_match.group(0)},
                targets,
                reason,
            )
        # Wave-1 read patterns (checked in rough order of specificity)
        if "neighbor" in lower or "connected to" in lower or "cdp" in lower or "lldp" in lower:
            return _observe("neighbor.list", {}, targets, reason)
        if "vlan" in lower:
            return _observe("vlan.list", {}, targets, reason)
        if "mac" in lower and ("table" in lower or "address" in lower or "where" in lower):
            match = _MAC_RE.search(text)
            return _observe(
                "mac.list",
                {"mac_address": match.group(0)} if match else {},
                targets,
                reason,
            )
        if "arp" in lower:
            return _observe("arp.list", {}, targets, reason)
        if "spanning" in lower or "stp" in lower or "blocking" in lower:
            return _observe("spanningtree.list", {}, targets, reason)
        if "cpu" in lower or "memory" in lower or "resources" in lower or "overload" in lower:
            return _observe("system.get_resources", {}, targets, reason)
        if (
            "temperature" in lower
            or "power suppl" in lower
            or "fan" in lower
            or "environment" in lower
        ):
            return _observe("system.get_environment", {}, targets, reason)
        if "log" in lower or "syslog" in lower:
            return _observe("system.get_logs", {}, targets, reason)
        if "inventory" in lower or "hardware" in lower or "serial" in lower:
            return _observe("system.get_inventory", {}, targets, reason)
        if "stack" in lower:
            return _observe("stack.list", {}, targets, reason)
        if "err-disabled" in lower or "errdisabled" in lower:
            return _observe("interface.err_disabled", {}, targets, reason)
        if "poe" in lower or "power inline" in lower:
            return _observe("interface.get_power", {}, targets, reason)
        if (
            "clock" in lower
            or "ntp synced" in lower
            or "time sync" in lower
            or ("what time" in lower)
        ):
            return _observe("system.get_clock", {}, targets, reason)
        if "route" in lower or "routing table" in lower:
            return _observe("routing.get_routes", {}, targets, reason)
        if "ospf" in lower or "eigrp" in lower or "bgp" in lower or "adjacenc" in lower:
            proto = "bgp" if "bgp" in lower else ("eigrp" if "eigrp" in lower else "ospf")
            return _observe("routing.get_neighbors", {"protocol": proto}, targets, reason)
        if "dhcp" in lower or "lease" in lower or "binding" in lower:
            return _observe("dhcp.get_bindings", {}, targets, reason)
        if "hsrp" in lower or "vrrp" in lower or "redundan" in lower or "standby" in lower:
            return _observe("redundancy.list", {}, targets, reason)
        if "unsaved" in lower or "diff" in lower or ("config" in lower and "change" in lower):
            return _observe("config.diff", {}, targets, reason)

        if "admin users" in lower or "local users" in lower or "user accounts" in lower:
            return {
                "intent_version": "1.0",
                "operation": "observe",
                "targets": targets,
                "actions": [{"capability": "device.get_users", "parameters": {}}],
                "reason": reason,
            }

        days_match = re.search(r"(\d+)\s*days?", lower)
        if "unused" in lower or ("down" in lower and "days" in lower):
            min_days = int(days_match.group(1)) if days_match else 30
            return {
                "intent_version": "1.0",
                "operation": "observe",
                "targets": targets,
                "actions": [
                    {"capability": "interface.unused_ports", "parameters": {"min_days": min_days}}
                ],
                "reason": reason,
            }

        if "backup" in lower and "config" in lower:
            return {
                "intent_version": "1.0",
                "operation": "observe",
                "targets": targets,
                "actions": [{"capability": "config.backup", "parameters": {}}],
                "reason": reason,
            }

        if "running config" in lower or "get config" in lower or "show config" in lower:
            return {
                "intent_version": "1.0",
                "operation": "observe",
                "targets": targets,
                "actions": [{"capability": "device.get_config", "parameters": {}}],
                "reason": reason,
            }

        if "version" in lower or "facts" in lower or "device info" in lower:
            return {
                "intent_version": "1.0",
                "operation": "observe",
                "targets": targets,
                "actions": [{"capability": "device.get_facts", "parameters": {}}],
                "reason": reason,
            }

        if "interface" in lower or "port" in lower:
            params: dict[str, Any] = {}
            if "down" in lower or "not connected" in lower or "notconnect" in lower:
                params["oper_status"] = "down"
            if "admin down" in lower or "disabled" in lower:
                params["admin_status"] = "down"
            if "access" in lower:
                params["mode"] = "access"
            if "trunk" in lower:
                params["mode"] = "trunk"
            return {
                "intent_version": "1.0",
                "operation": "observe",
                "targets": targets,
                "actions": [{"capability": "interface.list", "parameters": params}],
                "reason": reason,
            }

        from app.core.errors import ErrorCode, NetcomplyError

        raise NetcomplyError(
            "Mock provider cannot interpret this request. Supported: list interfaces "
            "(optionally down/access), device facts, 'run show ...', 'shutdown Gi... on ...'.",
            code=ErrorCode.UNSUPPORTED_CAPABILITY,
            http_status=422,
        )

    _SCOPE_WORDS = {"all", "every", "each", "any", "the", "switches", "devices"}

    async def summarize(self, question: str, results_summary: dict[str, Any]) -> str:
        """Deterministic template summary (no LLM involved)."""
        parts: list[str] = []
        devices = results_summary.get("devices", [])
        for device in devices:
            hostname = device.get("hostname", "?")
            for item in device.get("results", []):
                rtype = item.get("result_type")
                if rtype == "interface_errors":
                    data = item.get("interfaces", {})
                    top = (data.get("top") or []) if isinstance(data, dict) else []
                    if top and (top[0].get("total_errors") or 0) > 0:
                        parts.append(
                            f"{top[0].get('short_name')} has the most errors on {hostname} "
                            f"({top[0]['total_errors']} total)"
                        )
                    else:
                        parts.append(f"no interface errors on {hostname}")
                elif rtype == "interfaces":
                    data = item.get("interfaces", [])
                    # Digest shape: {"count": n, "sample": [...]} after the
                    # runner compacts; raw list for direct calls.
                    count = data.get("count") if isinstance(data, dict) else len(data)
                    parts.append(f"{count} matching interface(s) on {hostname}")
                elif rtype == "firewall_policies":
                    data = item.get("firewall_policies", {})
                    if isinstance(data, dict) and "missing_av_profile" in data:
                        missing = data["missing_av_profile"]
                        total = data.get("count", 0)
                        parts.append(
                            f"{missing} of {total} firewall policies on {hostname} "
                            "have no Antivirus profile attached"
                        )
                        rows = data.get("missing_av_policies") or []
                        if rows:
                            lines = [
                                "| Policy ID | Name | Action | Status | UTM Status |",
                                "|---|---|---|---|---|",
                            ]
                            for p in rows:
                                lines.append(
                                    f"| {p.get('policy_id')} | {p.get('name') or '(empty)'} "
                                    f"| {p.get('action')} | {p.get('status')} "
                                    f"| {p.get('utm_status') or 'off'} |"
                                )
                            parts.append("\n".join(lines))
                    else:
                        rows = data if isinstance(data, list) else []
                        parts.append(f"{len(rows)} firewall policies on {hostname}")
                elif rtype == "users":
                    users = item.get("users", [])
                    parts.append(f"{len(users)} local account(s) on {hostname}")
                elif rtype == "facts":
                    facts = item.get("facts", {})
                    parts.append(
                        f"{hostname}: {facts.get('model', '?')} "
                        f"running {facts.get('os_version', '?')}"
                    )
                elif rtype == "backup":
                    parts.append(f"Config backed up on {hostname}")
                elif rtype == "config":
                    parts.append(f"Running config retrieved from {hostname}")
                elif rtype == "cli_output":
                    parts.append(f"Command completed on {hostname}")
                elif rtype == "clock":
                    clock = item.get("clock", {})
                    if isinstance(clock, dict) and clock.get("ntp_synced"):
                        parts.append(f"{hostname}: NTP synced ({clock.get('timezone', '?')})")
                    else:
                        parts.append(f"{hostname}: clock NOT NTP synchronized")
                elif (
                    rtype == "interfaces"
                    and item.get("interfaces")
                    and isinstance(item.get("interfaces"), list)
                ):
                    rows = item["interfaces"]
                    if rows and "crc_errors" in rows[0]:
                        # interface.summary shape: worst-first health rows.
                        # model_dump() omits total_errors (a property), so
                        # recompute it here.
                        def _total(r: dict) -> int:
                            return (
                                (r.get("input_errors") or 0)
                                + (r.get("output_errors") or 0)
                                + (r.get("crc_errors") or 0)
                            )

                        total = sum(_total(r) for r in rows)
                        worst = max(rows, key=_total)
                        parts.append(
                            f"{hostname}: {len(rows)} port(s) with errors "
                            f"(worst: {worst.get('short_name')}, {total} total)"
                        )
                    else:
                        parts.append(f"{len(rows)} interface(s) on {hostname}")
                elif rtype == "diagnostic_session":
                    data = item.get("commands", {})
                    count = data.get("command_count", 0) if isinstance(data, dict) else 0
                    failed = data.get("failed_commands", 0) if isinstance(data, dict) else 0
                    if failed:
                        parts.append(
                            f"Diagnostic session on {hostname}: {count} commands, {failed} failed"
                        )
                    else:
                        parts.append(
                            f"Diagnostic session on {hostname}: {count} commands ran clean"
                        )
                elif rtype == "error":
                    parts.append(f"{hostname}: {item.get('message', 'failed')}")
        if not parts:
            return "The task completed with no results."
        # Sentence parts join inline; a markdown table part stands alone.
        sentences = [p for p in parts if "\n" not in p]
        tables = [p for p in parts if "\n" in p]
        out = ("; ".join(sentences) + ".") if sentences else ""
        for t in tables:
            out = f"{out}\n\n{t}" if out else t
        return out

    async def title_for(self, first_message: str) -> str:
        """Deterministic title: first few words of the request."""
        words = first_message.strip().split()
        title = " ".join(words[:6])
        return (title[:60] + "…") if len(title) > 60 else title or "Untitled chat"

    @staticmethod
    def _targets(text: str, lower: str, inventory_digest: list[dict[str, Any]]) -> dict[str, Any]:
        devices: list[str] = []
        for d in inventory_digest:
            if d["hostname"].lower() in lower:
                devices.append(d["hostname"])
        # If the message names a device that matches nothing in inventory,
        # surface it as an explicit target so resolution fails loudly
        # (TARGET_NOT_FOUND) instead of silently widening to all devices.
        if not devices:
            on_match = _ON_RE.search(text)
            if on_match:
                token = on_match.group(1).rstrip(".,;?!")
                if token.lower() not in MockAIProvider._SCOPE_WORDS:
                    devices.append(token)
        filters: dict[str, Any] = {}
        tag = _TAG_RE.search(text)
        if tag:
            filters["tag"] = tag.group(1)
        if " hq " in f" {lower} " or lower.endswith(" hq"):
            filters["site"] = "HQ"
        if "branch" in lower:
            filters["site"] = "Branch"
        out: dict[str, Any] = {"devices": devices}
        if filters:
            out["device_filters"] = filters
        return out


def _observe(capability: str, parameters: dict, targets: dict, reason: str) -> dict:
    return {
        "intent_version": "1.0",
        "operation": "observe",
        "targets": targets,
        "actions": [{"capability": capability, "parameters": parameters}],
        "reason": reason,
    }
