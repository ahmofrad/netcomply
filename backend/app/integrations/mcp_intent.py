"""External MCP tool strict input schema and namespaced AI capability catalog."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.capabilities.registry import Capability
from app.core.enums import RiskLevel
from app.core.errors import ValidationFailedError

MAX_SCHEMA_BYTES = 32768


class ExternalMcpParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    server_id: uuid.UUID
    server_name: str = Field(max_length=64)
    tool: str = Field(min_length=1, max_length=128)
    schema_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    arguments: dict[str, Any] = Field(default_factory=dict)


def validate_tool_schema(schema: dict[str, Any]) -> None:
    from jsonschema import Draft202012Validator

    try:
        Draft202012Validator.check_schema(schema)
    except Exception as exc:
        raise ValidationFailedError(
            "External MCP tool has an unsupported or malformed input schema.",
            details={"schema_hash": schema.get("x-schema-hash", "unknown")},
        ) from exc


def validate_tool_arguments(tool, arguments: dict[str, Any]) -> None:
    from jsonschema import Draft202012Validator

    schema = dict(tool.input_schema)
    schema["additionalProperties"] = False
    try:
        Draft202012Validator.check_schema(schema)
        error = next(Draft202012Validator(schema).iter_errors(arguments), None)
        if error is not None:
            raise ValueError("Invalid external tool arguments")
    except Exception as exc:
        raise ValidationFailedError(
            "External MCP arguments do not match the discovered tool schema.",
            details={"tool": tool.name},
        ) from exc


EXTERNAL_CAPABILITY = Capability(
    name="external.mcp.invoke",
    version="1.0",
    description=(
        "Read a connected external system through an explicitly administrator-allowed MCP tool. "
        "Only for external context such as NetBox/documentation/monitoring, not device access. "
        "Use the exact mcp:SERVER/TOOL capability name supplied in this request's "
        "external MCP catalog. Do not use when no allowed tool matches. Pass every "
        "required argument from its schema; do not invent fields."
    ),
    operation_type="observe",
    access="read",
    risk=RiskLevel.LOW,
    permission="mcp.invoke",
    parameters_model=ExternalMcpParams,
    approval_required=False,
    supported_platforms=frozenset(),
)
