"""Cisco Secure Firewall Threat Defense (FTD) SSH driver over CLISH / Scrapli.

FTD appliances expose SSH (port 22) directly on their management interface,
landing in the FTD CLISH (`> `) prompt while policy/interface configuration is
managed centrally by FMC over HTTPS. This driver handles direct SSH health
checks, TOFU host key pinning, facts, read-only interface queries, and `cli.show`.
"""

from __future__ import annotations

import re
from typing import Any

from app.core.errors import ErrorCode, NetcomplyError
from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import DeviceFacts, HostKeyInfo, InterfaceState
from app.devices.base.ssh import (
    build_scrapli_kwargs,
    close_scrapli_conn,
    get_scrapli_host_key,
    open_scrapli_conn,
    send_command,
)


def _match_field(text: str, pattern: str) -> str | None:
    match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
    if not match:
        return None
    for group in match.groups():
        if group and group.strip():
            return group.strip()
    return None


class FtdSshDriver:
    """Direct SSH (port 22) read-only CLISH driver for Cisco FTD firewalls."""

    platform = "ftd"

    SUPPORTED = {
        "device.get_facts",
        "interface.list",
        "interface.get",
        "cli.show",
        "cli.diagnostic",
    }

    def __init__(self, conn: Any | None = None) -> None:
        self._conn = conn
        self._target: ConnectionTarget | None = None

    def supported_capabilities(self) -> set[str]:
        return set(self.SUPPORTED)

    async def open(self, target: ConnectionTarget, secret: Any) -> None:
        self._target = target
        if self._conn is not None:
            return
        from scrapli.driver import AsyncNetworkDriver
        from scrapli.driver.network.base_driver import PrivilegeLevel

        privs = {
            "exec": PrivilegeLevel(
                pattern=r"^[\w.\-@/:]+>\s*$",
                name="exec",
                previous_priv="",
                deescalate="",
                escalate="",
                escalate_auth=False,
                escalate_prompt="",
            ),
            "privilege_exec": PrivilegeLevel(
                pattern=r"^[\w.\-@/:]+#\s*$",
                name="privilege_exec",
                previous_priv="exec",
                deescalate="exit",
                escalate="system support diagnostic-cli",
                escalate_auth=False,
                escalate_prompt="",
            ),
        }
        kwargs = build_scrapli_kwargs(target, secret, privilege_levels=privs)
        kwargs.update(
            {
                "default_desired_privilege_level": "exec",
                "failed_when_contains": [
                    "ERROR:",
                    "Syntax error:",
                    "Unknown command",
                    "Invalid command",
                ],
            }
        )
        conn = AsyncNetworkDriver(**kwargs)
        self._conn = await open_scrapli_conn(conn, target, secret)

    async def close(self) -> None:
        await close_scrapli_conn(self._conn)
        self._conn = None

    async def get_host_key(self) -> HostKeyInfo | None:
        return get_scrapli_host_key(self._conn)

    async def get_facts(self) -> DeviceFacts:
        assert self._target is not None
        out = await send_command(self._conn, "show version")
        model = _match_field(
            out,
            r"^\s*Model\s*:\s*(.+)$|^\s*Hardware\s*:\s*([^,\n]+)",
        )
        if not model:
            for line in out.splitlines():
                if "Cisco" in line and ("Threat Defense" in line or "Firepower" in line):
                    model = line.strip()
                    break
        version = _match_field(
            out,
            r"(?:Threat Defense|Firepower Threat Defense|Software Version|Version)"
            r"\s*(?:for[^\n]*?)?(?:Version|:)\s*([0-9][^\s,\n]+)",
        )
        serial = _match_field(out, r"Serial Number\s*:\s*([A-Za-z0-9-]+)")
        hostname = _match_field(out, r"^Host\s*:\s*([^\s\n]+)") or self._target.hostname
        return DeviceFacts(
            hostname=hostname,
            vendor="cisco",
            platform="ftd",
            model=model,
            serial_number=serial,
            os_version=version,
        )

    async def list_interfaces(self, filters: dict[str, Any] | None = None) -> list[InterfaceState]:
        try:
            out = await send_command(self._conn, "show interface ip brief")
        except NetcomplyError:
            out = await send_command(self._conn, "show network")
        interfaces: list[InterfaceState] = []
        for line in out.splitlines():
            parts = line.split()
            if len(parts) < 6 or parts[0].lower() in {"interface", "management"}:
                continue
            name = parts[0]
            status_raw = parts[-2].lower() if len(parts) >= 2 else "unknown"
            protocol_raw = parts[-1].lower()
            admin = "down" if "down" in status_raw or "administratively" in line.lower() else "up"
            oper = (
                "up"
                if protocol_raw == "up"
                else ("down" if protocol_raw == "down" else "unknown")
            )
            interfaces.append(
                InterfaceState(
                    name=name,
                    short_name=name,
                    admin_status=admin,
                    oper_status=oper,
                    mode="routed",
                    is_uplink="management" in name.lower(),
                )
            )
        f = filters or {}
        if f.get("admin_status"):
            interfaces = [i for i in interfaces if i.admin_status == f["admin_status"]]
        if f.get("oper_status"):
            interfaces = [i for i in interfaces if i.oper_status == f["oper_status"]]
        if f.get("name_pattern"):
            pat = str(f["name_pattern"]).lower()
            interfaces = [i for i in interfaces if pat in i.name.lower()]
        return interfaces

    async def get_interface(self, name: str) -> InterfaceState | None:
        wanted = name.strip().casefold()
        for iface in await self.list_interfaces():
            if iface.name.casefold() == wanted:
                return iface
        return None

    async def run_show(self, command: str) -> str:
        cmd = command.strip()
        if not cmd.lower().startswith(("show ", "ping ", "traceroute ")):
            raise NetcomplyError(
                "Only read-only commands (show, ping, traceroute) are allowed.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=400,
            )
        return await send_command(self._conn, cmd)

    async def run_diagnostic(self, commands: list[str]) -> list[dict[str, str]]:
        results: list[dict[str, str]] = []
        for command in commands:
            results.append({"command": command, "output": await self.run_show(command)})
        return results
