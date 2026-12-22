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
 ├──> Site (nullable FK; sites are first-class objects)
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
role            predefined vocabulary (see §9.2); NULL allowed
site_id         nullable FK → sites.id (§9.2); NULL = unassigned
location
vdom            nullable default Virtual Domain (multi-VDOM FortiGate)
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
site_id
role
enabled
```

Uniqueness (v0.1):

- `hostname` is unique, case-insensitive;
- `management_ip` is unique.

This is a deliberate v0.1 constraint (PRD §11.1): natural-language targets such as "SW-HQ-01" must resolve to exactly one device. A future multi-tenant or overlapping-address-space deployment may relax `management_ip` uniqueness, but relaxing `hostname` requires revisiting target-resolution semantics first.

`protected` marks a device whose interfaces must not be modified by v0.1 write capabilities; `protected_reason` records why (e.g. "uplink to core"). Protected devices cause affected change items to be `BLOCKED` (STATES.md §8).

### Device deletion (v0.10, guarded hard delete — PRD DEV-003a)

`DELETE /api/v1/devices/{id}` removes the row only when the device is
**history-free** and **disabled**:

| Referencing table | FK behavior | Effect of guarded delete |
|---|---|---|
| `task_targets` | **RESTRICT** | blocks deletion — any task that ever named the device pins it |
| `change_items` | **RESTRICT** | blocks deletion — any plan item referencing the device pins it |
| `device_host_keys`, `device_tags`, `device_locks`, `device_collection_states`, `snapshots`, `findings`, `interface_state_current`, `interface_state_history` | CASCADE | removed with the device (device-scoped evidence) |
| `task_results`, `execution_steps` | SET NULL | historical rows survive with `device_id = NULL` |
| `audit_events.device_id` | plain column | survives; deletion emits `device.deleted` with hostname/IP |

The guard is application-enforced (`DeviceHasHistoryError`, 409
`DEVICE_HAS_HISTORY`) before the DELETE reaches the FK layer, so the failure
mode is a clear message rather than a database error. History is never erased
to make deletion convenient; devices with history are disabled instead.

## 9.1 `sites`

Purpose:

Sites are first-class objects (v0.10, migration `0012_sites_and_roles`), replacing the
legacy free-text `devices.site` string. Each site can carry a description and is
managed through `/api/v1/sites` (CRUD). Device creation/edition references a site by
name (`{"name": "HQ", "create": false|true}`); the backend resolves it to a row.

Fields:

```text
id
name           unique
description    nullable
created_at
updated_at
```

- `devices.site_id` is `nullable FK → sites.id ON DELETE SET NULL`: deleting a site
  never deletes devices; it only unassigns them.
- Legacy backfill: one site row per distinct legacy string; devices were repointed
  by case-insensitive name match.
- Audit events: `site.created`, `site.updated`, `site.deleted` (inline provisioning
  during device create carries `provisioned_inline: true`).

## 9.2 Device roles (predefined vocabulary)

`devices.role` is constrained to a predefined enum (STATES.md §4a, migrations
`0012` through `0028` CHECK constraint; NULL allowed — role is optional):

```text
core
distribution
access
edge
firewall
wireless_controller
load_balancer
storage
server
camera
nvr
out_of_band
```

- The API validates and normalizes roles at the boundary (`DeviceCreate` /
  `DeviceUpdate`); unknown roles are rejected with the allowed list in the message.
- `core` (and `protected` devices) escalate risk classification in
  `backend/app/safety/risk.py`.
- Natural-language `device_filters.role` matches this vocabulary (case-insensitive).

## 9.3 `device_host_keys`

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
parent_task_id nullable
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
device_id nullable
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

Migration `0013_outbound_mcp` makes `device_id` nullable solely for an
explicitly resolved outbound MCP target. Such a row still references a task,
but never impersonates a `Device`. Its `selector_metadata` is:

```json
{
  "target_type": "mcp_server",
  "server_id": "registry-uuid",
  "server_name": "netbox",
  "tool": "get_device"
}
```

The UUID comes from the `mcp_servers` registry row and is backend-resolved;
`selector_metadata.server_id` stores identity rather than a registry foreign
key. Disabling does not remove history, and matching history blocks deletion. External tasks have exactly one target and one read action.
Device tasks remain bound to concrete device UUIDs.

---

# 16a. `mcp_servers` (migration 0013)

Purpose:

Administrator-governed outbound Streamable HTTP MCP registrations. This is
independent of the optional inbound Netcomply `/mcp` adapter.

Fields:

```text
id                  UUID PK
name                String(64), unique, immutable via the update API
url                 String(512), validated HTTPS outside development
enabled             Boolean, default true
verify_tls          Boolean, default true
encrypted_token     Text nullable, application-encrypted optional Bearer token
allowed_tools_json  JSONB, exact tool-name list; empty permits none
created_at          timestamptz, server default now()
updated_at          timestamptz, server default now()
```

The token is write-only; serialization exposes only `has_token`. Encryption key
material remains outside this table/database, following the secret rules in
SECURITY.md §15b. Cached descriptors are not persisted as authority or mutable
registry records: discovery calculates a SHA-256 pin over the exact remote name,
description, and input schema; each task stores the server UUID/hash and
revalidates it against live discovery before invocation. The allowlist is not a
protocol read-only assertion.

A server with any `task_targets.selector_metadata` row containing
`target_type="mcp_server"` and its UUID cannot be deleted
(`MCP_SERVER_HAS_HISTORY`); disable it to preserve identity/audit history.
Downgrading migration `0013` also refuses to proceed while any null-device
external task target exists. These rows are not device locks, plans,
executions, or approvals.

# 16b. MCP access groups and preferences (migration 0014)

`mcp_groups` contains locally administered MCP access groups, with a unique
name and optional description. `mcp_group_members` associates group and User
UUIDs; `mcp_server_group_grants` associates server and group UUIDs. These are
access scopes only: the user's role must still contain `mcp.invoke` to execute a
tool. The built-in `everyone` group is created by the migration, backfilled with
every existing User, and granted every existing `mcp_servers` row to preserve
prior access. New local and LDAP-provisioned users join it; new servers have no
grants until an administrator assigns them. It cannot be renamed, have manual
membership replacement, or be deleted.

`mcp_user_preferences` is the `(user_id, server_id)` unique preference row.
`enabled=false` omits that server's tools only for that user's Chat catalog and
rejects that user's direct/queued invocations. It never disables the global
server, changes a group grant, or affects another user. Group revocation is
checked when resolving an alias, queueing a task, and immediately before its one
external call. A transaction-scoped PostgreSQL advisory lock keyed by server UUID
serializes external-target creation with registry deletion. The history check,
re-read, and delete are enclosed by that lock; external discovery occurs before
target creation acquires it. Deleting a group cascades its grants; deleting a
server/user cascades memberships/preferences without deleting task/audit history.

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

For an outbound MCP task, `result_type` is `mcp_observation`, `device_id` and
`action_id` are null, and exactly one row records `SUCCESS` or `FAILED` for the
single target/call. `result_json` identifies the server/tool and contains only
remote text and structured JSON after redaction, depth/collection/string limits,
and an approximately 64 KiB UTF-8 text budget. It also carries truncation
metadata; non-text media/resources are not persisted. Safe Netcomply error codes
and messages are retained for failures rather than raw upstream exceptions.
The observation is untrusted evidence, not task instructions or device output.
See SECURITY.md §15b for its trust boundary.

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

Large configuration snapshots may be stored externally. MikroTik RouterOS
collection stores one redacted `/export` snapshot per sweep
(`snapshot_type=CONFIG_BACKUP`, `resource_type=device`) with a content hash and
a `drift` summary; `config.drift` compares the two latest stored snapshots.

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

# 29. Capability registry and `capability_metadata_overrides`

Executable capability definitions remain application code: name, version,
operation type, access, permission, parameter schema, approval policy, and
supported platforms are not database-controlled. Unknown operations cannot be
introduced through an override.

Migration `0015_capability_metadata` adds a sparse metadata override table:

```text
id                  UUID PK
capability_name     unique, a name already present in the code registry
description         text, 1–500 characters at the API boundary
risk                LOW | MEDIUM | HIGH | CRITICAL
updated_at          timestamp used for optimistic concurrency
updated_by          nullable users FK, SET NULL
```

Administrators with `capability.manage` can edit description and base-risk
metadata for new plans. Effective risk still passes deterministic topology,
protected-device, and capability-specific safety floors. Existing task actions,
plan items, approvals, and execution history retain their persisted values.
The code registry's descriptions continue to supply AI prompts; custom display
text never becomes an AI instruction.

Saving the exact code defaults deletes that capability's override. The global
restore action deletes all override rows, leaving no stale customized markers.
Edits serialize against global restore through a transaction-scoped PostgreSQL
advisory lock and reject stale `updated_at` tokens. No device or execution lock
is shared with this metadata-only policy.

---

# 29a. `netbox_import_previews` (migration 0016)

Owner-bound, single-use previews for the deterministic NetBox inventory import
(CAPABILITIES.md §7b). A preview is short-lived working state, not task evidence:
the immutable record of what was previewed or imported stays in `task_results`.

Migration `0016_netbox_inventory_import`:

```text
id                  UUID PK, server-generated
owner_user_id       UUID FK → users.id, ON DELETE CASCADE, indexed
source_server_id    UUID FK → mcp_servers.id, ON DELETE RESTRICT
source_tool         String(128), the reviewed list tool that produced the rows
candidates_json     JSONB, classified candidates
expires_at           timestamptz, created_at + 30 minutes
consumed_at         timestamptz, nullable; set exactly once on confirmation
created_at           timestamptz
```

`candidates_json` holds every candidate (`source_id`, hostname, management IP,
classification, reason). Only `new` candidates also carry the private device
create payload used by confirmation; that payload is never returned through the
API (API.md §9.2c). Public results also omit `owner_user_id` and `consumed_at`.

Constraints and lifecycle:

- A preview is usable only by `owner_user_id`, only while `consumed_at` is NULL
  and `expires_at` is in the future. Confirmation locks the row (`FOR UPDATE`),
  then claims it with a conditional `UPDATE … WHERE consumed_at IS NULL`; the
  claim commits before any device row is created, so a replayed or concurrent
  confirmation cannot create devices twice.
- `ON DELETE CASCADE` from `users` removes a user's previews with the account.
  `ON DELETE RESTRICT` from `mcp_servers` prevents a server that still has
  preview rows from being deleted. The MCP deletion service checks both external
  task targets and preview references and returns `MCP_SERVER_HAS_HISTORY` before
  attempting the delete. Disable a server with import history instead.
- Devices created by confirmation are ordinary `devices` rows tagged
  `netbox-import`, with `credential_profile_id` NULL and `connectivity_status`
  `UNKNOWN`. They are never updates of existing rows.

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
`shutdown_block_reason` stores a platform topology/WAN block reason (for
example a RouterOS bridge member) so saved observations keep the same block
evidence as live planning. Migration `0026_iface_block_reason` adds it to both
current state and history.

## 37.2 `interface_state_history`

Append-only transition log (initial observation + every state change or
`shutdown_block_reason` change) with `detail_json` carrying the from/to pair.

## 37.3 `collection_runs`

One row per collection sweep (`trigger`: scheduled/manual) or scoped observation
(`observe_task`), with device totals — the evidence coverage record for
time-based queries. `devices_partial` counts devices with mixed stage outcomes
and is not folded into success or failure. Scoped observations do not create an
inventory-wide sweep or evaluate policies. Migration `0028_camera_monitoring`
adds nullable `filters_json` so camera/NVR sweeps can record optional
`device_types`, `role`, and `site` filters.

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

## 37.6 Camera/NVR monitoring tables (migration 0028)

`camera_observations` stores sweep evidence per camera or NVR: `device_id`,
nullable `collection_run_id`, `observed_at`, summary health fields, certificate
expiry, and JSONB `health_json`, `streams_json`, `storage_json`, `checks_json`,
and `unread_json`. Index `ix_camera_observations_device_observed` supports latest
observation reads for `camera.get_checks`.

`camera_links` stores camera-to-NVR relationships: `camera_id`, `nvr_id`,
`source`, and `created_at`, with a unique `(camera_id, nvr_id)` constraint and
an index on `nvr_id`. NetBox confirmation creates links only from explicit
reviewed fields (`nvr`, `nvr_hostname`, `custom_fields`, or an NVR parent) and
resolves them after all imported devices exist, so preview order does not
matter.

## 37.7 Camera follow-up tables and columns (migration 0029)

`camera_observations` adds `recording_json`, `channels_json`, `retention_json`,
and `changes_json`. Rows remain append-only observation history: the latest row
feeds checks and task results, while `/api/v1/cameras/devices/{id}/history`
returns recent rows with stream/storage details and detected changes.

`camera_links` adds `status` (`confirmed` default, or `proposed` from NVR
channel discovery), `channel_id`, and `evidence_json`, plus an index on
`status`. Impact queries use confirmed links only. Proposed links are confirmed
or dismissed through the camera API; orphan channels stay in the observation.

`camera_thresholds` stores per-scope check overrides keyed by unique
`scope_key` (`global`, `site:<uuid>`, or `device:<uuid>`), with nullable
`site_id`/`device_id` foreign keys and JSONB `thresholds_json`. Resolution order
is defaults -> global -> site -> device.

`camera_host_cooldowns` stores one shared authentication cooldown per lowercased
camera/NVR host: `host` primary key, `blocked_until`, `failure_count`,
`last_failure_at`, and nullable `last_device_id`. Auth failures upsert this row
and record `camera.auth_cooldown`; connections check it before opening.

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

---

# 42. Follow-up tables and indexes (migrations 0018-0019)

`0018_notifications` adds:

```text
notifications
  id          UUID PK
  user_id     UUID FK -> users.id, ON DELETE CASCADE, nullable, indexed
              (NULL = shared row visible to all approvers)
  kind        varchar(32)   approval_waiting | approval_expiring
  title       varchar(256)
  body        text, nullable
  task_id     UUID FK -> tasks.id, ON DELETE CASCADE, nullable
  created_at  timestamptz, default now()
  read_at     timestamptz, nullable
  indexes: ix_notifications_created (created_at),
           ix_notifications_user (user_id)

chat_messages.search_tsv  tsvector, maintained by trigger
  trg_chat_messages_search_tsv BEFORE INSERT OR UPDATE OF content
  uses to_tsvector('simple', content); GIN index ix_chat_messages_search
```

`0019_delivery_delegation_scale` adds:

```text
users.notify_email          boolean, default true, not null
users.notify_webhook_url    varchar(1024), nullable

approvals.delegated_from_user_id
                            UUID FK -> users.id, ON DELETE SET NULL, nullable
                            set when a delegate approves without task.approve

approval_delegations
  id           UUID PK
  delegator_id UUID FK -> users.id, ON DELETE CASCADE, not null, indexed
  delegate_id  UUID FK -> users.id, ON DELETE CASCADE, not null, indexed
  starts_at    timestamptz, not null
  ends_at      timestamptz, not null
  created_at   timestamptz, default now()
  indexes: ix_approval_delegations_delegator (delegator_id),
           ix_approval_delegations_delegate (delegate_id)

composite list indexes:
  ix_tasks_status_created_at            tasks (status, created_at)
  ix_chat_messages_session_created      chat_messages (session_id, created_at)
  ix_notifications_user_created         notifications (user_id, created_at)
  ix_audit_events_task_created_at       audit_events (task_id, created_at)
```

Delegations do not grant permissions outside their active window. The delegate
acts only while `starts_at <= now < ends_at` and the delegator still holds
`task.approve`.


---

# 43. Delivery queue and metric snapshots (migration 0020)

`0020_delivery_retry_metrics` adds:

```text
notification_deliveries
  id               UUID PK
  channel          varchar(16)   email | webhook
  destination      varchar(1024) email address or webhook URL
  payload_json     jsonb         email {subject, body} or webhook JSON
  status           varchar(16)   PENDING | SENT | FAILED (default PENDING)
  attempts         integer       attempts made so far (default 0)
  max_attempts     integer       retry limit captured at enqueue (default 5)
  last_error       varchar(512)  redacted last error, nullable
  next_attempt_at  timestamptz   when the next attempt is due
  created_at       timestamptz, default now()
  sent_at          timestamptz, nullable
  index: ix_notification_deliveries_due (status, next_attempt_at)

metric_snapshots
  name       varchar(128) PK
  value      double precision
  updated_at timestamptz, default now()
```

Delivery rows are created in the same transaction as the notification. A
worker loop sends due rows with a growing delay (base 60 s, doubled, capped
at 1 hour) until they succeed or reach `max_attempts`. Metrics counters are
saved to `metric_snapshots` every `NETCOMPLY_METRICS_PERSIST_INTERVAL_SECONDS`
and on shutdown, then restored at startup.

Audit retention (`NETCOMPLY_AUDIT_RETENTION_DAYS`, default 365, 0 = keep)
deletes older `audit_events` rows in a scheduled job and logs the count.

---

# 44. Knowledge Base & RAG Index (migration 0023)

`0023_knowledge_base` adds:

```text
knowledge_documents
  id                  UUID PK
  title               varchar(255)  unique (case-insensitive via service)
  source_type         varchar(32)   diagram | sop | ip_plan | vendor_note (indexed)
  tags_json           jsonb         normalized lowercase tags list
  content             text          raw markdown or plain-text document body
  created_by_user_id  UUID FK -> users.id, ON DELETE SET NULL, nullable
  created_at / updated_at

knowledge_chunks
  id                  UUID PK
  document_id         UUID FK -> knowledge_documents.id, ON DELETE CASCADE
  chunk_index         integer
  content             text          bounded chunk (~900 chars)
  token_estimate      integer
  embedding_json      jsonb         optional dense embedding vector
  unique (document_id, chunk_index)
  GIN index (PostgreSQL): ix_knowledge_chunks_tsv USING gin (to_tsvector('english', content))
```
