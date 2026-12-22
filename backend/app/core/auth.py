"""Authentication and authorization core (SECURITY.md §5-§6).

Local users in v0.1 behind an abstraction-compatible seam: passwords are
Argon2id-hashed; API auth is Bearer JWT; permissions are checked server-side
per endpoint and per capability. The frontend is never authoritative.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHash, VerificationError, VerifyMismatchError
from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ErrorCode, NetcomplyError
from app.database.session import get_db
from app.models.rbac import Permission, Role, User

_hasher = PasswordHasher()

# Canonical permission set (SECURITY.md §6). Capability permissions mirror
# the capability registry; cli.show is deliberately excluded from viewer and
# operator defaults.
ALL_PERMISSIONS = [
    "device.read",
    "device.create",
    "device.update",
    "device.disable",
    "device.delete",
    "device.test",
    "credential.read",
    "credential.create",
    "task.create",
    "task.read",
    "task.approve",
    "mcp.use",
    "mcp.read",
    "mcp.manage",
    "mcp.invoke",
    "audit.read",
    "user.manage",
    "capability.manage",
    "device.get_facts",
    "device.get_config",
    "device.get_users",
    "config.backup",
    "interface.list",
    "interface.get",
    "interface.unused_ports",
    "interface.errors",
    "cli.show",
    "cli.diagnostic",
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
    "interface.err_disabled",
    "interface.get_power",
    "interface.summary",
    "system.get_clock",
    "routing.get_routes",
    "routing.get_neighbors",
    "dhcp.get_bindings",
    "redundancy.list",
    "config.diff",
    "config.drift",
    "ip.address.list",
    "firewall.filter.list",
    "firewall.nat.list",
    "bridge.host.list",
    "system.get_services",
    "interface.shutdown",
    "interface.no_shutdown",
    "interface.set_description",
    "vlan.create",
    "vlan.delete",
    "config.save",
    "device.reload",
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
    "address.create",
    "address.delete",
    "address_group.create",
    "address_group.delete",
    "firewall.policy.list",
    "firewall.policy.lookup",
    "firewall.policy.create",
    "firewall.policy.delete",
    "firewall.policy.set_status",
    "firewall.session.list",
    "firewall.vip.list",
    "firewall.service.list",
    "vdom.list",
    "ha.status",
    "vpn.ipsec.list",
    "fortimanager.adom.list",
    "fortimanager.device.list",
    "fortimanager.package.list",
    "fortimanager.install.preview",
    "fortianalyzer.device.list",
    "fortianalyzer.logs.search",
    "fmc.device.list",
    "system.get_health",
    "server.power_on",
    "server.power_off",
    "storage.get_health",
    "storage.list_pools",
    "storage.list_volumes",
    "storage.list_disks",
    "camera.get_health",
    "camera.list_streams",
    "camera.list_storage",
    "camera.get_checks",
    "camera.get_recording",
    "camera.list_channels",
    "waf.virtual_server.list",
    "waf.server_pool.list",
    "waf.policy.list",
    "waf.cert.list",
    "waf.logs.attack",
    "waf.logs.traffic",
    "waf.ip_list.list",
    "waf.server_pool.set_member_status",
    "waf.ip_list.add",
    "waf.ip_list.remove",
    "waf.policy.set_status",
    "runbook.manage",
    "policy.read",
    "policy.manage",
    "knowledge.read",
    "knowledge.manage",
]

ROLE_PERMISSIONS: dict[str, list[str]] = {
    "viewer": [
        "device.read",
        "task.read",
        "audit.read",
        "policy.read",
        "knowledge.read",
        "mcp.use",
        "mcp.read",
        "storage.get_health",
        "storage.list_pools",
        "storage.list_volumes",
        "storage.list_disks",
        "camera.get_health",
        "camera.list_streams",
        "camera.list_storage",
        "camera.get_checks",
    "camera.get_recording",
    "camera.list_channels",
        "camera.get_recording",
        "camera.list_channels",
    ],
    "operator": [
        "device.read",
        "task.read",
        "audit.read",
        "task.create",
        "device.get_facts",
        "device.get_users",
        "interface.list",
        "interface.get",
        "interface.unused_ports",
        "interface.errors",
        "device.test",
        "policy.read",
        "knowledge.read",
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
        "interface.err_disabled",
        "interface.get_power",
        "interface.summary",
        "system.get_clock",
        "routing.get_routes",
        "routing.get_neighbors",
        "dhcp.get_bindings",
        "redundancy.list",
        "config.diff",
        "config.drift",
        "ip.address.list",
        "firewall.filter.list",
        "firewall.nat.list",
        "bridge.host.list",
        "system.get_services",
        "ntp.get",
        "dns.get",
        "syslog.get_servers",
        "snmp.get_community",
        "port_security.list",
        "qos.list",
        "security.get_aaa",
        "span.list",
        "dot1x.list",
        "interface.get_transceiver",
        "vtp.get",
        "etherchannel.list",
        "acl.list",
        "vrf.list",
        "license.get",
        "firewall.policy.list",
        "firewall.policy.lookup",
        "firewall.session.list",
        "firewall.vip.list",
        "firewall.service.list",
        "vdom.list",
        "ha.status",
        "vpn.ipsec.list",
        "fortimanager.adom.list",
        "fortimanager.device.list",
        "fortimanager.package.list",
        "fortimanager.install.preview",
        "fortianalyzer.device.list",
        "fortianalyzer.logs.search",
        "waf.virtual_server.list",
        "waf.server_pool.list",
        "waf.policy.list",
        "waf.cert.list",
        "waf.logs.attack",
        "waf.logs.traffic",
        "waf.ip_list.list",
        "system.get_health",
        "storage.get_health",
        "storage.list_pools",
        "storage.list_volumes",
        "storage.list_disks",
        "camera.get_health",
        "camera.list_streams",
        "camera.list_storage",
        "camera.get_checks",
    "camera.get_recording",
    "camera.list_channels",
        "camera.get_recording",
        "camera.list_channels",
    ],
    "engineer": [
        "device.read",
        "task.read",
        "audit.read",
        "task.create",
        "device.test",
        "device.get_facts",
        "device.get_config",
        "device.get_users",
        "config.backup",
        "interface.list",
        "interface.get",
        "interface.unused_ports",
        "interface.errors",
        "cli.show",
        "cli.diagnostic",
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
        "interface.err_disabled",
        "interface.get_power",
        "interface.summary",
        "system.get_clock",
        "routing.get_routes",
        "routing.get_neighbors",
        "dhcp.get_bindings",
        "redundancy.list",
        "config.diff",
        "config.drift",
        "ip.address.list",
        "firewall.filter.list",
        "firewall.nat.list",
        "bridge.host.list",
        "system.get_services",
        "interface.shutdown",
        "interface.no_shutdown",
        "interface.set_description",
        "vlan.create",
        "vlan.delete",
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
        "firewall.policy.list",
        "firewall.policy.lookup",
        "firewall.session.list",
        "firewall.vip.list",
        "firewall.service.list",
        "vdom.list",
        "ha.status",
        "vpn.ipsec.list",
        "fortimanager.adom.list",
        "fortimanager.device.list",
        "fortimanager.package.list",
        "fortimanager.install.preview",
        "fortianalyzer.device.list",
        "fortianalyzer.logs.search",
        "interface.set_trunk_vlans",
        "cdp.set",
        "lldp.set",
        "address.create",
        "address.delete",
        "address_group.create",
        "address_group.delete",
        "firewall.policy.create",
        "firewall.policy.delete",
        "firewall.policy.set_status",
        "waf.virtual_server.list",
        "waf.server_pool.list",
        "waf.policy.list",
        "waf.cert.list",
        "waf.logs.attack",
        "waf.logs.traffic",
        "waf.ip_list.list",
        "waf.server_pool.set_member_status",
        "waf.ip_list.add",
        "waf.ip_list.remove",
        "waf.policy.set_status",
        "system.get_health",
        "server.power_on",
        "server.power_off",
        "storage.get_health",
        "storage.list_pools",
        "storage.list_volumes",
        "storage.list_disks",
        "camera.get_health",
        "camera.list_streams",
        "camera.list_storage",
        "camera.get_checks",
    "camera.get_recording",
    "camera.list_channels",
        "camera.get_recording",
        "camera.list_channels",
        "runbook.manage",
        "policy.read",
        "policy.manage",
        "knowledge.read",
        "knowledge.manage",
    ],
    "approver": [
        "device.read",
        "task.read",
        "audit.read",
        "task.create",
        "device.test",
        "device.get_facts",
        "device.get_config",
        "device.get_users",
        "config.backup",
        "interface.list",
        "interface.get",
        "interface.unused_ports",
        "interface.errors",
        "cli.show",
        "cli.diagnostic",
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
        "interface.err_disabled",
        "interface.get_power",
        "interface.summary",
        "system.get_clock",
        "routing.get_routes",
        "routing.get_neighbors",
        "dhcp.get_bindings",
        "redundancy.list",
        "config.diff",
        "config.drift",
        "ip.address.list",
        "firewall.filter.list",
        "firewall.nat.list",
        "bridge.host.list",
        "system.get_services",
        "interface.shutdown",
        "interface.no_shutdown",
        "interface.set_description",
        "vlan.create",
        "vlan.delete",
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
        "firewall.policy.list",
        "firewall.policy.lookup",
        "firewall.session.list",
        "firewall.vip.list",
        "firewall.service.list",
        "vdom.list",
        "ha.status",
        "vpn.ipsec.list",
        "fortimanager.adom.list",
        "fortimanager.device.list",
        "fortimanager.package.list",
        "fortimanager.install.preview",
        "fortianalyzer.device.list",
        "fortianalyzer.logs.search",
        "interface.set_trunk_vlans",
        "cdp.set",
        "lldp.set",
        "address.create",
        "address.delete",
        "address_group.create",
        "address_group.delete",
        "firewall.policy.create",
        "firewall.policy.delete",
        "firewall.policy.set_status",
        "waf.virtual_server.list",
        "waf.server_pool.list",
        "waf.policy.list",
        "waf.cert.list",
        "waf.logs.attack",
        "waf.logs.traffic",
        "waf.ip_list.list",
        "waf.server_pool.set_member_status",
        "waf.ip_list.add",
        "waf.ip_list.remove",
        "waf.policy.set_status",
        "system.get_health",
        "server.power_on",
        "server.power_off",
        "storage.get_health",
        "storage.list_pools",
        "storage.list_volumes",
        "storage.list_disks",
        "camera.get_health",
        "camera.list_streams",
        "camera.list_storage",
        "camera.get_checks",
    "camera.get_recording",
    "camera.list_channels",
        "camera.get_recording",
        "camera.list_channels",
        "task.approve",
        "runbook.manage",
        "policy.read",
        "policy.manage",
        "knowledge.read",
        "knowledge.manage",
    ],
    "admin": ALL_PERMISSIONS,
}


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHash):
        return False


def issue_token(user: User) -> str:
    settings = get_settings()
    if not settings.jwt_secret:
        raise NetcomplyError(
            "JWT secret is not configured (NETCOMPLY_JWT_SECRET).",
            code=ErrorCode.INTERNAL_ERROR,
        )
    now = datetime.now(UTC)
    payload = {
        "sub": str(user.id),
        "username": user.username,
        "iat": int(now.timestamp()),
        "tv": user.token_version,
        "exp": int((now + timedelta(minutes=settings.jwt_ttl_minutes)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def decode_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError as exc:
        raise NetcomplyError(
            "Invalid or expired token.",
            code=ErrorCode.PERMISSION_DENIED,
            http_status=401,
        ) from exc


class CurrentUser:
    def __init__(self, user: User | None, permissions: frozenset[str]) -> None:
        self.user = user
        self.id = user.id if user else None
        self.username = user.username if user else "system"
        self.permissions = (
            permissions | frozenset({"mcp.read"}) if "mcp.use" in permissions else permissions
        )

    @property
    def is_authenticated(self) -> bool:
        return self.user is not None

    def require(self, permission: str) -> None:
        if permission not in self.permissions:
            raise NetcomplyError(
                f"Permission '{permission}' is required for this operation.",
                code=ErrorCode.PERMISSION_DENIED,
                http_status=403,
                details={"permission": permission},
            )


async def get_current_user(
    request: Request, session: AsyncSession = Depends(get_db)
) -> CurrentUser:
    """Authentication dependency. When NETCOMPLY_AUTH_REQUIRED=false
    (development only), returns an all-permissions synthetic admin."""
    settings = get_settings()
    if not settings.auth_required:
        return CurrentUser(None, frozenset(ALL_PERMISSIONS))

    header = request.headers.get("Authorization", "")
    token = header.removeprefix("Bearer ").strip() if header.startswith("Bearer ") else None
    if not token:
        # EventSource cannot set Authorization headers; SSE clients pass the
        # JWT as a query parameter. Header takes precedence when present.
        token = request.query_params.get("token") or None
    if not token:
        raise NetcomplyError(
            "Authentication required.",
            code=ErrorCode.PERMISSION_DENIED,
            http_status=401,
        )
    payload = decode_token(token)
    user = await session.get(User, uuid.UUID(payload["sub"]))
    if user is None or not user.enabled:
        raise NetcomplyError(
            "Account not found or disabled.",
            code=ErrorCode.PERMISSION_DENIED,
            http_status=401,
        )
    # A password reset bumps token_version: tokens issued before it are dead.
    if int(payload.get("tv", 0)) != user.token_version:
        raise NetcomplyError(
            "Your session has ended. Sign in again.",
            code=ErrorCode.PERMISSION_DENIED,
            http_status=401,
        )
    permissions = await load_permissions(session, user.id)
    return CurrentUser(user, permissions)


async def load_permissions(session: AsyncSession, user_id: uuid.UUID) -> frozenset[str]:
    result = await session.execute(
        select(Permission.name)
        .join(Permission.roles)
        .join(Role.users)
        .where(User.id == user_id, User.enabled.is_(True))
    )
    return frozenset(result.scalars().all())


def require(permission: str):
    """Dependency factory: enforce a permission on an endpoint."""

    async def checker(current: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        current.require(permission)
        return current

    return checker
