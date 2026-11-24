# Netcomply Data Model

## 1. Purpose

This document defines the initial relational data model for Netcomply.

PostgreSQL is the application source of truth for:

- inventory,
- tasks,
- plans,
- approvals,
- execution state,
- snapshots,
- audit history,
- chat state,
- credential references.

The model is designed around one-time Tasks first. Future Runbooks and Policies should reuse the same execution path.

---

## 2. Modeling Principles

1. Use stable opaque IDs.
2. Preserve immutable historical facts where possible.
3. Store exact resolved targets used by a task.
4. Store plan versions.
5. Separate Task state from Execution attempts.
6. Store per-device and per-change results.
7. Never store plaintext passwords.
8. Audit events are append-oriented.
9. Avoid vendor-specific columns in core task tables.
10. Normalize common entities; use JSONB for bounded extensibility, not as a substitute for schema design.

---

## 3. ID Strategy

Recommended IDs:

```text
UUID
UUIDv7
ULID
```

Examples:

```text
usr_...
dev_...
task_...
plan_...
chg_...
exec_...
audit_...
```

Prefixing is optional at database level but useful at API/log level.

---

# 4. Core Entity Relationship Overview

```text
User
 │
 ├──< Task
 │      │
 │      ├──< TaskTarget >── Device
 │      ├──< TaskAction
 │      ├──< ChangePlan
 │      │      └──< ChangeItem
 │      ├──< Approval
 │      ├──< Execution
 │      │      └──< ExecutionStep
 │      ├──< TaskResult
 │      └──< AuditEvent
 │
 └──< ChatSession
         └──< ChatMessage

Device
 │
 ├──< DeviceTag >── Tag
 ├── CredentialProfile
 └──< Snapshot
```

---

# 5. `users`

Purpose:

Authenticated Netcomply users.

Fields:

```text
id                  PK
username            unique
display_name
email               nullable
password_hash       nullable for external identity
auth_provider
external_subject    nullable
enabled             boolean
created_at
updated_at
last_login_at
```

Constraints:

```text
username unique
external_subject unique within provider
```

Do not store plaintext passwords.

---

# 6. `roles`

Fields:

```text
id
name
description
created_at
```

Examples:

```text
viewer
operator
engineer
approver
admin
```

---

# 7. `permissions`

Fields:

```text
id
name
description
```

Examples:

```text
device.read
device.create
task.create
task.approve
interface.list
interface.shutdown
```

---

# 8. RBAC Join Tables

```text
user_roles
role_permissions
```

Potential future scope tables:

```text
role_device_groups
role_sites
role_tags
```

---

# 9. `devices`

Purpose:

Authoritative managed inventory.

Fields:

```text
id
hostname
management_ip
vendor
platform
model
serial_number
os_version
device_type
role
site
location
transport_type
transport_port
credential_profile_id
enabled
protected
protected_reason nullable
connectivity_status
last_seen_at
facts_updated_at
created_at
updated_at
```

Indexes:

```text
hostname
management_ip
vendor
platform
site
role
enabled
```

Uniqueness (v0.1):

- `hostname` is unique, case-insensitive;
- `management_ip` is unique.

This is a deliberate v0.1 constraint (PRD §11.1): natural-language targets such as "SW-HQ-01" must resolve to exactly one device. A future multi-tenant or overlapping-address-space deployment may relax `management_ip` uniqueness, but relaxing `hostname` requires revisiting target-resolution semantics first.

`protected` marks a device whose interfaces must not be modified by v0.1 write capabilities; `protected_reason` records why (e.g. "uplink to core"). Protected devices cause affected change items to be `BLOCKED` (STATES.md §8).

## 9.1 `device_host_keys`

Purpose:

Persist SSH host key fingerprints for the v0.1 accept-new (TOFU) policy (SECURITY.md §10.1).

Fields:

```text
id
device_id
key_type
fingerprint
first_seen_at
last_verified_at
enrolled_by_user_id nullable
created_at
```

Constraints:

```text
unique(device_id, key_type)
```

Rules:

- A stored fingerprint is never overwritten automatically.
- Re-enrollment requires an explicit administrative action and emits `device.host_key_enrolled`.
- A connection presenting a different fingerprint fails with `HOST_KEY_MISMATCH`.

---

# 10. `tags`

Fields:

```text
id
name
created_at
```

`name` should be unique.

---

# 11. `device_tags`

Fields:

```text
device_id
tag_id
```

Composite PK:

```text
(device_id, tag_id)
```

---

# 12. `credential_profiles`

Purpose:

Metadata and encrypted/reference storage for device credentials.

Fields:

```text
id
name
provider_type
secret_reference
encrypted_secret_blob   nullable
encrypted_enable_secret nullable
username_hint           nullable
enabled
created_at
updated_at
last_rotated_at         nullable
```

`encrypted_enable_secret` holds an optional Cisco enable/privilege-escalation secret (PRD §44 decision 2). It follows the same handling rules as `encrypted_secret_blob`.

Provider examples:

```text
database_encrypted
vault
cloud_secret_manager
```

Rules:

- do not expose encrypted blobs through API,
- encryption key must not live in the same DB record,
- future external providers should use `secret_reference`.

---

# 13. `chat_sessions`

Fields:

```text
id
owner_user_id
title
created_at
updated_at
archived_at nullable
```

---

# 14. `chat_messages`

Fields:

```text
id
session_id
role
content
task_id nullable
created_at
metadata_json nullable
```

`role`:

```text
user
assistant
system_internal
```

Avoid storing secrets in messages.

---

# 15. `tasks`

Purpose:

Primary one-time unit of work.

Fields:

```text
id
task_type
status
requester_id
chat_session_id nullable
original_prompt nullable
intent_version nullable
intent_json jsonb nullable
source
created_at
updated_at
completed_at nullable
error_code nullable
error_message nullable
cancel_requested_at nullable
```

`task_type`:

```text
OBSERVE
PLAN
CHANGE
VERIFY
```

`source`:

```text
chat
api
runbook_future
policy_future
```

Indexes:

```text
status
task_type
requester_id
created_at desc
```

---

# 16. `task_targets`

Purpose:

Store concrete targets resolved for a Task.

Fields:

```text
id
task_id
device_id
selector_metadata jsonb nullable
resolved_at
status
```

Why store targets?

Because:

```text
"all HQ switches"
```

may resolve differently tomorrow. Audit must preserve which devices were selected at execution time.

---

# 17. `task_actions`

Purpose:

Normalized requested capabilities.

Fields:

```text
id
task_id
sequence
capability_name
capability_version
parameters_json
access_type
risk
created_at
```

Example:

```json
{
  "capability_name": "interface.shutdown",
  "parameters_json": {
    "interface": "Gi1/0/15"
  }
}
```

---

# 18. `task_results`

Purpose:

Store read results and summaries.

Fields:

```text
id
task_id
device_id nullable
action_id nullable
result_type
status
result_json
created_at
```

For large data, future storage may move raw payloads to object storage with references.

---

# 19. `change_plans`

Purpose:

Versioned plan for write tasks.

Fields:

```text
id
task_id
version
status
risk
summary_json
created_at
expires_at
superseded_at nullable
```

Constraints:

```text
unique(task_id, version)
```

`status` is the canonical Change Plan Status enum (STATES.md §5).

---

# 20. `change_items`

Purpose:

Individual proposed changes.

Fields:

```text
id
change_plan_id
device_id
action_id
resource_type
resource_id
capability_name
before_state_json
proposed_state_json
prechecks_json
risk
status
reason
rollback_metadata_json nullable
created_at
```

`status` is the canonical Change Item Status enum (STATES.md §8).

---

# 21. `approvals`

Purpose:

Approval decisions against an exact plan version.

Fields:

```text
id
task_id
change_plan_id
plan_version
approver_id
decision
comment nullable
created_at
```

`decision`:

```text
APPROVED
REJECTED
```

Future multi-approval model can store multiple records.

Important:

An approval must not be reusable for a different plan version.

---

# 22. `executions`

Purpose:

One concrete execution attempt.

A Task may have multiple execution attempts.

Fields:

```text
id
task_id
change_plan_id nullable
attempt_number
status
started_at nullable
finished_at nullable
triggered_by_user_id nullable
worker_id nullable
error_code nullable
error_message nullable
created_at
```

`status` is the canonical Execution Status enum (STATES.md §6).

Constraint:

```text
unique(task_id, attempt_number)
```

---

# 23. `execution_steps`

Purpose:

Detailed per-device/per-item progress.

Fields:

```text
id
execution_id
device_id
change_item_id nullable
action_id nullable
stage
status
sequence
started_at nullable
finished_at nullable
result_json nullable
error_code nullable
error_message nullable
```

Stages:

```text
CONNECT
PRECHECK
BACKUP
EXECUTION
VERIFY
ROLLBACK
DISCONNECT
```

---

# 24. `device_locks`

Purpose:

Prevent conflicting writes.

Fields:

```text
device_id PK
execution_id
task_id
lock_type
acquired_at
expires_at
owner_worker_id
```

Lock acquisition should be transactional.

Lock expiration supports crash recovery.

---

# 25. `snapshots`

Purpose:

Store relevant state before/after operations.

Fields:

```text
id
device_id
task_id nullable
execution_id nullable
snapshot_type
resource_type nullable
resource_id nullable
captured_at
data_json
content_hash nullable
storage_reference nullable
```

`snapshot_type`:

```text
PRE_CHANGE
POST_CHANGE
CONFIG_BACKUP
OBSERVATION
```

Large configuration snapshots may be stored externally.

---

# 26. `audit_events`

Purpose:

Append-oriented security and operations history.

Fields:

```text
id
event_type
actor_user_id nullable
request_id nullable
task_id nullable
execution_id nullable
device_id nullable
source_ip nullable
metadata_json
created_at
```

Indexes:

```text
event_type
actor_user_id
task_id
execution_id
device_id
created_at desc
```

Audit tables should not be casually updated by normal application flows.

---

# 27. `idempotency_keys`

Purpose:

Prevent duplicate client actions.

Fields:

```text
id
user_id
key
endpoint_scope
request_hash
response_reference
created_at
expires_at
```

Unique:

```text
(user_id, key, endpoint_scope)
```

---

# 28. `device_facts`

Optional separate table if facts history is useful.

Fields:

```text
id
device_id
hostname
model
serial_number
os_version
uptime_seconds
facts_json
captured_at
```

This avoids overwriting all discovery history on `devices`.

---

# 29. `capability_registry`

Capabilities may live entirely in code, but a DB table can expose metadata.

Possible fields:

```text
name
version
access_type
risk
enabled
metadata_json
```

Recommendation:

Source of truth remains application code in v0.1. Database may store enable/disable policy later.

---

# 30. State Consistency Rules

## 30.1 Task and Execution are different

Do not use a single row to represent both user intent and each execution attempt.

Why:

A failed attempt may be retried.

Task:

```text
task_123
```

Executions:

```text
exec_1 failed
exec_2 success
```

The historical relationship should remain visible.

---

## 30.2 Plans are immutable after approval

Once a plan is approved, do not edit it in place.

Instead:

```text
plan v1 → superseded
plan v2 → new approval required
```

---

## 30.3 Snapshot immutability

Snapshots represent observed historical facts.

Do not overwrite a pre-change snapshot after execution.

---

# 31. JSONB Usage Guidance

Good JSONB use:

```text
intent_json
parameters_json
before_state_json
proposed_state_json
result_json
metadata_json
```

These payloads are naturally structured but may vary across capabilities.

Bad JSONB use:

Putting all device fields into one JSON column and making common queries difficult.

Frequently filtered fields belong in relational columns.

---

# 32. Soft Delete

For high-value historical entities, prefer:

```text
enabled=false
archived_at
deleted_at
```

over destructive deletion.

In particular:

- devices referenced by audit history,
- credential profile metadata,
- users referenced by approvals.

Historical foreign keys must remain resolvable.

---

# 33. Referential Integrity

Examples:

```text
task.requester_id → users.id
task_targets.device_id → devices.id
change_items.change_plan_id → change_plans.id
approvals.change_plan_id → change_plans.id
executions.task_id → tasks.id
execution_steps.execution_id → executions.id
```

Use FK constraints unless there is a strong operational reason not to.

---

# 34. Timestamp Rules

Store timestamps in UTC.

API returns ISO-8601 timestamps with timezone.

Example:

```text
2026-09-23T12:10:00Z
```

Frontend handles presentation timezone.

---

# 35. Migration Strategy

Use Alembic.

Migration rules:

1. Every schema change gets a migration.
2. Avoid editing old applied migrations.
3. Destructive migrations require review.
4. Data backfills should be explicit.
5. Large table changes should consider production lock behavior.
6. Downgrade support is desirable but not always mandatory for irreversible production data changes; document exceptions.

---

# 36. Initial Schema Milestones

## Milestone 1

```text
users
devices
credential_profiles
tasks
task_targets
task_actions
audit_events
```

Enough for:

```text
inventory
connectivity test
read-only task
```

## Milestone 2

```text
change_plans
change_items
approvals
executions
execution_steps
snapshots
device_locks
```

Enough for:

```text
approved write task
```

## Milestone 3

```text
chat_sessions
chat_messages
task_results
idempotency_keys
```

Enough for polished UI and production behavior.

---

# 37. Implemented v0.2 Tables

## 37.1 `interface_state_current`

Latest known state per (device, interface). `state_since` is the timestamp of
the last admin/oper transition; it is only as old as actual observed evidence.

## 37.2 `interface_state_history`

Append-only transition log (initial observation + every state change) with
`detail_json` carrying the from/to pair.

## 37.3 `collection_runs`

One row per collection sweep (`trigger`: scheduled/manual) or scoped observation
(`observe_task`), with device totals — the evidence coverage record for
time-based queries. `devices_partial` counts devices with mixed stage outcomes
and is not folded into success or failure. Scoped observations do not create an
inventory-wide sweep or evaluate policies.

## 37.4 `device_collection_states`

Latest attempt and latest successful observation for each `(device_id, stage)` pair.
Stages are defined in STATES.md §14a. `latest_run_id` links to the attempt; the stage
status, bounded error fields, attempt timestamp, and successful-observation timestamp
are independent so a failed refresh cannot overwrite the last good observation time.
Existing devices receive both stage rows with `NEVER_COLLECTED` and null timestamps.

The database stores no `STALE` status. Queries derive staleness from these timestamps
and the configured threshold. Cached observations never replace fresh write pre-checks.

## 37.5 Collection coordination and device locks

`collection_leases` has a singleton key, run ID, owner, acquisition/heartbeat,
and expiry timestamps. The unique singleton and transactional recovery prevent
concurrent inventory-wide sweeps; ownership-checked heartbeats keep live sweeps
current. Every evidence/completion transaction locks and revalidates the lease,
so recovery cannot replace ownership between validation and commit. A worker
that loses ownership stops. Release removes only the matching run lease.
The worker is hosted by `TaskRunner`, not a separate automation control plane.

`device_locks` permits nullable `execution_id` and `task_id` plus an optional
`collection_run_id` for collection-owned read locks. Write executions still
supply their execution/task IDs. A collection lock never impersonates an
execution or steals a valid write lock. Collection and write locks are renewed
after bounded connection/driver operations; failed renewal fences the former
owner. Expiry remains the crash-recovery path, and startup finalizes abandoned
runs/stages rather than claiming unknown outcomes.

# 38. Future Tables

Runbooks (implemented in v0.3):

```text
runbooks            # name, description, target_selector JSONB, created_by
runbook_actions     # sequence, capability_name, parameters_json (may hold {{vars}})
```

Launching a runbook instantiates a Task with `source="runbook"`; the audit
record links `runbook_id` (ADR-0006: runbooks create tasks, never a second
execution engine).

Policies (implemented in v0.4):

```text
policies      # target_selector, condition_json (read cap), remediation_json (write cap)
policy_runs   # evaluation history; links remediation task_id
findings      # OPEN/RESOLVED per resource with first/last seen + evidence detail
```

Policy evaluation runs after collection sweeps (or manually). Remediation
creates normal approval-gated tasks (one per affected device) with
`source="policy"`; no remediation task is created while a previous one for
the policy is non-terminal.

When topology arrives:

```text
topology_nodes
topology_edges
neighbor_observations
```

---

# 39. Example Task Persistence

User:

```text
Shutdown Gi1/0/15 on SW-HQ-01.
```

Stored roughly as:

```text
tasks
  task_100

task_targets
  task_100 → dev_10

task_actions
  task_100 → interface.shutdown {Gi1/0/15}

change_plans
  plan_100 v1

change_items
  Gi1/0/15 up → down

approvals
  plan_100 v1 approved by usr_2

executions
  exec_100 attempt 1

execution_steps
  precheck
  execution
  verify

snapshots
  pre-change interface state
  post-change interface state

audit_events
  task.created
  task.plan_created
  task.approved
  execution.started
  execution.completed
```

---

# 40. UI Relationship

The UI mockups under:

```text
.\designs\mockups
```

map to the data model as follows:

| UI | Main entities |
|---|---|
| Chat | chat_sessions, chat_messages, tasks |
| Devices | devices, tags, credential_profiles metadata |
| Approval | tasks, change_plans, change_items, approvals |
| Execution | executions, execution_steps |
| Completed | task_results, executions, snapshots |
| History | audit_events |

The frontend should not invent independent client-side task state inconsistent with the database.

---

# 41. Data Model Acceptance Criteria

```text
[ ] Device inventory supports tags/site/role
[ ] Secrets are not plaintext
[ ] Task preserves original prompt and intent
[ ] Resolved target list is persisted
[ ] Write plans are versioned
[ ] Approval references exact version
[ ] Execution attempts are separate from tasks
[ ] Per-device/per-change results are stored
[ ] Pre/post snapshots can be recorded
[ ] Device locks are transactional
[ ] Audit history is queryable
[ ] Timestamps use UTC
[ ] Migrations exist for every schema change
```
