"""Canonical states and enums. Mirror of STATES.md — do not add values here
without updating STATES.md first (AGENTS.md §2)."""

from __future__ import annotations

from enum import StrEnum


class CollectionStage(StrEnum):
    FACTS = "FACTS"
    INTERFACES = "INTERFACES"


class DeviceCollectionStatus(StrEnum):
    NEVER_COLLECTED = "NEVER_COLLECTED"
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"


class TaskType(StrEnum):
    OBSERVE = "OBSERVE"
    PLAN = "PLAN"
    CHANGE = "CHANGE"
    VERIFY = "VERIFY"


class DeviceRole(StrEnum):
    """Predefined device roles (DATA_MODEL.md §9).

    Roles drive risk classification (safety/risk.py escalates `core`) and
    are the vocabulary the AI may use in device_filters. Free-text roles are
    rejected at the API boundary.
    """

    CORE = "core"
    DISTRIBUTION = "distribution"
    ACCESS = "access"
    EDGE = "edge"
    FIREWALL = "firewall"
    WIRELESS_CONTROLLER = "wireless_controller"
    LOAD_BALANCER = "load_balancer"
    STORAGE = "storage"
    SERVER = "server"
    CAMERA = "camera"
    NVR = "nvr"
    OUT_OF_BAND = "out_of_band"


DEVICE_ROLES: tuple[str, ...] = tuple(r.value for r in DeviceRole)


class TaskStatus(StrEnum):
    CREATED = "CREATED"
    INTERPRETING = "INTERPRETING"
    RESOLVING_TARGETS = "RESOLVING_TARGETS"
    PLANNING = "PLANNING"
    READY = "READY"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    PRECHECK = "PRECHECK"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    BLOCKED = "BLOCKED"
    ROLLED_BACK = "ROLLED_BACK"
    ROLLBACK_FAILED = "ROLLBACK_FAILED"
    UNSUPPORTED = "UNSUPPORTED"


TERMINAL_TASK_STATES: frozenset[TaskStatus] = frozenset(
    {
        TaskStatus.SUCCESS,
        TaskStatus.PARTIAL,
        TaskStatus.FAILED,
        TaskStatus.REJECTED,
        TaskStatus.CANCELLED,
        TaskStatus.EXPIRED,
        TaskStatus.BLOCKED,
        TaskStatus.ROLLED_BACK,
        TaskStatus.ROLLBACK_FAILED,
        TaskStatus.UNSUPPORTED,
    }
)


class ChangePlanStatus(StrEnum):
    DRAFT = "DRAFT"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    SUPERSEDED = "SUPERSEDED"
    EXECUTED = "EXECUTED"


class ExecutionStatus(StrEnum):
    QUEUED = "QUEUED"
    PRECHECK = "PRECHECK"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    ROLLING_BACK = "ROLLING_BACK"
    ROLLED_BACK = "ROLLED_BACK"
    ROLLBACK_FAILED = "ROLLBACK_FAILED"


class ExecutionStepStage(StrEnum):
    CONNECT = "CONNECT"
    PRECHECK = "PRECHECK"
    BACKUP = "BACKUP"
    EXECUTION = "EXECUTION"
    VERIFY = "VERIFY"
    ROLLBACK = "ROLLBACK"
    DISCONNECT = "DISCONNECT"


class ExecutionStepStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


class ChangeItemStatus(StrEnum):
    PLANNED = "PLANNED"
    NO_CHANGE = "NO_CHANGE"
    BLOCKED = "BLOCKED"
    APPROVED = "APPROVED"
    STALE = "STALE"
    SKIPPED = "SKIPPED"
    EXECUTING = "EXECUTING"
    APPLIED = "APPLIED"
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"
    REQUIRES_REPLAN = "REQUIRES_REPLAN"
    ROLLBACK_PENDING = "ROLLBACK_PENDING"
    ROLLING_BACK = "ROLLING_BACK"
    ROLLED_BACK = "ROLLED_BACK"
    ROLLBACK_FAILED = "ROLLBACK_FAILED"


class CapabilityResultStatus(StrEnum):
    SUCCESS = "SUCCESS"
    NO_CHANGE = "NO_CHANGE"
    SKIPPED = "SKIPPED"
    FAILED = "FAILED"
    UNSUPPORTED = "UNSUPPORTED"
    BLOCKED = "BLOCKED"


class ApprovalDecision(StrEnum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class RiskLevel(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class ConnectivityStatus(StrEnum):
    UNKNOWN = "UNKNOWN"
    REACHABLE = "REACHABLE"
    UNREACHABLE = "UNREACHABLE"
    AUTH_FAILED = "AUTH_FAILED"


class SecretProviderType(StrEnum):
    DATABASE_ENCRYPTED = "database_encrypted"
    VAULT = "vault"
    CLOUD_SECRET_MANAGER = "cloud_secret_manager"  # nosec B105


class SnapshotType(StrEnum):
    PRE_CHANGE = "PRE_CHANGE"
    POST_CHANGE = "POST_CHANGE"
    CONFIG_BACKUP = "CONFIG_BACKUP"
    OBSERVATION = "OBSERVATION"


class AuditEventType(StrEnum):
    USER_LOGIN = "user.login"
    USER_LOGOUT = "user.logout"
    USER_CREATED = "user.created"
    USER_UPDATED = "user.updated"
    USER_DISABLED = "user.disabled"
    USER_ENABLED = "user.enabled"
    CHAT_ARCHIVED = "chat.archived"
    CHAT_RESTORED = "chat.restored"
    CHAT_ANSWERED = "chat.answered"
    SYSTEM_ADMIN_SEEDED = "system.admin_seeded"
    CAPABILITY_UPDATED = "capability.updated"
    CAPABILITY_DEFAULTS_RESTORED = "capability.defaults_restored"
    POLICY_CREATED = "policy.created"
    POLICY_UPDATED = "policy.updated"
    POLICY_EVALUATED = "policy.evaluated"
    POLICY_REMEDIATION_TASK = "policy.remediation_task_created"
    FINDING_OPENED = "finding.opened"
    FINDING_RESOLVED = "finding.resolved"
    DEVICE_ADDED = "device.added"
    DEVICE_UPDATED = "device.updated"
    DEVICE_DISABLED = "device.disabled"
    DEVICE_DELETED = "device.deleted"
    DEVICE_CONNECTION_TESTED = "device.connection_tested"
    DEVICE_HOST_KEY_ENROLLED = "device.host_key_enrolled"
    DEVICE_DIAGNOSTIC_SESSION = "device.diagnostic_session"
    MCP_SERVER_CREATED = "mcp_server.created"
    MCP_SERVER_UPDATED = "mcp_server.updated"
    MCP_SERVER_DELETED = "mcp_server.deleted"
    MCP_SERVER_DISCOVERED = "mcp_server.discovered"
    MCP_ACCESS_GROUP_CREATED = "mcp_access_group.created"
    MCP_ACCESS_GROUP_MEMBERS_UPDATED = "mcp_access_group.members_updated"
    MCP_TOOL_CALLED = "mcp_tool.called"
    NETBOX_INVENTORY_PREVIEWED = "netbox_inventory.previewed"
    NETBOX_INVENTORY_IMPORTED = "netbox_inventory.imported"
    SITE_CREATED = "site.created"
    SITE_UPDATED = "site.updated"
    SITE_DELETED = "site.deleted"
    CREDENTIAL_PROFILE_CREATED = "credential_profile.created"
    CREDENTIAL_PROFILE_UPDATED = "credential_profile.updated"
    TASK_CREATED = "task.created"
    TASK_INTENT_INTERPRETED = "task.intent_interpreted"
    TASK_TARGETS_RESOLVED = "task.targets_resolved"
    TASK_PLAN_CREATED = "task.plan_created"
    TASK_APPROVED = "task.approved"
    APPROVAL_DELEGATED = "approval.delegated"
    APPROVAL_DELEGATION_REVOKED = "approval.delegation_revoked"
    TASK_AUTO_APPROVED = "task.auto_approved"
    TASK_REJECTED = "task.rejected"
    TASK_CANCELLED = "task.cancelled"
    TASK_EXPIRED = "task.expired"
    EXECUTION_STARTED = "execution.started"
    EXECUTION_PRECHECK_STARTED = "execution.precheck_started"
    EXECUTION_PRECHECK_COMPLETED = "execution.precheck_completed"
    EXECUTION_DEVICE_STARTED = "execution.device_started"
    EXECUTION_DEVICE_SUCCEEDED = "execution.device_succeeded"
    EXECUTION_DEVICE_FAILED = "execution.device_failed"
    EXECUTION_VERIFICATION_STARTED = "execution.verification_started"
    EXECUTION_VERIFICATION_FAILED = "execution.verification_failed"
    EXECUTION_COMPLETED = "execution.completed"
    CHANGE_EXECUTED = "change.executed"
    CHANGE_VERIFIED = "change.verified"
    CHANGE_FAILED = "change.failed"
    ROLLBACK_STARTED = "rollback.started"
    ROLLBACK_COMPLETED = "rollback.completed"
    ROLLBACK_FAILED = "rollback.failed"
    CAMERA_AUTH_COOLDOWN = "camera.auth_cooldown"
    COLLECTION_STARTED = "collection.started"
    COLLECTION_COMPLETED = "collection.completed"
    KNOWLEDGE_CREATED = "knowledge.created"
    KNOWLEDGE_UPDATED = "knowledge.updated"
    KNOWLEDGE_DELETED = "knowledge.deleted"
