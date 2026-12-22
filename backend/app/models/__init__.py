"""ORM models. Importing this package registers all tables on Base.metadata."""

from app.models.audit import AuditEvent
from app.models.base import Base
from app.models.cameras import (
    CameraHostCooldown,
    CameraLink,
    CameraObservation,
    CameraThreshold,
)
from app.models.capabilities import CapabilityMetadataOverride
from app.models.chat import ChatMessage, ChatSession, TaskResult
from app.models.collection_coordination import CollectionLease
from app.models.execution import DeviceLock, Execution, ExecutionStep, Snapshot
from app.models.history import (
    CollectionRun,
    DeviceCollectionState,
    InterfaceStateCurrent,
    InterfaceStateHistory,
)
from app.models.idempotency import IdempotencyKey
from app.models.inventory import CredentialProfile, Device, DeviceHostKey, DeviceTag, Tag
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument
from app.models.ldap import LdapConfig, LdapGroupMapping
from app.models.mcp import (
    McpGroup,
    McpGroupMember,
    McpServer,
    McpServerGroupGrant,
    McpUserPreference,
)
from app.models.metrics import MetricSnapshot
from app.models.netbox_import import NetboxImportPreview
from app.models.notifications import Notification, NotificationDelivery
from app.models.planning import Approval, ApprovalDelegation, ChangeItem, ChangePlan
from app.models.policies import Finding, Policy, PolicyRun
from app.models.rbac import Permission, Role, RolePermission, User, UserRole
from app.models.runbooks import Runbook, RunbookAction
from app.models.tasks import Task, TaskAction, TaskTarget
from app.models.topology import TopologySnapshot

__all__ = [
    "Approval",
    "ApprovalDelegation",
    "AuditEvent",
    "Base",
    "CameraHostCooldown",
    "CameraLink",
    "CameraObservation",
    "CameraThreshold",
    "CapabilityMetadataOverride",
    "ChangeItem",
    "ChangePlan",
    "ChatMessage",
    "ChatSession",
    "CollectionLease",
    "CollectionRun",
    "CredentialProfile",
    "Device",
    "DeviceCollectionState",
    "DeviceHostKey",
    "DeviceLock",
    "DeviceTag",
    "Execution",
    "ExecutionStep",
    "Finding",
    "IdempotencyKey",
    "InterfaceStateCurrent",
    "InterfaceStateHistory",
    "KnowledgeChunk",
    "KnowledgeDocument",
    "LdapConfig",
    "LdapGroupMapping",
    "McpGroup",
    "McpGroupMember",
    "McpServer",
    "McpServerGroupGrant",
    "McpUserPreference",
    "MetricSnapshot",
    "Notification",
    "NotificationDelivery",
    "Snapshot",
    "NetboxImportPreview",
    "Permission",
    "Policy",
    "PolicyRun",
    "Role",
    "RolePermission",
    "Runbook",
    "RunbookAction",
    "Tag",
    "Task",
    "TaskAction",
    "TaskResult",
    "TaskTarget",
    "TopologySnapshot",
    "User",
    "UserRole",
]
