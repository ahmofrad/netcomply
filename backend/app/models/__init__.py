"""ORM models. Importing this package registers all tables on Base.metadata."""
from app.models.audit import AuditEvent
from app.models.base import Base
from app.models.chat import ChatMessage, ChatSession, TaskResult
from app.models.execution import DeviceLock, Execution, ExecutionStep, Snapshot
from app.models.history import CollectionRun, InterfaceStateCurrent, InterfaceStateHistory
from app.models.idempotency import IdempotencyKey
from app.models.inventory import CredentialProfile, Device, DeviceHostKey, DeviceTag, Tag
from app.models.planning import Approval, ChangeItem, ChangePlan
from app.models.rbac import Permission, Role, RolePermission, User, UserRole
from app.models.runbooks import Runbook, RunbookAction
from app.models.tasks import Task, TaskAction, TaskTarget

__all__ = [
    "Approval",
    "AuditEvent",
    "Base",
    "ChangeItem",
    "ChangePlan",
    "ChatMessage",
    "ChatSession",
    "CollectionRun",
    "CredentialProfile",
    "Device",
    "DeviceHostKey",
    "DeviceLock",
    "DeviceTag",
    "Execution",
    "ExecutionStep",
    "IdempotencyKey",
    "InterfaceStateCurrent",
    "InterfaceStateHistory",
    "Snapshot",
    "Permission",
    "Role",
    "RolePermission",
    "Runbook",
    "RunbookAction",
    "Tag",
    "Task",
    "TaskAction",
    "TaskResult",
    "TaskTarget",
    "User",
    "UserRole",
]
