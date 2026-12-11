"""Stable error codes (STATES.md §16) and the application error envelope.

User-facing messages must be actionable and secret-free (AGENTS.md §26).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    INVALID_ENUM_VALUE = "INVALID_ENUM_VALUE"
    UNKNOWN_CAPABILITY = "UNKNOWN_CAPABILITY"
    UNSUPPORTED_CAPABILITY = "UNSUPPORTED_CAPABILITY"
    INTENT_SCHEMA_INVALID = "INTENT_SCHEMA_INVALID"
    AI_PROVIDER_ERROR = "AI_PROVIDER_ERROR"
    TARGET_AMBIGUOUS = "TARGET_AMBIGUOUS"
    TARGET_NOT_FOUND = "TARGET_NOT_FOUND"
    DEVICE_ALREADY_EXISTS = "DEVICE_ALREADY_EXISTS"
    DEVICE_HAS_HISTORY = "DEVICE_HAS_HISTORY"
    DEVICE_DISABLED = "DEVICE_DISABLED"
    DEVICE_UNREACHABLE = "DEVICE_UNREACHABLE"
    AUTHENTICATION_FAILED = "AUTHENTICATION_FAILED"
    HOST_KEY_UNKNOWN = "HOST_KEY_UNKNOWN"
    HOST_KEY_MISMATCH = "HOST_KEY_MISMATCH"
    COMMAND_TIMEOUT = "COMMAND_TIMEOUT"
    COMMAND_REJECTED = "COMMAND_REJECTED"
    SAFETY_BLOCKED = "SAFETY_BLOCKED"
    PARSING_FAILED = "PARSING_FAILED"
    VERIFICATION_FAILED = "VERIFICATION_FAILED"
    PLAN_VERSION_MISMATCH = "PLAN_VERSION_MISMATCH"
    PLAN_EXPIRED = "PLAN_EXPIRED"
    TASK_STATE_CONFLICT = "TASK_STATE_CONFLICT"
    TASK_NOT_CANCELLABLE = "TASK_NOT_CANCELLABLE"
    DEVICE_LOCK_CONFLICT = "DEVICE_LOCK_CONFLICT"
    STALE_STATE = "STALE_STATE"
    EXECUTION_INTERRUPTED = "EXECUTION_INTERRUPTED"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    RATE_LIMITED = "RATE_LIMITED"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    COLLECTION_ALREADY_RUNNING = "COLLECTION_ALREADY_RUNNING"
    COLLECTION_QUEUE_UNAVAILABLE = "COLLECTION_QUEUE_UNAVAILABLE"
    MCP_SERVER_UNAVAILABLE = "MCP_SERVER_UNAVAILABLE"
    MCP_TOOL_NOT_ALLOWED = "MCP_TOOL_NOT_ALLOWED"
    MCP_TOOL_CHANGED = "MCP_TOOL_CHANGED"
    MCP_SERVER_DISABLED = "MCP_SERVER_DISABLED"
    MCP_SERVER_HAS_HISTORY = "MCP_SERVER_HAS_HISTORY"
    NOT_FOUND = "NOT_FOUND"
    VALIDATION_FAILED = "VALIDATION_FAILED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class NetcomplyError(Exception):
    """Base application error carrying a stable code and safe message."""

    code: ErrorCode = ErrorCode.INTERNAL_ERROR
    http_status: int = 500

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        code: ErrorCode | None = None,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code
        if http_status is not None:
            self.http_status = http_status
        self.message = message
        self.details = details or {}


class NotFoundError(NetcomplyError):
    code = ErrorCode.NOT_FOUND
    http_status = 404


class ValidationFailedError(NetcomplyError):
    code = ErrorCode.VALIDATION_FAILED
    http_status = 422


class DeviceAlreadyExistsError(NetcomplyError):
    code = ErrorCode.DEVICE_ALREADY_EXISTS
    http_status = 409


class DeviceHasHistoryError(NetcomplyError):
    """Guarded hard delete: the device has task/evidence history (DATA_MODEL.md
    §9.4). History is the audit spine and is never erased; disable instead."""

    code = ErrorCode.DEVICE_HAS_HISTORY
    http_status = 409


class DeviceDriverError(NetcomplyError):
    """Base class for normalized driver errors (DEVICE_DRIVERS.md §15)."""

    http_status = 502


class DeviceUnreachableError(DeviceDriverError):
    code = ErrorCode.DEVICE_UNREACHABLE


class AuthenticationFailedError(DeviceDriverError):
    code = ErrorCode.AUTHENTICATION_FAILED


class HostKeyMismatchError(DeviceDriverError):
    code = ErrorCode.HOST_KEY_MISMATCH


class HostKeyUnknownError(DeviceDriverError):
    code = ErrorCode.HOST_KEY_UNKNOWN


class CommandTimeoutError(DeviceDriverError):
    code = ErrorCode.COMMAND_TIMEOUT


class ParsingFailedError(DeviceDriverError):
    code = ErrorCode.PARSING_FAILED
