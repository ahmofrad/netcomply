"""LDAP identity service (v0.4): directory config, search, bind auth, and
group→role mapping with JIT provisioning.

Design notes:
- The bind password is Fernet-encrypted at rest (same primitive as credential
  profiles) and never leaves the service unencrypted except inside a bind call.
- The ldap3 connection is constructed per call through an injectable factory —
  tests replace it with a fake directory; no monkeypatching.
- Group mapping: an imported group's DN maps to a Netcomply role. On login,
  if the directory user has no local user record, their memberOf groups are
  matched against imported mappings; the FIRST matching role wins and the user
  is JIT-provisioned so audit/history have a stable identity.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.credentials.crypto import decrypt, encrypt
from app.models.ldap import LdapConfig, LdapGroupMapping
from app.models.mcp import McpGroup, McpGroupMember
from app.models.rbac import Role, User, UserRole

log = get_logger(__name__)


@dataclass(frozen=True)
class LdapEntry:
    dn: str
    cn: str
    username: str
    display_name: str


class DirectoryConnection(Protocol):
    """Thin wrapper over an ldap3 connection used by LdapService. Matches the
    subset of ldap3.Connection the service needs, so fakes stay small."""

    def search(
        self, base: str, filter_str: str, attributes: list[str], size_limit: int = 25
    ) -> list[dict[str, Any]]: ...

    def bind(self) -> bool: ...

    def unbind(self) -> None: ...


def default_connection_factory(
    server_uri: str, bind_dn: str, bind_password: str
) -> DirectoryConnection:
    from ldap3 import Connection, Server

    server = Server(server_uri, connect_timeout=10)
    return Connection(server, user=bind_dn, password=bind_password, auto_bind=False)


# Test hook: integration tests replace this with a fake directory (the same
# pattern as the fake device driver — the factory is the only seam).
_connection_factory = default_connection_factory


def set_connection_factory(factory) -> None:
    global _connection_factory
    _connection_factory = factory


class LdapService:
    def __init__(
        self,
        session: AsyncSession,
        connection_factory=None,
    ) -> None:
        self.session = session
        self._factory = connection_factory or _connection_factory

    # ------------------------------------------------------------ config

    async def get_config(self) -> LdapConfig | None:
        return await self.session.get(LdapConfig, 1)

    async def save_config(self, fields: dict[str, Any]) -> LdapConfig:
        config = await self.get_config()
        if config is None:
            config = LdapConfig(id=1, updated_at=datetime.now(UTC))
        if fields.get("bind_password"):
            fields["bind_password_encrypted"] = encrypt(fields.pop("bind_password"))
        else:
            fields.pop("bind_password", None)
        for key, value in fields.items():
            if hasattr(config, key):
                setattr(config, key, value)
        config.updated_at = datetime.now(UTC)
        self.session.add(config)
        await self.session.commit()
        return config

    def _bind_password(self, config: LdapConfig) -> str:
        if not config.bind_password_encrypted:
            return ""
        return decrypt(config.bind_password_encrypted)

    # ------------------------------------------------------------ directory ops

    async def test_connection(self, config: LdapConfig) -> dict[str, Any]:
        conn = self._factory(config.server_uri, config.bind_dn, self._bind_password(config))
        try:
            ok = conn.bind()
            return {"success": bool(ok)}
        except Exception as exc:
            return {"success": False, "error": str(exc)[:300]}
        finally:
            try:
                conn.unbind()
            except Exception:  # noqa: BLE001, S110  # nosec B110
                pass

    async def search_users(self, config: LdapConfig, query: str) -> list[LdapEntry]:
        return await self._search(config, config.user_base_dn, config.user_search_filter, query)

    async def search_groups(self, config: LdapConfig, query: str) -> list[LdapEntry]:
        return await self._search(config, config.group_base_dn, config.group_search_filter, query)

    async def _search(
        self, config: LdapConfig, base: str, filter_template: str, query: str
    ) -> list[LdapEntry]:
        conn = self._factory(config.server_uri, config.bind_dn, self._bind_password(config))
        try:
            conn.bind()
            filter_str = filter_template.replace("{query}", _escape_filter(query))
            entries = conn.search(
                base, filter_str, attributes=["cn", "sAMAccountName", "displayName"]
            )
            out: list[LdapEntry] = []
            for entry in entries:
                attrs = entry.get("attributes", {})
                cn = _first(attrs.get("cn"))
                out.append(
                    LdapEntry(
                        dn=entry.get("dn", ""),
                        cn=cn,
                        username=_first(attrs.get("sAMAccountName")) or cn,
                        display_name=_first(attrs.get("displayName")) or cn,
                    )
                )
            return out
        finally:
            try:
                conn.unbind()
            except Exception:  # noqa: BLE001, S110  # nosec B110
                pass

    # ------------------------------------------------------------ auth

    async def authenticate(self, username: str, password: str) -> User | None:
        """LDAP bind auth for directory users. Returns the (possibly
        JIT-provisioned) Netcomply User, or None on any failure."""
        config = await self.get_config()
        if config is None or not config.enabled:
            return None

        user = (
            await self.session.execute(select(User).where(User.username == username))
        ).scalar_one_or_none()

        if user is not None and user.auth_provider == "ldap" and user.external_subject:
            # Known directory user: bind directly with their DN.
            if not self._bind_as(config, user.external_subject, password):
                return None
            await self._touch_login(user)
            return user

        # Unknown locally: resolve via group mapping (JIT provisioning).
        if user is None:
            return await self._authenticate_via_group(config, username, password)
        return None  # local-account usernames never fall through to LDAP

    def _bind_as(self, config: LdapConfig, dn: str, password: str) -> bool:
        conn = self._factory(config.server_uri, dn, password)
        try:
            return bool(conn.bind())
        except Exception:
            return False
        finally:
            try:
                conn.unbind()
            except Exception:  # noqa: BLE001, S110  # nosec B110
                pass

    async def _authenticate_via_group(
        self, config: LdapConfig, username: str, password: str
    ) -> User | None:
        entries = await self.search_users(config, username)
        entry = next((e for e in entries if e.username.lower() == username.lower()), None)
        if entry is None:
            return None
        if not self._bind_as(config, entry.dn, password):
            return None
        groups = await self._groups_of(config, entry.dn)
        mapping = await self._mapping_for(groups)
        if mapping is None:
            return None  # directory user is valid but not in an authorized group
        role = await self.session.get(Role, mapping.role_id)
        if role is None:
            return None
        # JIT provisioning: create the user with the mapped role.
        user = User(
            username=entry.username,
            display_name=entry.display_name,
            password_hash=None,
            auth_provider="ldap",
            external_subject=entry.dn,
            enabled=True,
        )
        self.session.add(user)
        await self.session.flush()
        self.session.add(UserRole(user_id=user.id, role_id=role.id))
        await self._join_everyone(user)
        await self._touch_login(user)
        log.info("ldap_user_provisioned", username=entry.username, role=role.name)
        return user

    async def _groups_of(self, config: LdapConfig, user_dn: str) -> list[str]:
        conn = self._factory(config.server_uri, config.bind_dn, self._bind_password(config))
        try:
            conn.bind()
            entries = conn.search(
                user_dn, "(objectClass=*)", attributes=[config.member_of_attribute]
            )
            if not entries:
                return []
            attrs = entries[0].get("attributes", {})
            values = attrs.get(config.member_of_attribute) or []
            return [str(v) for v in values]
        finally:
            try:
                conn.unbind()
            except Exception:  # noqa: BLE001, S110  # nosec B110
                pass

    async def _mapping_for(self, group_dns: list[str]) -> LdapGroupMapping | None:
        if not group_dns:
            return None
        lowered = {d.lower() for d in group_dns}
        mappings = (await self.session.execute(select(LdapGroupMapping))).scalars().all()
        for mapping in mappings:
            if mapping.dn.lower() in lowered:
                return mapping
        return None

    async def _join_everyone(self, user: User) -> None:
        group = (
            await self.session.execute(select(McpGroup).where(McpGroup.name == "everyone"))
        ).scalar_one_or_none()
        if group is not None:
            self.session.add(McpGroupMember(group_id=group.id, user_id=user.id))

    async def _touch_login(self, user: User) -> None:
        user.last_login_at = datetime.now(UTC)
        await self.session.commit()

    # ------------------------------------------------------------ import

    async def import_user(self, entry: LdapEntry, role_name: str) -> User:
        role = (
            await self.session.execute(select(Role).where(Role.name == role_name))
        ).scalar_one_or_none()
        if role is None:
            from app.core.errors import ErrorCode, NetcomplyError

            raise NetcomplyError(
                f"Unknown role '{role_name}'.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=422,
            )
        existing = (
            await self.session.execute(select(User).where(User.username == entry.username))
        ).scalar_one_or_none()
        if existing is not None:
            # Re-importing assigns the role (idempotent upsert of the mapping).
            if existing.auth_provider == "ldap":
                await self._replace_role(existing, role)
                return existing
            from app.core.errors import ErrorCode, NetcomplyError

            raise NetcomplyError(
                f"A local user named '{entry.username}' already exists.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=409,
            )
        user = User(
            username=entry.username,
            display_name=entry.display_name,
            password_hash=None,
            auth_provider="ldap",
            external_subject=entry.dn,
            enabled=True,
        )
        self.session.add(user)
        await self.session.flush()
        self.session.add(UserRole(user_id=user.id, role_id=role.id))
        await self._join_everyone(user)
        await self.session.commit()
        return user

    async def import_group(self, entry: LdapEntry, role_name: str) -> LdapGroupMapping:
        role = (
            await self.session.execute(select(Role).where(Role.name == role_name))
        ).scalar_one_or_none()
        if role is None:
            from app.core.errors import ErrorCode, NetcomplyError

            raise NetcomplyError(
                f"Unknown role '{role_name}'.",
                code=ErrorCode.VALIDATION_FAILED,
                http_status=422,
            )
        existing = (
            await self.session.execute(
                select(LdapGroupMapping).where(LdapGroupMapping.dn == entry.dn)
            )
        ).scalar_one_or_none()
        if existing is not None:
            existing.role_id = role.id
            existing.cn = entry.cn
            await self.session.commit()
            return existing
        mapping = LdapGroupMapping(dn=entry.dn, cn=entry.cn, role_id=role.id)
        self.session.add(mapping)
        await self.session.commit()
        return mapping

    async def _replace_role(self, user: User, role: Role) -> None:
        from sqlalchemy import delete

        await self.session.execute(delete(UserRole).where(UserRole.user_id == user.id))
        self.session.add(UserRole(user_id=user.id, role_id=role.id))
        await self._join_everyone(user)
        await self.session.commit()


def _first(value: Any) -> str:
    if isinstance(value, list):
        return str(value[0]) if value else ""
    return str(value) if value is not None else ""


def _escape_filter(query: str) -> str:
    """Escape RFC 4515 special characters in a user-supplied filter value."""
    return (
        query.replace("\\", r"\5c")
        .replace("*", r"\2a")
        .replace("(", r"\28")
        .replace(")", r"\29")
        .replace("\x00", r"\00")
    )
