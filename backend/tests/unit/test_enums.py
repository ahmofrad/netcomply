"""Enums must stay in lockstep with STATES.md (canonical source)."""

from app.core.enums import (
    AuditEventType,
    CapabilityResultStatus,
    ChangeItemStatus,
    ChangePlanStatus,
    ConnectivityStatus,
    ExecutionStatus,
    RiskLevel,
    TaskStatus,
    TaskType,
)


def test_task_status_matches_states_doc():
    expected = {
        "CREATED",
        "INTERPRETING",
        "RESOLVING_TARGETS",
        "PLANNING",
        "READY",
        "AWAITING_APPROVAL",
        "APPROVED",
        "PRECHECK",
        "EXECUTING",
        "VERIFYING",
        "SUCCESS",
        "PARTIAL",
        "FAILED",
        "REJECTED",
        "CANCELLED",
        "EXPIRED",
        "BLOCKED",
        "ROLLED_BACK",
        "ROLLBACK_FAILED",
        "UNSUPPORTED",
    }
    assert {s.value for s in TaskStatus} == expected


def test_change_item_status_matches_states_doc():
    expected = {
        "PLANNED",
        "NO_CHANGE",
        "BLOCKED",
        "APPROVED",
        "STALE",
        "SKIPPED",
        "EXECUTING",
        "APPLIED",
        "VERIFIED",
        "FAILED",
        "REQUIRES_REPLAN",
        "ROLLBACK_PENDING",
        "ROLLING_BACK",
        "ROLLED_BACK",
        "ROLLBACK_FAILED",
    }
    assert {s.value for s in ChangeItemStatus} == expected


def test_execution_status_matches_states_doc():
    expected = {
        "QUEUED",
        "PRECHECK",
        "EXECUTING",
        "VERIFYING",
        "SUCCESS",
        "PARTIAL",
        "FAILED",
        "CANCELLED",
        "ROLLING_BACK",
        "ROLLED_BACK",
        "ROLLBACK_FAILED",
    }
    assert {s.value for s in ExecutionStatus} == expected


def test_change_plan_status_matches_states_doc():
    expected = {
        "DRAFT",
        "AWAITING_APPROVAL",
        "APPROVED",
        "REJECTED",
        "EXPIRED",
        "SUPERSEDED",
        "EXECUTED",
    }
    assert {s.value for s in ChangePlanStatus} == expected


def test_capability_result_status_matches_states_doc():
    expected = {"SUCCESS", "NO_CHANGE", "SKIPPED", "FAILED", "UNSUPPORTED", "BLOCKED"}
    assert {s.value for s in CapabilityResultStatus} == expected


def test_task_type_matches_states_doc():
    assert {t.value for t in TaskType} == {"OBSERVE", "PLAN", "CHANGE", "VERIFY"}


def test_risk_levels():
    assert {r.value for r in RiskLevel} == {"LOW", "MEDIUM", "HIGH", "CRITICAL"}


def test_connectivity_status():
    assert {c.value for c in ConnectivityStatus} == {
        "UNKNOWN",
        "REACHABLE",
        "UNREACHABLE",
        "AUTH_FAILED",
    }


def test_audit_minimum_event_set_present():
    required = {
        "user.login",
        "device.added",
        "device.updated",
        "device.disabled",
        "device.connection_tested",
        "device.host_key_enrolled",
        "credential_profile.created",
        "credential_profile.updated",
        "task.created",
        "task.intent_interpreted",
        "task.targets_resolved",
        "task.plan_created",
        "task.approved",
        "task.rejected",
        "task.cancelled",
        "task.expired",
        "execution.started",
        "execution.precheck_started",
        "execution.precheck_completed",
        "execution.device_started",
        "execution.device_succeeded",
        "execution.device_failed",
        "execution.verification_started",
        "execution.verification_failed",
        "execution.completed",
        "change.executed",
        "change.verified",
        "change.failed",
        "rollback.started",
        "rollback.completed",
        "rollback.failed",
    }
    assert required <= {e.value for e in AuditEventType}
