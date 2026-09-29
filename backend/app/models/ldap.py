"""LDAP identity models (v0.4): directory config + group→role mappings."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class LdapConfig(Base):
    """Singleton row (id always 1): the directory connection. The bind
    password is Fernet-encrypted at rest like every other secret."""

    __tablename__ = "ldap_config"

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    server_uri: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    bind_dn: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    bind_password_encrypted: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    user_base_dn: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    group_base_dn: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    user_search_filter: Mapped[str] = mapped_column(
        String(512), nullable=False, default="(&(objectClass=person)(sAMAccountName={query}))"
    )
    group_search_filter: Mapped[str] = mapped_column(
        String(512), nullable=False, default="(&(objectClass=group)(cn={query}))"
    )
    member_of_attribute: Mapped[str] = mapped_column(String(64), nullable=False, default="memberOf")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class LdapGroupMapping(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """An imported directory group mapped to a Netcomply role: any LDAP user
    whose memberOf includes this DN logs in with this role (JIT-provisioned)."""

    __tablename__ = "ldap_group_mappings"

    dn: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)
    cn: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    role_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("roles.id", ondelete="CASCADE"), nullable=False
    )
