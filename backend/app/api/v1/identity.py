"""LDAP identity management API (v0.4). Admin-only (user.manage).

Secrets: the bind password is write-only — it is never returned by any
endpoint (stored Fernet-encrypted, same primitive as credential profiles).
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, require
from app.core.errors import ErrorCode, NetcomplyError
from app.database.session import get_db
from app.identity.ldap import LdapEntry, LdapService
from app.models.ldap import LdapGroupMapping

router = APIRouter(prefix="/identity/ldap", tags=["identity"])


class LdapConfigIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    server_uri: str = Field(min_length=1, max_length=256)  # e.g. ldap://dc01.example.com
    bind_dn: str = Field(min_length=1, max_length=512)
    bind_password: str | None = Field(default=None, max_length=256)  # write-only
    user_base_dn: str = Field(min_length=1, max_length=512)
    group_base_dn: str = Field(min_length=1, max_length=512)
    user_search_filter: str = Field(
        default="(&(objectClass=person)(sAMAccountName={query}))", max_length=512
    )
    group_search_filter: str = Field(default="(&(objectClass=group)(cn={query}))", max_length=512)
    member_of_attribute: str = Field(default="memberOf", max_length=64)


class LdapConfigOut(BaseModel):
    enabled: bool
    server_uri: str
    bind_dn: str
    user_base_dn: str
    group_base_dn: str
    user_search_filter: str
    group_search_filter: str
    member_of_attribute: str
    bind_password_set: bool  # never the value


def _config_out(config) -> LdapConfigOut:
    return LdapConfigOut(
        enabled=config.enabled,
        server_uri=config.server_uri,
        bind_dn=config.bind_dn,
        user_base_dn=config.user_base_dn,
        group_base_dn=config.group_base_dn,
        user_search_filter=config.user_search_filter,
        group_search_filter=config.group_search_filter,
        member_of_attribute=config.member_of_attribute,
        bind_password_set=bool(config.bind_password_encrypted),
    )


async def _require_config(session: AsyncSession):
    config = await LdapService(session).get_config()
    if config is None or not config.server_uri:
        raise NetcomplyError(
            "LDAP is not configured.",
            code=ErrorCode.VALIDATION_FAILED,
            http_status=422,
        )
    return config


@router.get("", response_model=LdapConfigOut | dict)
async def get_ldap_config(
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("user.manage")),
):
    config = await LdapService(session).get_config()
    if config is None:
        return LdapConfigOut(
            enabled=False,
            server_uri="",
            bind_dn="",
            user_base_dn="",
            group_base_dn="",
            user_search_filter="(&(objectClass=person)(sAMAccountName={query}))",
            group_search_filter="(&(objectClass=group)(cn={query}))",
            member_of_attribute="memberOf",
            bind_password_set=False,  # noqa: B105  # nosec B105
        )
    return _config_out(config)


@router.put("", response_model=LdapConfigOut)
async def put_ldap_config(
    payload: LdapConfigIn,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("user.manage")),
):
    config = await LdapService(session).save_config(payload.model_dump(exclude_none=True))
    return _config_out(config)


@router.post("/test")
async def test_ldap_connection(
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("user.manage")),
):
    config = await _require_config(session)
    return await LdapService(session).test_connection(config)


@router.post("/search")
async def search_ldap(
    payload: dict,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("user.manage")),
):
    config = await _require_config(session)
    kind: Literal["users", "groups"] = payload.get("kind", "users")
    query = str(payload.get("query", ""))[:128]
    service = LdapService(session)
    entries = await (
        service.search_groups(config, query)
        if kind == "groups"
        else service.search_users(config, query)
    )
    return {
        "items": [
            {"dn": e.dn, "cn": e.cn, "username": e.username, "display_name": e.display_name}
            for e in entries
        ]
    }


class ImportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dn: str = Field(min_length=1, max_length=512)
    cn: str = Field(default="", max_length=256)
    username: str = Field(default="", max_length=128)
    display_name: str = Field(default="", max_length=256)
    role: str = Field(min_length=1, max_length=64)


@router.post("/import-user", status_code=201)
async def import_ldap_user(
    payload: ImportIn,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("user.manage")),
):
    user = await LdapService(session).import_user(
        LdapEntry(
            dn=payload.dn,
            cn=payload.cn or payload.username,
            username=payload.username or payload.cn,
            display_name=payload.display_name or payload.cn or payload.username,
        ),
        payload.role,
    )
    return {
        "id": str(user.id),
        "username": user.username,
        "display_name": user.display_name,
        "auth_provider": user.auth_provider,
    }


@router.post("/import-group", status_code=201)
async def import_ldap_group(
    payload: ImportIn,
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("user.manage")),
):
    mapping = await LdapService(session).import_group(
        LdapEntry(dn=payload.dn, cn=payload.cn, username=payload.cn, display_name=payload.cn),
        payload.role,
    )
    return {"id": str(mapping.id), "dn": mapping.dn, "cn": mapping.cn, "role": payload.role}


@router.get("/group-mappings")
async def list_group_mappings(
    session: AsyncSession = Depends(get_db),
    current: CurrentUser = Depends(require("user.manage")),
):
    mappings = (await session.execute(select(LdapGroupMapping))).scalars().all()
    return {
        "items": [
            {"id": str(m.id), "dn": m.dn, "cn": m.cn, "role_id": str(m.role_id)} for m in mappings
        ]
    }
