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
_IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


class MockAIProvider:
    name = "mock"

    async def interpret_chat_turn(
        self,
        message: str,
        *,
        context: list[dict[str, Any]],
        inventory_digest: list[dict[str, Any]],
        session_results: list[dict[str, Any]] | None = None,
        knowledge_context: list[dict[str, Any]] | None = None,
        repair_hint: str | None = None,
    ) -> dict[str, Any]:
        """Deterministic Q&A detection for prior session results, knowledge base, or catalog."""
        lower = message.strip().lower()
        qa_triggers = (
            "explain",
            "what did",
            "summarize",
            "summary",
            "which of those",
            "mean",
            "why did that",
            "what capabilities",
            "what can you do",
            "which devices",
            "how many devices",
            "according to",
            "knowledge base",
            "sop",
            "ip plan",
            "architecture",
            "diagram",
            "what subnet",
            "which subnet",
            "what vlan",
            "which vlan",
            "how do we",
        )
        has_device_action_verb = any(
            verb in lower
            for verb in (
                "shutdown",
                "no shutdown",
                "run show",
                "execute show",
                "check ",
                "show me ",
            )
        )
        if any(t in lower for t in qa_triggers) and not has_device_action_verb:
            if "capabilit" in lower or "what can you do" in lower:
                from app.capabilities import registry as capability_registry

                caps = capability_registry.all_capabilities()
                reads = sum(1 for c in caps if c.access == "read")
                writes = sum(1 for c in caps if c.access == "write")
                platforms = sorted({p for c in caps for p in c.supported_platforms})
                return {
                    "intent_version": "1.0",
                    "operation": "answer",
                    "answer": (
                        f"Netcomply currently has {len(caps)} registered capabilities "
                        f"({reads} read-only, {writes} approval-gated writes) across platforms: "
                        f"{', '.join(platforms)}."
                    ),
                    "referenced_task_ids": [],
                    "reason": "Answered from capability catalog.",
                }
            if "devices" in lower and inventory_digest:
                names = [d["hostname"] for d in inventory_digest[:10]]
                more = len(inventory_digest) - len(names)
                suffix = f" (+{more} more)" if more > 0 else ""
                return {
                    "intent_version": "1.0",
                    "operation": "answer",
                    "answer": (
                        f"There are {len(inventory_digest)} managed device(s) in inventory: "
                        f"{', '.join(names)}{suffix}."
                    ),
                    "referenced_task_ids": [],
                    "reason": "Answered from inventory digest.",
                }
            if knowledge_context:
                lines = []
                for item in knowledge_context[:3]:
                    if item.get("snippet"):
                        title = item.get("title", "Knowledge Base")
                        stype = item.get("source_type", "note")
                        snippet = str(item.get("snippet", "")).strip()
                        lines.append(f"From **{title}** ({stype}): {snippet}")
                if lines:
                    return {
                        "intent_version": "1.0",
                        "operation": "answer",
                        "answer": "\n\n".join(lines),
                        "referenced_task_ids": [],
                        "reason": "Answered from Knowledge Base excerpts.",
                    }
            if session_results:
                latest = session_results[0]
                summary = await self.summarize(message, {"devices": latest.get("devices", [])})
                return {
                    "intent_version": "1.0",
                    "operation": "answer",
                    "answer": summary,
                    "referenced_task_ids": [latest["task_id"]],
                    "reason": "Answered from prior session task results.",
                }
        return await self.interpret(message, context=context, inventory_digest=inventory_digest)

    async def interpret_followup(
        self,
        original_prompt: str,
        *,
        evidence_rounds: list[dict[str, Any]],
        inventory_digest: list[dict[str, Any]],
        executed_steps: list[dict[str, Any]],
        repair_hint: str | None = None,
    ) -> dict[str, Any]:
        """Deterministic multi-step troubleshooting for mock/dev mode."""
        lower = original_prompt.lower()
        ran_caps = {s.get("capability") for s in executed_steps}
        all_items = [
            item
            for r in evidence_rounds
            for item in (r.get("items") or [])
            if isinstance(item, dict)
        ]

        # Pattern 1: Trace/locate an IP -> ARP found MAC -> search MAC table on access switches.
        if (
            "where" in lower or "locate" in lower or "trace" in lower
        ) and "mac.list" not in ran_caps:
            discovered_mac: str | None = None
            for item in all_items:
                if item.get("result_type") == "arp_entries":
                    entries = item.get("arp_entries") or []
                    for entry in entries:
                        if isinstance(entry, dict) and entry.get("mac_address"):
                            if (
                                entry.get("ip_address")
                                and str(entry["ip_address"]) in original_prompt
                            ):
                                discovered_mac = str(entry["mac_address"])
                                break
                            if discovered_mac is None:
                                discovered_mac = str(entry["mac_address"])
            if discovered_mac:
                switch_targets = [
                    d["hostname"]
                    for d in inventory_digest
                    if d.get("enabled", True)
                    and d.get("platform") in {"ios", "iosxe", "fake", "nxos"}
                ][:5]
                if switch_targets:
                    return _observe(
                        "mac.list",
                        {"mac_address": discovered_mac},
                        {"devices": switch_targets},
                        f"Locate discovered MAC {discovered_mac} across switches",
                    )

        # Pattern 2: Locate MAC -> found on switch + port -> check interface health.
        if (
            ("where" in lower or "locate" in lower or "trace" in lower or "troubleshoot" in lower)
            and "mac.list" in ran_caps
            and "interface.summary" not in ran_caps
        ):
            for item in all_items:
                if item.get("result_type") == "mac_entries" and (item.get("mac_entries") or []):
                    host = item.get("hostname")
                    if host and host != "unknown":
                        return _observe(
                            "interface.summary",
                            {},
                            {"devices": [host]},
                            f"Inspect interface health on {host} where MAC was found",
                        )

        return {"done": True, "reason": "Existing results are sufficient for this request."}

    async def interpret(
        self,
        message: str,
        *,
        context: list[dict[str, Any]],
        inventory_digest: list[dict[str, Any]],
        knowledge_context: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        result = await self._interpret_impl(
            message,
            context=context,
            inventory_digest=inventory_digest,
            knowledge_context=knowledge_context,
        )
        lower = message.strip().lower()
        op = result.get("operation")
        if op == "change" and any(
            kw in lower for kw in ("dry run", "dry-run", "plan only", "preview change")
        ):
            result["operation"] = "plan"
        elif op == "observe" and (lower.startswith("verify ") or " verify " in lower):
            result["operation"] = "verify"
        return result

    async def _interpret_impl(
        self,
        message: str,
        *,
        context: list[dict[str, Any]],
        inventory_digest: list[dict[str, Any]],
        knowledge_context: list[dict[str, Any]] | None = None,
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
        cmd_lower = lower
        for dev_name in targets.get("devices", []):
            cmd_lower = cmd_lower.replace(dev_name.lower(), " ")
        if "ipsec" in cmd_lower or re.search(r"\bvpn\b", cmd_lower):
            return _observe("vpn.ipsec.list", {}, targets, reason)
        if re.search(r"\bvdoms?\b", cmd_lower):
            return _observe("vdom.list", {}, targets, reason)
        if (
            re.search(r"\bha\b", cmd_lower)
            or "high availability" in cmd_lower
            or "ha status" in cmd_lower
        ):
            return _observe("ha.status", {}, targets, reason)
        if "vip" in cmd_lower or "virtual ip" in cmd_lower or "dnat" in cmd_lower:
            return _observe("firewall.vip.list", {}, targets, reason)
        if "firewall service" in cmd_lower or "service object" in cmd_lower:
            return _observe("firewall.service.list", {}, targets, reason)
        if (
            "policy lookup" in cmd_lower
            or "policy-lookup" in cmd_lower
            or "would traffic" in cmd_lower
        ):
            ips = _IP_RE.findall(text)
            if len(ips) >= 2:
                port_m = re.search(r"\b(?:port|tcp|udp)[/:\s]+(\d{1,5})\b", cmd_lower)
                lookup_params: dict[str, Any] = {
                    "src_ip": ips[0],
                    "dst_ip": ips[1],
                    "protocol": "udp" if "udp" in cmd_lower else "tcp",
                }
                if port_m:
                    lookup_params["dst_port"] = int(port_m.group(1))
                return _observe("firewall.policy.lookup", lookup_params, targets, reason)
        if "session" in cmd_lower or "conntrack" in cmd_lower:
            return _observe("firewall.session.list", {}, targets, reason)
        if "install preview" in cmd_lower:
            return _observe(
                "fortimanager.install.preview", {"adom": "root", "device": "FW-01"}, targets, reason
            )
        if "adom" in cmd_lower:
            return _observe("fortimanager.adom.list", {}, targets, reason)
        if "policy package" in cmd_lower or "packages" in cmd_lower:
            return _observe("fortimanager.package.list", {}, targets, reason)
        if "managed device" in cmd_lower:
            return _observe("fortimanager.device.list", {}, targets, reason)
        if "fortianalyzer" in lower or "attack log" in cmd_lower or "traffic log" in cmd_lower:
            if (
                "waf" in cmd_lower
                or "fortiweb" in cmd_lower
                or any(
                    "waf" in d.get("hostname", "").lower() or d.get("platform") == "fortiweb"
                    for d in inventory_digest
                    if d.get("hostname") in targets.get("devices", [])
                )
            ):
                cap = "waf.logs.attack" if "attack" in cmd_lower else "waf.logs.traffic"
                return _observe(cap, {}, targets, reason)
            ltype = (
                "attack"
                if "attack" in cmd_lower
                else ("event" if "event" in cmd_lower else "traffic")
            )
            return _observe("fortianalyzer.logs.search", {"logtype": ltype}, targets, reason)
        if ("waf" in cmd_lower or "fortiweb" in cmd_lower) and (
            "policy" in cmd_lower or "policies" in cmd_lower
        ):
            return _observe("waf.policy.list", {}, targets, reason)
        if "virtual server" in cmd_lower or "vserver" in cmd_lower:
            return _observe("waf.virtual_server.list", {}, targets, reason)
        if "server pool" in cmd_lower or "pool member" in cmd_lower:
            return _observe("waf.server_pool.list", {}, targets, reason)
        if "cert" in cmd_lower or "ssl" in cmd_lower or "expir" in cmd_lower:
            return _observe("waf.cert.list", {}, targets, reason)
        if "ip list" in cmd_lower or "blacklist" in cmd_lower or "trust list" in cmd_lower:
            return _observe("waf.ip_list.list", {}, targets, reason)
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
            ip_match = _IP_RE.search(text)
            return _observe(
                "arp.list",
                {"ip_address": ip_match.group(0)} if ip_match else {},
                targets,
                reason,
            )
        if "where" in lower or "locate" in lower or "trace" in lower:
            ip_match = _IP_RE.search(text)
            if ip_match:
                return _observe(
                    "arp.list",
                    {"ip_address": ip_match.group(0)},
                    targets,
                    reason,
                )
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
                elif rtype == "mac_entries":
                    count = item.get("mac_entries_count", len(item.get("mac_entries") or []))
                    entries = item.get("mac_entries") or []
                    if entries and isinstance(entries[0], dict):
                        sample = ", ".join(
                            f"{e.get('mac_address')} on {e.get('port') or '?'} "
                            f"(VLAN {e.get('vlan_id') or '?'})"
                            for e in entries[:3]
                        )
                        parts.append(f"{count} MAC entry/entries on {hostname} ({sample})")
                    else:
                        parts.append(f"{count} MAC entry/entries on {hostname}")
                elif rtype == "arp_entries":
                    count = item.get("arp_entries_count", len(item.get("arp_entries") or []))
                    parts.append(f"{count} ARP entry/entries on {hostname}")
                elif rtype == "neighbors":
                    count = item.get("neighbors_count", len(item.get("neighbors") or []))
                    names = [str(n) for n in (item.get("neighbor_hostnames") or [])[:4]]
                    extra = f" ({', '.join(names)})" if names else ""
                    parts.append(f"{count} neighbor(s) on {hostname}{extra}")
                elif rtype == "vlans":
                    count = item.get("vlans_count", len(item.get("vlans") or []))
                    parts.append(f"{count} VLAN(s) on {hostname}")
                elif rtype == "routes":
                    count = item.get("routes_count", len(item.get("routes") or []))
                    parts.append(f"{count} route(s) on {hostname}")
                elif rtype == "routing_neighbors":
                    count = item.get("neighbors_count", len(item.get("neighbors") or []))
                    unhealthy = item.get("unhealthy_neighbors") or []
                    if unhealthy:
                        parts.append(
                            f"{count} routing neighbor(s) on {hostname} "
                            f"({len(unhealthy)} not full/established)"
                        )
                    else:
                        parts.append(f"{count} routing neighbor(s) on {hostname}")
                elif rtype == "err_disabled":
                    count = item.get("interfaces_count", len(item.get("interfaces") or []))
                    parts.append(f"{count} err-disabled port(s) on {hostname}")
                elif rtype == "resources":
                    res = item.get("resources") or {}
                    cpu = res.get("cpu_1_min_pct") or res.get("cpu_5_sec_pct")
                    mem = res.get("memory_used_pct")
                    parts.append(
                        f"{hostname} resources: CPU {cpu if cpu is not None else '?'}%"
                        + (f", memory {mem}% used" if mem is not None else "")
                    )
                elif rtype == "logs":
                    count = item.get("logs_count", len(item.get("logs") or []))
                    parts.append(f"{count} log entry/entries on {hostname}")
                elif rtype == "vdoms":
                    vdoms = item.get("vdoms") or []
                    count = item.get("vdoms_count", len(vdoms))
                    parts.append(f"{count} VDOM(s) on {hostname}")
                elif rtype == "ha_status":
                    ha = item.get("ha_status") or {}
                    parts.append(
                        f"HA on {hostname}: mode={ha.get('mode', '?')}, "
                        f"sync={ha.get('sync_status', '?')}"
                    )
                elif rtype == "firewall_sessions":
                    count = item.get(
                        "firewall_sessions_count", len(item.get("firewall_sessions") or [])
                    )
                    parts.append(f"{count} active firewall session(s) on {hostname}")
                elif rtype == "policy_lookup":
                    lk = item.get("policy_lookup") or {}
                    if lk.get("matched"):
                        parts.append(
                            f"Policy lookup on {hostname}: matched policy {lk.get('policy_id')} "
                            f"({lk.get('action')})"
                        )
                    else:
                        parts.append(f"Policy lookup on {hostname}: implicit deny / no match")
                elif rtype == "vpn_tunnels":
                    rows = item.get("vpn_tunnels") or []
                    count = item.get("vpn_tunnels_count", len(rows))
                    down = sum(1 for r in rows if isinstance(r, dict) and r.get("status") != "up")
                    parts.append(
                        f"{count} IPsec tunnel(s) on {hostname}"
                        + (f" ({down} down)" if down else "")
                    )
                elif rtype in {
                    "vips",
                    "firewall_services",
                    "fmg_adoms",
                    "fmg_devices",
                    "fmg_packages",
                    "faz_devices",
                    "faz_logs",
                }:
                    val = item.get(rtype) or []
                    count = item.get(f"{rtype}_count", len(val))
                    parts.append(f"{count} {rtype.replace('_', ' ')} entry/entries on {hostname}")
                elif rtype == "fmg_install_preview":
                    pv = item.get("fmg_install_preview") or {}
                    dev = pv.get("device", "?")
                    st = pv.get("status", "?")
                    parts.append(f"Install preview on {hostname} for {dev} ({st})")
                elif rtype == "waf_certs":
                    certs = item.get("waf_certs") or []
                    count = item.get("waf_certs_count", len(certs))
                    exp_soon = item.get("expiring_soon_count", 0)
                    expired = item.get("expired_count", 0)
                    parts.append(
                        f"{count} SSL certificate(s) on {hostname} "
                        f"({expired} expired, {exp_soon} expiring soon)"
                    )
                elif rtype == "waf_server_pools":
                    pools = item.get("waf_server_pools") or []
                    count = item.get("waf_server_pools_count", len(pools))
                    unhealthy = item.get("unhealthy_pools_count", 0)
                    parts.append(
                        f"{count} WAF server pool(s) on {hostname}"
                        + (f" ({unhealthy} degraded)" if unhealthy else "")
                    )
                elif rtype in {
                    "waf_virtual_servers",
                    "waf_policies",
                    "waf_attack_logs",
                    "waf_traffic_logs",
                    "waf_ip_lists",
                }:
                    val = item.get(rtype) or []
                    count = item.get(f"{rtype}_count", len(val))
                    parts.append(f"{count} {rtype.replace('_', ' ')} entry/entries on {hostname}")
                elif rtype == "error":
                    parts.append(f"{hostname}: {item.get('message', 'failed')}")
        followup_rounds = results_summary.get("followup_rounds") or []
        for fr in followup_rounds:
            f_devices = fr.get("devices") or []
            if f_devices:
                sub = await self.summarize(question, {"devices": f_devices})
                if sub and sub != "The task completed with no results.":
                    parts.append(f"Follow-up round {fr.get('round', '?')}: {sub.rstrip('.')}")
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
