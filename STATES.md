# Netcomply Canonical States and Enums

## 1. Purpose

This document is the **single source of truth** for every state machine and enum used by Netcomply.

Other documents (PRD.md, TASK_LIFECYCLE.md, DATA_MODEL.md, API.md, ARCHITECTURE.md, AGENTS.md, TESTING.md) **MUST reference these definitions** instead of redefining them. If a change is needed, it is made here first and referenced elsewhere.

Backend code should implement these as explicit enums. The database should store the uppercase string values exactly as written here.

---

## 2. Conventions

- All enum values are UPPER_SNAKE_CASE.
- Enums are closed sets unless explicitly marked extensible.
- Unknown enum values received by the backend are rejected with `INVALID_ENUM_VALUE`.
- Adding a new value requires an update to this document and a migration if the enum is persisted.

---

## 3. Task Status

Tasks represent user intent and lifecycle state. Execution attempts are tracked separately (see §6).

| Value | Terminal? | Description |
|---|---|---|
| `CREATED` | No | Task record exists; interpretation not yet complete. |
| `INTERPRETING` | No | Natural-language request is being translated into structured intent. |
| `RESOLVING_TARGETS` | No | Abstract target selectors are being resolved to concrete inventory records. |
| `PLANNING` | No | Current state is being collected and a change plan is being built. |
| `READY` | No | Task is fully prepared. Read-only tasks may proceed to execution; write tasks proceed to approval. |
| `AWAITING_APPROVAL` | No | A write plan exists and is waiting for an approval decision. |
| `APPROVED` | No | An authorized user approved the exact current plan version. |
| `PRECHECK` | No | Post-approval, pre-execution state refresh is running. |
| `EXECUTING` | No | Task is actively performing its device operation, governed external MCP observation, or fixed inventory import workflow. |
| `VERIFYING` | No | Post-execution verification is running. |
| `SUCCESS` | Yes | All required operations completed successfully or returned a valid `NO_CHANGE`. |
| `PARTIAL` | Yes | Some items succeeded; others failed or were skipped. |
| `FAILED` | Yes | No acceptable completion condition was reached. |
| `REJECTED` | Yes | An approver rejected the plan. |
| `CANCELLED` | Yes | User or administrator cancelled the task before completion. |
| `EXPIRED` | Yes | The plan became too old to execute safely. |
| `BLOCKED` | Yes | Safety, policy, or validation prevents the task from proceeding. |
| `ROLLED_BACK` | Yes | A failed operation triggered a successful rollback. |
| `ROLLBACK_FAILED` | Yes | A rollback was attempted and failed. High-severity. |
| `UNSUPPORTED` | Yes | The request cannot be mapped to a supported capability or platform. |

### 3.1 Allowed transitions

Authoritative transition rules are defined in `TASK_LIFECYCLE.md`. The states above are the only legal states.

Invalid transitions are rejected server-side with `TASK_STATE_CONFLICT`.

---

## 4. Task Type

| Value | Description |
|---|---|
| `OBSERVE` | Reads device/network state or a governed external MCP observation; the fixed NetBox inventory import workflow also runs as an OBSERVE task. |
| `PLAN` | Calculates a potential change without applying it. |
| `CHANGE` | Modifies network state. Requires approval in v0.1. |
| `VERIFY` | Confirms a known condition or post-change state. |

## 4a. Device Role (predefined vocabulary, v0.10)

`devices.role` is constrained to this enum (CHECK constraints in migrations
`0012`, `0025`, `0027`, and `0028`); NULL is allowed — a role is optional. The API rejects unknown roles
and normalizes spelling ("Wireless Controller" → `wireless_controller`).

| Value | Description |
|---|---|
| `core` | Core/distribution backbone; risk-escalating in `safety/risk.py`. |
| `distribution` | Aggregation layer. |
| `access` | Access-layer switches (default). |
| `edge` | WAN/edge or DMZ device. |
| `firewall` | Security device (FortiGate family). |
| `wireless_controller` | WLC / wireless management. |
| `load_balancer` | Traffic distribution appliances. |
| `storage` | Storage arrays and storage networking (for example HPE MSA 2040/2050/2060, read-only monitoring). |
| `server` | Physical servers with a management controller (for example HPE ProLiant iLO). |
| `camera` | Physical security cameras monitored read-only (for example Hikvision DS-2CD and Dahua). |
| `nvr` | Network video recorders monitored read-only (for example Hikvision and Dahua NVRs). |
| `out_of_band` | OOB management devices. |

MikroTik RouterOS routers use the existing `edge` or `core` roles. NetBox role
`router` maps to `edge` by default during NetBox import; no `router` role is
added.

Sites (the former free-text `devices.site` column) are first-class objects —
see DATA_MODEL.md §9.1; no enum is defined for them (operators create sites
freely through `/api/v1/sites`).

---

## 5. Change Plan Status

| Value | Terminal? | Description |
|---|---|---|
| `DRAFT` | No | Plan is being constructed. |
| `AWAITING_APPROVAL` | No | Plan is complete and awaiting a decision. |
| `APPROVED` | No | An approval exists for this exact plan version. |
| `REJECTED` | Yes | An approver rejected this plan version. |
| `EXPIRED` | Yes | Plan TTL elapsed before execution. |
| `SUPERSEDED` | Yes | A newer plan version replaced this one. |
| `EXECUTED` | Yes | This plan version was used for an execution attempt. |

A new plan version supersedes any previous version. Approval is only valid for the exact version approved.

---

## 6. Execution Status

An execution is a single attempt to run a task or plan. A task may have multiple executions.

| Value | Terminal? | Description |
|---|---|---|
| `QUEUED` | No | Execution has been created and is waiting to start. |
| `PRECHECK` | No | Pre-execution state refresh in progress. |
| `EXECUTING` | No | Device mutations or reads are in progress. |
| `VERIFYING` | No | Post-execution verification in progress. |
| `SUCCESS` | Yes | All items succeeded or returned `NO_CHANGE`. |
| `PARTIAL` | Yes | Some items succeeded; others failed or were skipped. |
| `FAILED` | Yes | Execution did not reach an acceptable completion state. |
| `CANCELLED` | Yes | Execution was cancelled. Items already committed remain committed. |
| `ROLLING_BACK` | No | Rollback is in progress. |
| `ROLLED_BACK` | Yes | Rollback completed successfully. |
| `ROLLBACK_FAILED` | Yes | Rollback was attempted and failed. |

---

## 7. Execution Step Stage

| Value | Description |
|---|---|
| `CONNECT` | Establishing transport/session. |
| `PRECHECK` | Refreshing current state and validating plan assumptions. |
| `BACKUP` | Capturing pre-change evidence/configuration. |
| `EXECUTION` | Applying the planned operation. |
| `VERIFY` | Confirming the resulting state. |
| `ROLLBACK` | Reverting a change where supported. |
| `DISCONNECT` | Closing the session and releasing resources. |

### 7.1 Execution Step Status

| Value | Description |
|---|---|
| `PENDING` | Step has not started. |
| `RUNNING` | Step is in progress. |
| `SUCCESS` | Step completed successfully. |
| `FAILED` | Step failed. |
| `SKIPPED` | Step was intentionally skipped. |

---

## 8. Change Item Status

Change items represent an individual proposed change on a specific device/resource.

| Value | Terminal? | Description |
|---|---|---|
| `PLANNED` | No | Item is part of a proposed plan. |
| `NO_CHANGE` | Yes | The desired state already exists; no mutation is required. |
| `BLOCKED` | Yes | Safety or policy blocks this item (e.g. protected interface). |
| `APPROVED` | No | The containing plan version was approved. |
| `STALE` | Yes | Pre-execution state no longer matches plan assumptions. |
| `SKIPPED` | Yes | Item was intentionally not executed (e.g. stale state, dependency). |
| `EXECUTING` | No | Item is currently being applied. |
| `APPLIED` | No | The change command was accepted by the device. |
| `VERIFIED` | Yes | Post-change verification confirmed the intended state. |
| `FAILED` | Yes | The item failed to apply or failed verification. |
| `REQUIRES_REPLAN` | Yes | State changed materially; a new plan is required. |
| `ROLLBACK_PENDING` | No | Rollback has been requested for this item. |
| `ROLLING_BACK` | No | Rollback is in progress. |
| `ROLLED_BACK` | Yes | Rollback completed. |
| `ROLLBACK_FAILED` | Yes | Rollback failed. |

---

## 9. Capability Result Status

The result envelope returned by a capability execution for one target.

| Value | Description |
|---|---|
| `SUCCESS` | Operation completed and verified (where applicable). |
| `NO_CHANGE` | Desired state already existed; nothing was modified. |
| `SKIPPED` | Item was skipped by policy, pre-check, or stale-state handling. |
| `FAILED` | Operation failed. |
| `UNSUPPORTED` | Capability is not supported by the target platform/driver. |
| `BLOCKED` | Safety or authorization policy prevented execution. |

---

## 10. Approval Decision

| Value | Description |
|---|---|
| `APPROVED` | The plan version was approved. |
| `REJECTED` | The plan version was rejected. |

---

## 11. Risk Level

| Value | Description |
|---|---|
| `LOW` | Small, localized, reversible change. |
| `MEDIUM` | Multiple interfaces/devices or connectivity-related action. |
| `HIGH` | Large blast radius or critical infrastructure involvement. |
| `CRITICAL` | Operation can affect core connectivity or has significant irreversible risk. |

Risk is assigned by the backend risk service, not by the LLM.

---

## 12. Connectivity Status

Represents the last known connectivity state. This is **not** a continuous monitoring guarantee.

| Value | Description |
|---|---|
| `UNKNOWN` | No successful test/observation has occurred recently. |
| `REACHABLE` | Last connectivity test or task succeeded. |
| `UNREACHABLE` | Last connectivity attempt failed at the transport level. |
| `AUTH_FAILED` | Last connectivity attempt reached the device but authentication failed. |

---

## 13. Secret Provider Type

| Value | Description |
|---|---|
| `DATABASE_ENCRYPTED` | Secrets are encrypted at the application layer and stored in PostgreSQL. |
| `VAULT` | HashiCorp Vault or compatible external provider (future). |
| `CLOUD_SECRET_MANAGER` | Cloud provider secret manager (future). |

---

## 14. Snapshot Type

| Value | Description |
|---|---|
| `PRE_CHANGE` | State captured immediately before a change. |
| `POST_CHANGE` | State captured immediately after a change. |
| `CONFIG_BACKUP` | Full or partial configuration snapshot. |
| `OBSERVATION` | State captured for read-only/verification purposes. |

---

## 14a. Collection Evidence (v0.5)

### Collection Stage

| Value | Description |
|---|---|
| `FACTS` | Normalized device facts and connectivity evidence. |
| `INTERFACES` | Normalized interface current-state and transition evidence. |

### Device Collection Status

| Value | Description |
|---|---|
| `NEVER_COLLECTED` | No collection attempt has been recorded; timestamps remain null. |
| `RUNNING` | The stage is being attempted. |
| `SUCCESS` | The latest stage attempt produced a successful observation. |
| `PARTIAL` | Device-level coverage includes both successful and unsuccessful stages; individual stage rows retain their own outcomes. |
| `FAILED` | The latest stage attempt failed. Previous successful evidence remains unchanged. |

`STALE` is a derived evidence condition, not a persisted collection status. Evidence is stale when it has no successful observation, exceeds the configured freshness threshold, or has a later unsuccessful attempt. Collection freshness never relaxes fresh pre-checks for writes.

---

## 15. Audit Event Types (v0.1 minimum set)

The audit event type string is extensible, but the following must exist in v0.1:

```text
user.login
user.logout
user.created
chat.archived
chat.restored
chat.answered
system.admin_seeded
capability.updated
capability.defaults_restored
device.added
device.updated
device.disabled
device.deleted
device.connection_tested
device.host_key_enrolled
device.diagnostic_session
mcp_server.created
mcp_server.updated
mcp_server.deleted
mcp_server.discovered
mcp_access_group.created
mcp_access_group.members_updated
mcp_tool.called
netbox_inventory.previewed
netbox_inventory.imported
site.created
site.updated
site.deleted
credential_profile.created
credential_profile.updated
task.created
task.intent_interpreted
task.targets_resolved
task.plan_created
task.approved
task.auto_approved
task.rejected
task.cancelled
task.expired
approval.delegated
approval.delegation_revoked
policy.created
policy.updated
policy.evaluated
policy.remediation_task_created
finding.opened
finding.resolved
execution.started
execution.precheck_started
execution.precheck_completed
execution.device_started
execution.device_succeeded
execution.device_failed
execution.verification_started
execution.verification_failed
execution.completed
change.executed
change.verified
change.failed
rollback.started
rollback.completed
rollback.failed
camera.auth_cooldown
collection.started
collection.completed
knowledge.created
knowledge.updated
knowledge.deleted
```

New event types may be added, but existing types must not change meaning.

Outbound MCP registry create/update/delete/discover and tool calls use the
`mcp_server.*` / `mcp_tool.called` events above, alongside normal task and
execution-start/completion events. Metadata is bounded and secret-free.

External MCP targets use the existing `PENDING`/`SUCCESS`/`FAILED` per-target
outcome vocabulary. Their persisted result type is the non-enum identifier
`mcp_observation`, not a new task, execution, or capability-result status.
Exactly one action/target/call completes as `SUCCESS` or `FAILED`, so the task
cannot be `PARTIAL`. See TASK_LIFECYCLE.md §3a and DATA_MODEL.md §16–§18.

The NetBox inventory import (CAPABILITIES.md §7b) emits `netbox_inventory.previewed`
when a preview is stored and `netbox_inventory.imported` when a confirmation
finishes, on the same task as the regular `task.created`,
`execution.started/completed` events, one `mcp_tool.called` per NetBox read, and
`device.added` per created device. Its persisted result type is the non-enum
identifier `netbox_import`. It uses the existing per-target `SUCCESS`/`FAILED`
vocabulary and the existing task statuses: `PARTIAL` only when a confirmation
both created devices and skipped collisions (TASK_LIFECYCLE.md §3b). Candidate
classification values `new`, `existing`, `conflict`, `unsupported` are import
result data, not task, execution, or capability-result states.

---

## 16. Error Codes (initial stable set)

Error codes are stable machine-readable strings returned by the API. The full list may grow, but these must exist in v0.1:

```text
INVALID_ENUM_VALUE
UNKNOWN_CAPABILITY
UNSUPPORTED_CAPABILITY
INTENT_SCHEMA_INVALID
AI_PROVIDER_ERROR
TARGET_AMBIGUOUS
TARGET_NOT_FOUND
DEVICE_ALREADY_EXISTS
DEVICE_HAS_HISTORY
DEVICE_DISABLED
DEVICE_UNREACHABLE
AUTHENTICATION_FAILED
HOST_KEY_UNKNOWN
HOST_KEY_MISMATCH
COMMAND_TIMEOUT
COMMAND_REJECTED
SAFETY_BLOCKED
PARSING_FAILED
VERIFICATION_FAILED
PLAN_VERSION_MISMATCH
PLAN_EXPIRED
TASK_STATE_CONFLICT
TASK_NOT_CANCELLABLE
DEVICE_LOCK_CONFLICT
STALE_STATE
EXECUTION_INTERRUPTED
PERMISSION_DENIED
RATE_LIMITED
IDEMPOTENCY_CONFLICT
COLLECTION_ALREADY_RUNNING
COLLECTION_QUEUE_UNAVAILABLE
MCP_SERVER_UNAVAILABLE
MCP_TOOL_NOT_ALLOWED
MCP_TOOL_CHANGED
MCP_SERVER_DISABLED
MCP_SERVER_HAS_HISTORY
NOT_FOUND
VALIDATION_FAILED
INTERNAL_ERROR
```

Additional error codes may be added, but existing codes must remain stable.
The MCP codes above apply to outbound integrations, not the nine inbound `/mcp`
tool names: `MCP_SERVER_UNAVAILABLE` means unavailable/invalid upstream, `MCP_TOOL_NOT_ALLOWED`
means disabled-at-submission or non-exact allowlist selection, `MCP_TOOL_CHANGED`
means missing/different pinned descriptor, `MCP_SERVER_DISABLED` prevents queued
execution, and `MCP_SERVER_HAS_HISTORY` prevents registry deletion. API.md §18b
lists their HTTP statuses.

---

## 17. How to reference this document

When another document needs to mention these states/enums, it should say:

```text
See STATES.md §3 (Task Status)
```

or equivalent. Do not copy the full enum list unless the copy is explicitly marked as a convenience excerpt.
