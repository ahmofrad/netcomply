# Netcomply Task Lifecycle

## 1. Purpose

A Task is the primary unit of work in Netcomply.

A Task may be:

- a one-time read,
- a one-time analysis,
- a change request,
- a verification operation.

Tasks are intentionally independent from Policies and scheduling.

A user can run a Task once and never save it.

Future Runbooks and Policies should reuse the Task engine rather than introduce separate execution paths.

---

## 2. Task Classes

### 2.1 OBSERVE

Reads network state.

Examples:

```text
Show interfaces that are down.
Show switch software versions.
Find interfaces with CRC errors.
```

Default approval:

```text
Not required
```

unless a capability has unusual risk.

---

### 2.2 PLAN

Calculates a potential change without applying it.

Examples:

```text
Show what would change if VLAN 200 were removed.
Show the ports that would be shutdown by this condition.
```

Approval:

Not required because no network mutation occurs.

---

### 2.3 CHANGE

Modifies network state.

Examples:

```text
Shutdown Gi1/0/15.
Set these interface descriptions.
Create VLAN 200.
```

v0.1 approval:

```text
Always required
```

---

### 2.4 VERIFY

Confirms a known condition.

Examples:

```text
Verify all approved ports are administratively down.
Check whether every switch uses the expected NTP server.
```

Usually read-only.

---

## 3. Primary State Machine

The canonical task status enum is defined in `STATES.md` §3. The canonical change-item status enum is defined in `STATES.md` §8.

Typical task progression:

```text
CREATED
   ↓
INTERPRETING
   ↓
RESOLVING_TARGETS
   ↓
PLANNING
   ↓
READY
```

Read tasks:

```text
READY
  ↓
EXECUTING
  ↓
VERIFYING (optional)
  ↓
SUCCESS / PARTIAL / FAILED
```

Write tasks:

```text
READY
  ↓
AWAITING_APPROVAL
  ↓
APPROVED
  ↓
PRECHECK
  ↓
EXECUTING
  ↓
VERIFYING
  ↓
SUCCESS / PARTIAL / FAILED
```

### 3a. Outbound MCP read path (implemented)

An external MCP invocation is an ordinary OBSERVE task with exactly one
`external.mcp.invoke` action and exactly one remote tool call. Explicit API
invocation still creates the concrete versioned intent during `INTERPRETING`;
it does not add a separate lifecycle. The normal progression is:

```text
CREATED
→ INTERPRETING
→ RESOLVING_TARGETS
→ PLANNING
→ READY
→ EXECUTING
→ SUCCESS / FAILED
```

`PLANNING` persists exactly one read `TaskAction` and one non-device
`TaskTarget`, not a `ChangePlan`. `device_id` is NULL and selector metadata
identifies the MCP registry server UUID/name, `target_type: "mcp_server"`, and
tool name. The task creates no device plan/execution/approval/rollback, takes no
device lock, opens no driver, and does not enter the agent follow-up loop.
Before submission and again before the single call, the backend verifies the
enabled server, exact allowlist membership, pinned descriptor hash, and tool
arguments. It persists one `mcp_observation` result with null `device_id` and
`SUCCESS` or `FAILED`; mixed `PARTIAL` is not applicable to one target/call.
Remote text is untrusted evidence, never new task instructions. Full
capability/runtime details are in CAPABILITIES.md §7a and SECURITY.md §15b.

Optional terminal/side states (full definitions in STATES.md §3):

```text
REJECTED
CANCELLED
EXPIRED
BLOCKED
UNSUPPORTED
ROLLED_BACK
ROLLBACK_FAILED
```

### 3b. NetBox inventory import path (implemented)

The deterministic NetBox import (`netbox.inventory_import` and
`netbox.inventory_import_confirm`, CAPABILITIES.md §7b) is an OBSERVE task with
exactly one action and one non-device target
(`target_type: "netbox_inventory_import"`). It is queued directly by the
backend from the explicit chat commands or the dedicated API endpoints, so it
starts at `INTERPRETING` with its intent already fixed and never passes through
the AI interpreter. It follows the read progression:

```text
INTERPRETING
→ RESOLVING_TARGETS
→ PLANNING
→ READY
→ EXECUTING
→ SUCCESS / PARTIAL / FAILED
```

It creates no ChangePlan, change Execution, approval, pre-check, verification,
device lock, or rollback, opens no driver, and does not enter the agent
follow-up loop. Execution re-loads the requester and re-checks `device.create`,
`mcp.invoke`, and `mcp.use` before any NetBox read or inventory write; a
disabled or unauthorised account fails the task.

The preview task persists one `netbox_import` result with null `device_id` and
a server-generated `preview_id`. The confirm task references that preview and
persists created and skipped rows separately. Outcome mapping:

| Outcome | Task status |
|---|---|
| Preview produced, or every `new` candidate created with no skips | `SUCCESS` |
| Rows both created and skipped because a collision appeared after the preview | `PARTIAL` |
| Preview or confirm rejected (unreachable or failed NetBox read, missing tool, more than 100 candidates, unknown or expired or consumed preview, permission lost), or an individual create raised | `FAILED` |

Each created device commits on its own. A `FAILED` confirm therefore does not
undo rows already created before the failure; the created rows remain in
inventory, the preview stays consumed, and a new preview is required to retry.

---

## 4. State Definitions

Semantics for the major states are below. The authoritative enum (including `BLOCKED`, `UNSUPPORTED`, and `ROLLBACK_FAILED`) is `STATES.md` §3.

### CREATED

Task record exists.

Required metadata:

```text
task_id
requester
created_at
original_prompt
source
```

No interpretation is assumed yet.

---

### INTERPRETING

Natural-language request is being translated into structured intent.

Possible output:

```json
{
  "operation": "observe",
  "targets": {
    "tags": ["hq", "access"]
  },
  "actions": [
    {
      "capability": "interface.list",
      "parameters": {
        "oper_status": "down"
      }
    }
  ]
}
```

Failure examples:

```text
AI_PROVIDER_ERROR
INTENT_SCHEMA_INVALID
UNSUPPORTED_REQUEST
```

---

### RESOLVING_TARGETS

Abstract target selectors are resolved to concrete inventory records.

Input:

```text
all HQ access switches
```

Output:

```text
dev-001
dev-002
dev-003
```

The exact resolved target list is stored so later execution is auditable.

---

### PLANNING

Netcomply obtains current state if necessary and creates an execution plan.

For writes, plan items should include:

```text
device
resource
current state
proposed state
reason
risk
preconditions
verification
rollback metadata
```

---

### READY

The task is fully prepared.

Read-only tasks can proceed to execution.

Write tasks proceed to approval.

---

### AWAITING_APPROVAL

A write plan exists but cannot execute yet.

The UI should show the approval experience defined by the prototype in:

```text
.\designs\mockups
```

The user should see:

- task request,
- affected devices,
- affected resources,
- current state,
- proposed state,
- reason,
- risk,
- warnings,
- excluded/skipped resources,
- the plan version being approved,
- plan expiry time.

---

### APPROVED

An authorized user approved the plan.

Approval record should include:

```text
approver_id
approved_at
plan_version
optional_comment
```

Execution must use the approved plan version.

If a plan is regenerated, previous approval is invalidated.

---

### PRECHECK

Immediately before write execution, Netcomply re-checks relevant device state.

Purpose:

- detect stale plans,
- verify target still exists,
- verify safety assumptions,
- verify credentials/connectivity,
- verify lock availability.

If assumptions changed, Netcomply may:

```text
skip item
fail item
invalidate task for replan
```

depending on capability semantics.

---

### EXECUTING

The task is actively interacting with devices.

Per-device/per-item execution steps should be stored separately.

Example:

```text
execution_id
device_id
change_item_id
started_at
finished_at
status
```

---

### VERIFYING

Netcomply checks whether the desired result occurred.

Example:

```text
Requested:
interface.shutdown

Verify:
admin_status == down
```

A command returning success but verification failing must not be reported as success.

---

### SUCCESS

All required operations completed successfully or returned a valid no-change state.

---

### PARTIAL

Some target items succeeded while others failed/skipped.

Example:

```text
12 changes
10 success
1 failed
1 skipped stale
```

Task:

```text
PARTIAL
```

---

### FAILED

No acceptable completion condition was reached.

Failure must expose structured reason.

---

### REJECTED

An approver explicitly rejected the task.

No execution may occur afterward unless a new task or plan is created.

---

### CANCELLED

User or administrator cancelled the task before completion.

Cancellation should be best-effort once device commands are in flight.

Do not claim cancellation of an operation already completed on a device.

---

### EXPIRED

A plan became too old to execute safely.

Expiration is especially important for write tasks.

Example:

```text
plan created 24 hours ago
network state likely changed
```

Require replan instead of execution.

---

### ROLLED_BACK

A failed operation triggered a successful rollback.

This state should retain the original failure information.

---

## 5. Task Status vs Item Status

A Task may contain many targets.

Each item should have its own status.

Example:

```text
Task T-1007: PARTIAL

SW-HQ-01 Gi1/0/15: SUCCESS
SW-HQ-01 Gi1/0/23: SUCCESS
SW-HQ-02 Gi1/0/7: FAILED
SW-BR-01 Gi1/0/12: SKIPPED
```

This is critical for useful reporting and retries.

---

## 6. Change Plan Versioning

Every write task should have a plan version.

Example:

```text
plan_version = 3
```

Approval references that exact version.

If the plan changes:

```text
plan_version = 4
```

approval for version 3 no longer authorizes execution.

---

## 7. Plan Expiration

Recommended configurable value:

```text
write_plan_ttl
```

Example:

```text
30 minutes
```

Different capabilities may allow different TTLs.

Even within the TTL, PRECHECK still occurs.

---

## 8. Task Retries

Retry behavior should distinguish:

### Safe transport retry

Example:

```text
SSH connection timed out before any command was sent.
```

May be retried automatically within configured limits.

### Unsafe mutation retry

Example:

```text
connection dropped after configuration command may have executed.
```

Do not blindly retry.

First inspect state.

If the requested desired state already exists:

```text
SUCCESS / NO_CHANGE
```

If uncertain:

```text
REQUIRES_RECONCILIATION
```

---

## 9. Device Locks

Write task execution obtains a device lock.

Example:

```text
dev-001 locked by execution ex-1009
```

If another write execution targets the same device:

```text
WAITING_FOR_LOCK
```

or fail based on policy.

Lock ordering should be deterministic when acquiring multiple devices to reduce deadlock risk.

---

## 10. Cancellation

Cancellation behavior:

### Before execution

Safe to cancel. The task transitions to `CANCELLED`.

### During execution

Cancellation is a **request flag**, not an immediate state:

- The API sets `cancel_requested_at` on the task and returns the current state with `cancel_requested: true`.
- The runner checks the flag between device items and stops starting additional items when possible.
- Already-running device steps may complete. Netcomply must not claim cancellation of an operation already committed on a device.
- When no further device mutations will occur, the task transitions to `CANCELLED`, with completed item results preserved.

There is no `CANCEL_REQUESTED` task status; the request state is carried by the `cancel_requested_at` field (see DATA_MODEL.md §15).

---

## 11. Approval Rules

v0.1:

```text
all write tasks require approval
```

Future:

```text
low-risk automatic approval
multi-party approval
maintenance-window approval
policy-based auto-remediation
```

These future modes should extend the approval engine, not bypass it.

---

## 12. Task Timeline

Every task should expose a timeline.

Example:

```text
10:14:01 task.created
10:14:02 task.intent_interpreted
10:14:02 task.targets_resolved
10:14:05 task.plan_created
10:16:11 task.approved
10:16:12 execution.precheck_started
10:16:14 execution.started
10:16:21 execution.verification_started
10:16:24 execution.completed
```

Event type names follow the canonical list in STATES.md §15.

This maps naturally to the execution/history screens in:

```text
.\designs\mockups
```

---

## 13. Read Task Flow Example

Request:

```text
Show interfaces with CRC errors on HQ switches.
```

Lifecycle:

```text
CREATED
→ INTERPRETING
→ RESOLVING_TARGETS
→ PLANNING
→ READY
→ EXECUTING
→ SUCCESS
```

Result:

```text
5 switches scanned
216 interfaces checked
4 interfaces with CRC errors
```

---

## 14. Write Task Flow Example

Request:

```text
Shutdown Gi1/0/15 and Gi1/0/23 on SW-HQ-01.
```

Lifecycle:

```text
CREATED
→ INTERPRETING
→ RESOLVING_TARGETS
→ PLANNING
→ READY
→ AWAITING_APPROVAL
→ APPROVED
→ PRECHECK
→ EXECUTING
→ VERIFYING
→ SUCCESS
```

---

## 15. Stale-State Example

Plan:

```text
Gi1/0/15
oper_status = down
admin_status = up
```

Before execution:

```text
Gi1/0/15
oper_status = up
admin_status = up
```

Outcome (change item status, see STATES.md §8):

```text
STALE
reason = STATE_CHANGED_AFTER_PLANNING
```

If the capability semantics allow continuing without the item, the task may proceed and the item is reported as `SKIPPED` with the stale reason preserved. If the change is unsafe to evaluate independently, the task must require replanning (`REQUIRES_REPLAN`) instead of blind execution.

Netcomply should never hide this from the user.

---

## 16. Partial Failure Example

Request:

```text
Shutdown 20 unused access ports across 4 switches.
```

Outcome:

```text
17 SUCCESS
1 NO_CHANGE
1 FAILED authentication
1 SKIPPED stale state
```

Task status:

```text
PARTIAL
```

User can later choose:

```text
Retry failed items
```

A retry should create a new execution attempt linked to the original task.

---

## 17. Rollback State

Rollback should be explicit.

Flow:

```text
EXECUTING
  ↓
failure
  ↓
ROLLBACK_PENDING
  ↓
ROLLING_BACK
  ↓
ROLLED_BACK
```

If rollback fails:

```text
ROLLBACK_FAILED
```

This is a high-severity state and should be visible prominently.

---

## 18. Audit Events Per State

Each significant transition generates an audit event.

Example:

```json
{
  "event": "task.state_changed",
  "task_id": "task-1007",
  "from": "PLANNING",
  "to": "AWAITING_APPROVAL",
  "timestamp": "2026-09-23T10:14:05Z"
}
```

Specific events are preferred where useful:

```text
task.approved
execution.device_failed
verification.failed
```

---

## 19. UI Mapping

The current prototype UI under:

```text
.\designs\mockups
```

maps to lifecycle states roughly as follows:

| Screen | Main states |
|---|---|
| Chat | CREATED / INTERPRETING |
| Devices | Inventory management |
| Approval | AWAITING_APPROVAL |
| Execution | PRECHECK / EXECUTING / VERIFYING |
| Completed | SUCCESS / PARTIAL / FAILED |
| History | All audit events |

Frontend state should be driven by backend task state, not hard-coded page transitions.

---

## 20. Future Policy Integration

A Policy should not directly modify the network.

Instead:

```text
Policy evaluator
   ↓
creates Task
   ↓
Task lifecycle
```

Example:

```text
Policy:
Unused access ports must be shutdown.

Schedule:
Every 6 hours.

Evaluation:
Find violations.

Result:
Task/change plan created.

Execution mode:
approval required
```

This preserves the same safety path.

---

## 21. Future Runbook Integration

A Runbook is a saved task template.

Example:

```text
Branch Switch Health Check
```

When launched:

```text
Runbook
   ↓
instantiate Task
   ↓
Task lifecycle
```

Runbooks do not create a second execution system.

---

## 22. Task Data Requirements

Recommended `tasks` fields (canonical model in DATA_MODEL.md §15):

```text
id
task_type
status
requester_id
chat_session_id
original_prompt
intent_json
created_at
updated_at
completed_at
error_code
error_message
cancel_requested_at
```

Recommended related records:

```text
task_targets
task_actions
change_plans
change_items
approvals
executions
execution_steps
task_results
audit_events
```

## 22.1 Crash reconciliation

Because v0.1 execution runs in-process (ADR-0007), backend startup must reconcile non-terminal work:

1. Executions found in `QUEUED`/`PRECHECK`/`EXECUTING`/`VERIFYING`/`ROLLING_BACK` with no live owner are treated as interrupted.
2. Their tasks are transitioned to `FAILED` (or `CANCELLED` where cancellation was requested) with error code `EXECUTION_INTERRUPTED`.
3. Any `device_locks` rows whose lease has expired are released.
4. Change items left in `EXECUTING`/`APPLIED` without verification are marked `FAILED` with a `REQUIRES_RECONCILIATION` note unless the capability can deterministically re-verify state on the next run.

The reconciliation pass must emit audit events for every transition it performs.

---

## 23. Definition of Done for Task Engine v0.1

The Task engine is complete enough for v0.1 when:

```text
[ ] Read task can be created from natural language
[ ] Targets resolve from inventory
[ ] Capability validation works
[ ] Read task executes across multiple devices
[ ] Write task generates a persisted plan
[ ] Write task cannot execute without approval
[ ] Approval references exact plan version
[ ] Fresh pre-check occurs
[ ] Device lock is acquired
[ ] Execution result is stored per target
[ ] Verification is required for writes
[ ] Partial failure is represented correctly
[ ] Audit timeline is complete
[ ] UI can render every supported terminal state
```
