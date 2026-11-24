"""Strict input models for the internal Netcomply MCP surface."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InventorySearch(StrictInput):
    search: str | None = Field(default=None, max_length=253)
    site: str | None = Field(default=None, max_length=64)
    role: str | None = Field(default=None, max_length=64)
    vendor: str | None = Field(default=None, max_length=32)
    platform: str | None = Field(default=None, max_length=32)
    enabled: bool | None = None
    limit: int = Field(default=50, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class DeviceObservationsGet(StrictInput):
    device_id: uuid.UUID
    include_interfaces: bool = True
    interface_limit: int = Field(default=100, ge=1, le=200)


class CapabilityCatalogList(StrictInput):
    platform: str | None = Field(default=None, max_length=32)


class ExplicitTargets(StrictInput):
    device_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)


class ExplicitAction(StrictInput):
    capability: str = Field(min_length=1, max_length=128)
    parameters: dict = Field(default_factory=dict)


class TaskCreate(StrictInput):
    type: Literal["OBSERVE", "PLAN", "CHANGE", "VERIFY"]
    targets: ExplicitTargets
    actions: list[ExplicitAction] = Field(min_length=1, max_length=10)


class TaskIdInput(StrictInput):
    task_id: uuid.UUID


class ExecutionGet(StrictInput):
    execution_id: uuid.UUID


class CollectionRunRequest(StrictInput):
    """A manual request; collection never accepts target or driver overrides."""
