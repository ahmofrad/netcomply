"""API schemas for inventory (API.md §9). Secrets never appear in responses."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SiteRef(BaseModel):
    """Site reference by name. Resolved server-side to a Site row.

    If `create` is true and the site does not exist yet, it is created
    (inline provisioning); otherwise an unknown site is a validation error.
    """

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64, pattern=r"^[\w][\w\-\. ]*$")
    create: bool = False


class SiteOut(BaseModel):
    id: str
    name: str
    description: str | None = None
    device_count: int = 0


class SiteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64, pattern=r"^[\w][\w\-\. ]*$")
    description: str | None = None


class SiteUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64, pattern=r"^[\w][\w\-\. ]*$")
    description: str | None = None


class TransportSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["ssh", "https", "netconf", "restconf"] = "ssh"
    port: int = Field(default=22, ge=1, le=65535)


class DeviceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hostname: str = Field(min_length=1, max_length=253)
    management_ip: str
    vendor: Literal[
        "cisco", "fortinet", "hpe", "mikrotik", "hikvision", "dahua", "generic", "fake"
    ]
    platform: str = Field(
        pattern="^(ios|iosxe|nxos|asa|fortios|fortiweb|fortimanager|fortianalyzer|ftd|fmc|ilo|msa|routeros|isapi|dahua|nvr|onvif|fake)$"
    )
    device_type: Literal[
        "switch", "firewall", "router", "waf", "management", "server", "storage", "camera", "nvr"
    ] = "switch"
    role: str | None = None
    site: SiteRef | None = None
    location: str | None = None
    vdom: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")
    tags: list[str] = Field(default_factory=list)
    transport: TransportSpec = TransportSpec()
    credential_profile_id: uuid.UUID | None = None
    enabled: bool = True
    protected: bool = False
    protected_reason: str | None = None

    @field_validator("hostname")
    @classmethod
    def _strip_hostname(cls, v: str) -> str:
        return v.strip()

    @field_validator("role")
    @classmethod
    def _role_in_catalog(cls, v: str | None) -> str | None:
        if v is None:
            return None
        from app.core.enums import DEVICE_ROLES

        normalized = v.strip().lower().replace(" ", "_").replace("-", "_")
        if normalized not in DEVICE_ROLES:
            raise ValueError(f"Unknown role '{v}'. Allowed roles: {', '.join(DEVICE_ROLES)}")
        return normalized


class DeviceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hostname: str | None = None
    management_ip: str | None = None
    vendor: Literal[
        "cisco", "fortinet", "hpe", "mikrotik", "hikvision", "dahua", "generic", "fake"
    ] | None = None
    platform: str | None = Field(
        default=None,
        pattern="^(ios|iosxe|nxos|asa|fortios|fortiweb|fortimanager|fortianalyzer|ftd|fmc|ilo|msa|routeros|isapi|dahua|nvr|onvif|fake)$",
    )
    device_type: (
        Literal[
            "switch",
            "firewall",
            "router",
            "waf",
            "management",
            "server",
            "storage",
            "camera",
            "nvr",
        ]
        | None
    ) = None
    role: str | None = None
    site: SiteRef | None = None
    location: str | None = None
    vdom: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")
    tags: list[str] | None = None
    transport: TransportSpec | None = None
    credential_profile_id: uuid.UUID | None = None
    enabled: bool | None = None
    protected: bool | None = None
    protected_reason: str | None = None

    @field_validator("role")
    @classmethod
    def _role_in_catalog(cls, v: str | None) -> str | None:
        if v is None:
            return None
        from app.core.enums import DEVICE_ROLES

        normalized = v.strip().lower().replace(" ", "_").replace("-", "_")
        if normalized not in DEVICE_ROLES:
            raise ValueError(f"Unknown role '{v}'. Allowed roles: {', '.join(DEVICE_ROLES)}")
        return normalized


class DeviceOut(BaseModel):
    id: str
    hostname: str
    management_ip: str
    vendor: str
    platform: str
    model: str | None = None
    serial_number: str | None = None
    os_version: str | None = None
    device_type: str
    role: str | None = None
    vdom: str | None = None
    site: SiteOut | None = None
    tags: list[str] = []
    transport: dict = {}
    credential_profile_id: str | None = None
    enabled: bool
    protected: bool
    protected_reason: str | None = None
    connectivity_status: str
    last_seen_at: str | None = None
    created_at: str | None = None


class Page(BaseModel):
    limit: int
    offset: int
    total: int


class DeviceListOut(BaseModel):
    items: list[DeviceOut]
    page: Page


class TaskAcceptedOut(BaseModel):
    status: str = "accepted"
    task_id: str


class TaskOut(BaseModel):
    id: str
    task_type: str
    status: str
    original_prompt: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    created_at: str | None = None
    completed_at: str | None = None


class HostKeyOut(BaseModel):
    id: str
    key_type: str
    fingerprint: str
    first_seen_at: str | None = None
    last_verified_at: str | None = None


class SecretPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = ""
    password: str | None = None  # None = keep current password (PATCH) or omit for Vault
    enable_secret: str | None = None


class CredentialProfileCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    provider: Literal["database_encrypted", "vault"] = "database_encrypted"
    secret_reference: str | None = Field(default=None, max_length=512)
    username_hint: str | None = Field(default=None, max_length=128)
    secret: SecretPayload | None = None


class CredentialProfileOut(BaseModel):
    id: str
    name: str
    provider: str
    secret_reference: str | None = None
    username_hint: str | None = None
    has_enable_secret: bool
    enabled: bool
    created_at: str | None = None
