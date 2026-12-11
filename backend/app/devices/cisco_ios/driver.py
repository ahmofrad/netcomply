"""Cisco IOS / IOS-XE driver over SSH via Scrapli (DEVICE_DRIVERS.md §6).

Milestone 1 implements facts + connectivity; interface capabilities land in
Milestone 2 with TextFSM parsing (DEVICE_DRIVERS.md §9).
"""

from __future__ import annotations

import re
from typing import Any

from ntc_templates.parse import parse_output

# Scrapli's IOS-XE core driver covers classic IOS CLI semantics as well;
# there is no separate AsyncIOSDriver in scrapli.core.
from scrapli.driver.core import AsyncIOSXEDriver

from app.core.config import get_settings
from app.core.errors import (
    AuthenticationFailedError,
    CommandTimeoutError,
    DeviceUnreachableError,
    ErrorCode,
    NetcomplyError,
    ParsingFailedError,
)
from app.devices.base.driver import ConnectionTarget
from app.devices.base.models import DeviceFacts, HostKeyInfo

_UPTIME_RE = re.compile(r"uptime is (.+)$", re.IGNORECASE)

# scrapli's default failed_when_contains misses several SPAN rejections (e.g.
# "%Secure port can not be dst span port"). These substrings never appear in
# the generated monitor-session commands themselves, so echo false-positives
# are impossible.
_SPAN_REJECT_PATTERNS = [
    "can not",
    "cannot",
    "% Invalid",
    "% Ambiguous",
    "% Incomplete",
    "% Error",
]


def _parse_uptime_seconds(text: str) -> int | None:
    """Parse 'X weeks, Y days, H hours, M minutes' into seconds."""
    units = {
        "week": 604800,
        "day": 86400,
        "hour": 3600,
        "minute": 60,
    }
    total = 0
    found = False
    for amount, unit in re.findall(r"(\d+)\s+(week|day|hour|minute)s?", text, re.IGNORECASE):
        total += int(amount) * units[unit.lower()]
        found = True
    return total if found else None


class CiscoIOSDriver:
    platform = "iosxe"

    SUPPORTED = {
        "device.get_facts",
        "device.get_config",
        "device.get_users",
        "config.backup",
        "config.diff",
        "interface.list",
        "interface.get",
        "interface.errors",
        "interface.err_disabled",
        "interface.get_power",
        "cli.show",
        "cli.diagnostic",
        "interface.summary",
        "system.get_clock",
        "interface.shutdown",
        "interface.no_shutdown",
        "interface.set_description",
        "neighbor.list",
        "vlan.list",
        "mac.list",
        "arp.list",
        "spanningtree.list",
        "system.get_resources",
        "system.get_environment",
        "system.get_logs",
        "system.get_inventory",
        "stack.list",
        "routing.get_routes",
        "routing.get_neighbors",
        "dhcp.get_bindings",
        "redundancy.list",
        "ntp.get",
        "dns.get",
        "syslog.get_servers",
        "snmp.get_community",
        "port_security.list",
        "qos.list",
        "ntp.set_servers",
        "dns.set_servers",
        "syslog.set_servers",
        "snmp.set_community",
        "interface.errdisable_recovery",
        "port_security.set_max",
        "security.get_aaa",
        "span.list",
        "dot1x.list",
        "interface.get_transceiver",
        "port_security.set",
        "interface.set_speed_duplex",
        "interface.clear_counters",
        "span.add",
        "span.remove",
        "vtp.get",
        "etherchannel.list",
        "interface.set_voice_vlan",
        "interface.set_mode",
        "spanningtree.portfast",
        "storm_control.set",
        "banner.set",
        "acl.list",
        "vrf.list",
        "license.get",
        "interface.set_trunk_vlans",
        "cdp.set",
        "lldp.set",
    }

    def __init__(self) -> None:
        self._conn: Any = None

    def supported_capabilities(self) -> set[str]:
        return set(self.SUPPORTED)

    async def open(self, target: ConnectionTarget, secret: Any) -> None:
        settings = get_settings()
        driver_cls = AsyncIOSXEDriver  # covers both ios and iosxe targets
        kwargs: dict[str, Any] = {
            "host": target.host,
            "port": target.port,
            "auth_username": secret.username,
            "auth_password": secret.password,
            # Host key verification is enforced at the application layer
            # (HostKeyPolicy) with persisted fingerprints.
            "auth_strict_key": False,
            "ssh_config_file": True,
            "timeout_socket": settings.ssh_connect_timeout_seconds,
            "timeout_transport": settings.ssh_command_timeout_seconds,
            "transport": "asyncssh",
        }
        if secret.enable_secret:
            kwargs["auth_secondary"] = secret.enable_secret
        conn = driver_cls(**kwargs)
        try:
            await conn.open()
        except Exception as exc:  # scrapli raises broad types; normalize here
            msg = str(exc).lower()
            if "authentication" in msg or "auth" in msg and "failed" in msg:
                raise AuthenticationFailedError(
                    "Authentication failed for the selected device.",
                    details={"device_id": target.device_id},
                ) from exc
            if "timed out" in msg or "timeout" in msg:
                raise CommandTimeoutError(
                    "Connection to the device timed out.",
                    details={"device_id": target.device_id},
                ) from exc
            raise DeviceUnreachableError(
                "The device is unreachable.",
                details={"device_id": target.device_id},
            ) from exc
        await self._ensure_privilege(conn, secret)
        self._conn = conn

    @staticmethod
    async def _ensure_privilege(conn: Any, secret: Any) -> None:
        """Intentional privilege handling (DEVICE_DRIVERS.md §16).

        Escalate only when the session is at user-exec level ('>' prompt).
        Accounts landing at '#'-level need no enable step — and forcing
        acquire_priv there breaks the channel (verified against lab IOS-XE).
        """
        prompt = await conn.channel.get_prompt()
        if prompt.rstrip().endswith("#"):
            return
        if not secret.enable_secret:
            return  # reads may still work at user exec; writes will fail visibly
        try:
            await conn.acquire_priv("privilege_exec")
        except Exception as exc:
            raise AuthenticationFailedError(
                "Privilege escalation failed; check the credential profile's enable secret.",
            ) from exc

    async def close(self) -> None:
        # close() must be safe on a connection that never opened; scrapli's
        # on_close hook otherwise raises ScrapliConnectionNotOpened and masks
        # the original connection error (DEVICE_DRIVERS.md §16).
        if self._conn is not None:
            try:
                await self._conn.close()
            except Exception:  # noqa: BLE001, S110  # nosec B110
                pass
            finally:
                self._conn = None

    async def get_host_key(self) -> HostKeyInfo | None:
        # scrapli's asyncssh transport exposes the SSHClientConnection at
        # .session; asyncssh hands us the server host key from there.
        transport = getattr(self._conn, "transport", None)
        session = getattr(transport, "session", None) if transport is not None else None
        if session is None:
            return None
        key = session.get_server_host_key()
        if key is None:
            return None
        return HostKeyInfo(
            key_type=key.get_algorithm(),
            fingerprint=key.get_fingerprint(hash_name="sha256"),
        )

    async def get_facts(self) -> DeviceFacts:
        assert self._conn is not None
        response = await self._conn.send_command("show version")
        if response.failed:
            raise ParsingFailedError("Failed to read device facts (show version rejected).")
        return self._parse_show_version(response.result)

    async def list_interfaces(self, filters: dict[str, Any] | None = None):
        from app.devices.cisco_ios.interfaces import apply_filters, parse_interfaces

        assert self._conn is not None
        status = await self._conn.send_command("show interfaces status")
        switchport = await self._conn.send_command("show interfaces switchport")
        etherchannel = await self._conn.send_command("show etherchannel summary")
        descriptions = await self._conn.send_command("show interfaces description")
        for resp in (status, switchport, etherchannel):
            if resp.failed:
                raise ParsingFailedError(
                    f"Command failed during interface collection: {resp.channel_input}"
                )
        interfaces = parse_interfaces(
            status.result,
            switchport.result,
            etherchannel.result,
            descriptions.result if not descriptions.failed else None,
        )
        return apply_filters(interfaces, filters or {})

    async def get_interface(self, name: str):
        from app.devices.base.names import interfaces_equal

        for iface in await self.list_interfaces():
            if interfaces_equal(iface.name, name):
                return iface
        return None

    async def get_interface_errors(self) -> list:
        """Per-interface error counters from 'show interfaces' (TextFSM)."""
        from app.devices.base.models import InterfaceErrors
        from app.devices.base.names import expand_interface_name, shorten_interface_name

        assert self._conn is not None
        response = await self._conn.send_command("show interfaces")
        if response.failed:
            raise ParsingFailedError("Command failed: show interfaces")
        rows = parse_output(platform="cisco_ios", command="show interfaces", data=response.result)
        out: list[InterfaceErrors] = []
        for row in rows:
            name = expand_interface_name(row["interface"])
            out.append(
                InterfaceErrors(
                    name=name,
                    short_name=shorten_interface_name(name),
                    description=row.get("description") or None,
                    admin_status="up" if row.get("link_status") == "up" else "down",
                    oper_status="up" if "up" in (row.get("protocol_status") or "") else "down",
                    input_errors=int(row.get("input_errors") or 0),
                    output_errors=int(row.get("output_errors") or 0),
                    crc_errors=int(row.get("crc") or 0),
                )
            )
        return out

    async def run_show(self, command: str) -> str:
        assert self._conn is not None
        response = await self._conn.send_command(command)
        if response.failed:
            from app.core.errors import ErrorCode, NetcomplyError

            raise NetcomplyError(
                "The device rejected the command.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )
        return response.result

    async def shutdown_interface(self, name: str) -> None:
        await self._configure_interface(name, "shutdown")

    async def no_shutdown_interface(self, name: str) -> None:
        await self._configure_interface(name, "no shutdown")

    async def set_interface_description(self, name: str, description: str) -> None:
        await self._configure_interface(name, f"description {description}")

    async def set_interface_vlan(self, name: str, vlan_id: int) -> None:
        await self._configure_interface(name, f"switchport access vlan {vlan_id}")

    async def create_vlan(self, vlan_id: int, name: str) -> None:
        await self._configure_global([f"vlan {vlan_id}", f"name {name}"])

    async def delete_vlan(self, vlan_id: int) -> None:
        await self._configure_global([f"no vlan {vlan_id}"])

    async def save_config(self) -> None:
        """Persist running to startup (write memory)."""
        assert self._conn is not None
        response = await self._conn.send_command("write memory")
        if response.failed:
            raise NetcomplyError(
                "The device rejected 'write memory'.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )

    async def reload_device(self, in_minutes: int) -> None:
        """Schedule a reload in N minutes (cancellable via 'reload cancel').
        Immediate reload is intentionally unsupported — the scheduled form is
        the only safe shape (CAPABILITIES.md §7)."""
        assert self._conn is not None
        response = await self._conn.send_command(f"reload in {in_minutes}")
        if response.failed:
            raise NetcomplyError(
                "The device rejected the scheduled reload.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )

    # Wave 1 read methods — implementations live in reads.py (DEVICE_DRIVERS.md §22).
    async def get_neighbors(self):
        from app.devices.cisco_ios import reads

        return await reads.get_neighbors(self._conn)

    async def list_vlans(self):
        from app.devices.cisco_ios import reads

        return await reads.list_vlans(self._conn)

    async def list_mac_table(self, mac_address=None, vlan=None, interface=None):
        from app.devices.cisco_ios import reads

        return await reads.list_mac_table(self._conn, mac_address, vlan, interface)

    async def list_arp(self, ip_address=None):
        from app.devices.cisco_ios import reads

        return await reads.list_arp(self._conn, ip_address)

    async def list_spanning_tree(self):
        from app.devices.cisco_ios import reads

        return await reads.list_spanning_tree(self._conn)

    async def get_resources(self):
        from app.devices.cisco_ios import reads

        return await reads.get_resources(self._conn)

    async def get_environment(self):
        from app.devices.cisco_ios import reads

        return await reads.get_environment(self._conn)

    async def get_logs(self, count=50, severity=None):
        from app.devices.cisco_ios import reads

        return await reads.get_logs(self._conn, count, severity)

    async def get_inventory(self):
        from app.devices.cisco_ios import reads

        return await reads.get_inventory(self._conn)

    async def list_stack(self):
        from app.devices.cisco_ios import reads

        return await reads.list_stack(self._conn)

    async def get_err_disabled(self):
        from app.devices.cisco_ios import reads

        return await reads.get_err_disabled(self._conn)

    async def get_power_inline(self):
        from app.devices.cisco_ios import reads

        return await reads.get_power_inline(self._conn)

    async def get_interface_health(self):
        from app.devices.cisco_ios import reads

        return await reads.get_interface_health(self._conn)

    async def get_clock_status(self):
        from app.devices.cisco_ios import reads

        return await reads.get_clock_status(self._conn)

    async def get_routes(self):
        from app.devices.cisco_ios import reads

        return await reads.get_routes(self._conn)

    async def get_routing_neighbors(self, protocol="ospf"):
        from app.devices.cisco_ios import reads

        return await reads.get_routing_neighbors(self._conn, protocol)

    async def get_dhcp_bindings(self):
        from app.devices.cisco_ios import reads

        return await reads.get_dhcp_bindings(self._conn)

    async def get_redundancy(self):
        from app.devices.cisco_ios import reads

        return await reads.get_redundancy(self._conn)

    async def get_config_diff(self):
        from app.devices.cisco_ios import reads

        return await reads.get_config_diff(self._conn)

    # Wave 3: network services and port security (services.py).
    async def get_network_services(self):
        from app.devices.cisco_ios.services import get_network_services

        return await get_network_services(self._conn)

    async def get_port_security(self):
        from app.devices.cisco_ios.services import get_port_security

        return await get_port_security(self._conn)

    async def get_port_security_interface(self, name: str):
        from app.devices.cisco_ios.services import get_port_security_interface

        return await get_port_security_interface(self._conn, name)

    async def get_qos_policies(self):
        from app.devices.cisco_ios.services import get_qos_policies

        return await get_qos_policies(self._conn)

    async def set_ntp_servers(self, servers: list[str]) -> None:
        await self._configure_global([f"ntp server {s}" for s in servers])

    async def set_dns_servers(self, servers: list[str]) -> None:
        await self._configure_global([f"ip name-server {s}" for s in servers])

    async def set_syslog_servers(self, servers: list[str]) -> None:
        await self._configure_global([f"logging host {s}" for s in servers])

    async def set_snmp_community(self, community: str, access: str) -> None:
        await self._configure_global([f"snmp-server community {community} {access}"])

    async def errdisable_recovery(self, name: str) -> None:
        """Standard err-disable recovery: shut then no shut."""
        await self._configure_interface(name, "shutdown")
        await self._configure_interface(name, "no shutdown")

    async def set_port_security_max(self, name: str, maximum: int) -> None:
        await self._configure_interface(name, f"switchport port-security maximum {maximum}")

    # Wave 4: AAA/SPAN/dot1x/transceiver reads and port-security/speed writes.
    async def get_aaa_config(self):
        from app.devices.cisco_ios.services import get_aaa_config

        return await get_aaa_config(self._conn)

    async def get_span_sessions(self):
        from app.devices.cisco_ios.services import get_span_sessions

        return await get_span_sessions(self._conn)

    async def get_dot1x_sessions(self):
        from app.devices.cisco_ios.services import get_dot1x_sessions

        return await get_dot1x_sessions(self._conn)

    async def get_transceivers(self):
        from app.devices.cisco_ios.services import get_transceivers

        return await get_transceivers(self._conn)

    async def set_port_security(
        self,
        name: str,
        enabled: bool,
        maximum: int | None = None,
        violation: str | None = None,
    ) -> None:
        if enabled:
            commands = ["switchport port-security"]
            if maximum is not None:
                commands.append(f"switchport port-security maximum {maximum}")
            if violation is not None:
                commands.append(f"switchport port-security violation {violation}")
        else:
            commands = ["no switchport port-security"]
        await self._configure_interface_many(name, commands)

    async def set_speed_duplex(
        self, name: str, speed: str | None = None, duplex: str | None = None
    ) -> None:
        commands = []
        if speed:
            commands.append(f"speed {speed}")
        if duplex:
            commands.append(f"duplex {duplex}")
        if not commands:
            return
        await self._configure_interface_many(name, commands)

    async def clear_interface_counters(self, name: str) -> None:
        """Exec-level counter clear. IOS prompts '[confirm]' for this command,
        so an interactive exchange answers the confirmation deterministically."""
        from app.devices.base.names import expand_interface_name

        assert self._conn is not None
        full_name = expand_interface_name(name)
        # scrapli escapes expected patterns unless anchored (^...$) — plain
        # literals are matched verbatim, which is what we want here.
        response = await self._conn.send_interactive(
            [
                (f"clear counters {full_name}", "[confirm]"),
                ("", "#"),
            ]
        )
        if response.failed:
            raise NetcomplyError(
                f"The device rejected 'clear counters {full_name}'.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )

    async def add_span_session(
        self, session: int, source_interfaces: list[str], destination_interface: str
    ) -> None:
        from app.devices.base.names import expand_interface_name

        commands = [
            f"monitor session {session} source interface {expand_interface_name(src)}"
            for src in source_interfaces
        ]
        commands.append(
            f"monitor session {session} destination interface "
            f"{expand_interface_name(destination_interface)}"
        )
        await self._configure_global(commands, failed_when_contains=_SPAN_REJECT_PATTERNS)

    async def remove_span_session(self, session: int) -> None:
        await self._configure_global(
            [f"no monitor session {session}"], failed_when_contains=_SPAN_REJECT_PATTERNS
        )

    # Wave 5: VTP/EtherChannel reads and interface hardening writes.
    async def get_vtp_status(self):
        from app.devices.cisco_ios.services import get_vtp_status

        return await get_vtp_status(self._conn)

    async def list_etherchannels(self):
        from app.devices.cisco_ios.services import list_etherchannels

        return await list_etherchannels(self._conn)

    async def get_interface_config(self, name: str) -> list[str]:
        """Config lines under one interface stanza (trimmed). Used to verify
        voice-vlan / portfast / storm-control state that the normalized
        interface model does not carry."""
        from app.devices.base.names import expand_interface_name

        output = await self.run_show(f"show running-config interface {expand_interface_name(name)}")
        lines: list[str] = []
        in_stanza = False
        for line in output.splitlines():
            if line.startswith("interface "):
                in_stanza = True
                continue
            if in_stanza and (line.startswith("!") or line.strip() == "end"):
                break
            if in_stanza and line.startswith(" "):
                lines.append(line.strip())
        return lines

    async def set_voice_vlan(self, name: str, vlan_id: int | None) -> None:
        command = (
            f"switchport voice vlan {vlan_id}"
            if vlan_id is not None
            else "no switchport voice vlan"
        )
        await self._configure_interface(name, command)

    async def set_interface_mode(self, name: str, mode: str) -> None:
        await self._configure_interface(name, f"switchport mode {mode}")

    async def set_portfast(self, name: str, enabled: bool) -> None:
        await self._configure_interface(
            name, "spanning-tree portfast" if enabled else "no spanning-tree portfast"
        )

    async def set_storm_control(self, name: str, broadcast: str | None) -> None:
        command = (
            f"storm-control broadcast level {broadcast}"
            if broadcast is not None
            # IOS-XE rejects bare 'no storm-control broadcast' as incomplete.
            else "no storm-control broadcast level"
        )
        await self._configure_interface(name, command)

    async def set_banner_motd(self, text: str) -> None:
        """MOTD banner via interactive exchange — banner entry leaves the
        normal config prompt until the delimiter closes, so send_configs
        would time out waiting for it."""
        assert self._conn is not None
        response = await self._conn.send_interactive(
            [
                ("banner motd #", "End with the character"),
                (f"{text}\n#", "(config)#"),
            ],
            privilege_level="configuration",
        )
        if response.failed:
            raise NetcomplyError(
                "The device rejected the banner configuration.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )

    async def get_banner_motd(self) -> str | None:
        """Banner text from running-config (stored with ^C delimiters)."""
        config = await self.get_config("running")
        match = re.search(r"banner motd \^C\n?(.*?)\^C", config, re.DOTALL)
        if not match:
            return None
        return match.group(1).strip("\n")

    # Wave 6: compliance reads and trunk/CDP/LLDP writes.
    async def get_acls(self, name: str | None = None):
        from app.devices.cisco_ios.compliance import get_acls

        return await get_acls(self._conn, name)

    async def list_vrfs(self):
        from app.devices.cisco_ios.compliance import list_vrfs

        return await list_vrfs(self._conn)

    async def get_license_status(self):
        from app.devices.cisco_ios.compliance import get_license_status

        return await get_license_status(self._conn)

    async def get_trunk_allowed_vlans(self, name: str) -> set[int] | None:
        """Expanded allowed-VLAN set for a trunk, or None when the port has no
        explicit allowed list (device default: all VLANs)."""
        from app.devices.cisco_ios.compliance import expand_vlan_spec

        for line in await self.get_interface_config(name):
            if line.startswith("switchport trunk allowed vlan"):
                spec = line.removeprefix("switchport trunk allowed vlan").strip()
                if spec == "all":
                    return set(range(1, 4095))
                if spec == "none":
                    return set()
                return expand_vlan_spec(spec)
        return None

    async def set_trunk_allowed_vlans(self, name: str, vlans: list[int]) -> None:
        spec = ",".join(str(v) for v in sorted(set(vlans)))
        await self._configure_interface(name, f"switchport trunk allowed vlan {spec}")

    async def set_cdp(self, name: str, enabled: bool) -> None:
        await self._configure_interface(name, "cdp enable" if enabled else "no cdp enable")

    async def set_lldp(self, name: str, enabled: bool) -> None:
        commands = (
            ["lldp transmit", "lldp receive"]
            if enabled
            else ["no lldp transmit", "no lldp receive"]
        )
        await self._configure_interface_many(name, commands)

    async def get_users(self):
        """Normalized local user accounts (never credential material)."""
        from app.devices.cisco_ios.users import parse_local_users

        config = await self.get_config("running")
        return parse_local_users(config)

    async def get_config(self, config_type: str = "running") -> str:
        assert self._conn is not None
        if config_type != "running":
            from app.core.errors import ErrorCode, NetcomplyError

            raise NetcomplyError(
                "Only running-config is supported in v0.1.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=422,
            )
        response = await self._conn.send_command("show running-config")
        if response.failed:
            from app.core.errors import ErrorCode, NetcomplyError

            raise NetcomplyError(
                "The device rejected show running-config.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )
        return response.result

    async def _configure_interface(self, name: str, command: str) -> None:
        """Deterministic config-mode lifecycle (DEVICE_DRIVERS.md §16).

        The exact command sequence lives here — never in an AI prompt.
        """
        from app.devices.base.names import expand_interface_name

        assert self._conn is not None
        full_name = expand_interface_name(name)
        # scrapli: send_config takes one string; send_configs takes a list and
        # returns a MultiResponse (iterable, with an aggregate .failed flag).
        response = await self._conn.send_configs([f"interface {full_name}", command])
        if response.failed:
            from app.core.errors import ErrorCode, NetcomplyError

            raise NetcomplyError(
                f"The device rejected the configuration command for {full_name}.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )

    async def _configure_global(
        self, commands: list[str], failed_when_contains: list[str] | None = None
    ) -> None:
        """Global config-mode sequence (vlan config, etc.)."""
        assert self._conn is not None
        kwargs: dict[str, Any] = {}
        if failed_when_contains:
            kwargs["failed_when_contains"] = failed_when_contains
        response = await self._conn.send_configs(commands, **kwargs)
        if response.failed:
            raise NetcomplyError(
                "The device rejected the configuration commands.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )

    async def _configure_interface_many(self, name: str, commands: list[str]) -> None:
        """Multiple config commands under one interface context."""
        from app.devices.base.names import expand_interface_name

        assert self._conn is not None
        full_name = expand_interface_name(name)
        response = await self._conn.send_configs([f"interface {full_name}", *commands])
        if response.failed:
            raise NetcomplyError(
                f"The device rejected the configuration commands for {full_name}.",
                code=ErrorCode.COMMAND_REJECTED,
                http_status=502,
            )

    @staticmethod
    def _parse_show_version(text: str) -> DeviceFacts:
        hostname = ""
        model = None
        serial = None
        version = None
        uptime_seconds: int | None = None
        for line in text.splitlines():
            m = _UPTIME_RE.search(line)
            if m:
                hostname = line.split(" uptime is ")[0].strip()
                uptime_seconds = _parse_uptime_seconds(m.group(1))
            if "Model Number" in line or "Model number" in line:
                model = line.split(":")[-1].strip()
            if "System Serial Number" in line or "System serial number" in line:
                serial = line.split(":")[-1].strip()
            if version is None and "Cisco IOS" in line and "Version" in line:
                vm = re.search(r"Version\s+([^,\s]+)", line)
                if vm:
                    version = vm.group(1)
        if not hostname:
            raise ParsingFailedError("Could not parse hostname from show version output.")
        return DeviceFacts(
            hostname=hostname,
            vendor="cisco",
            platform="iosxe",
            model=model,
            serial_number=serial,
            os_version=version,
            uptime_seconds=uptime_seconds,
        )


# Registration happens in app.devices.__init__ so importing a driver module
# never has import-time side effects beyond its own definition.
