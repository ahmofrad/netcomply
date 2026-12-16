# Netcomply Architecture

## 1. Purpose

This document defines the system architecture for Netcomply.

It exists to prevent accidental erosion of the platform's most important boundary:

> **The AI layer interprets user intent. The Netcomply control plane decides what is valid and how network operations are executed.**

The architecture must support safe one-time operations first, then evolve toward reusable runbooks, persistent compliance policies, scheduled evaluation, multi-vendor support, topology awareness, and controlled remediation.

---

## 2. Architectural Goals

Netcomply should be:

- safe enough to operate against production infrastructure,
- transparent enough for network engineers to trust,
- extensible to multiple device vendors and transports,
- deterministic after intent interpretation,
- auditable,
- resilient to partial device failures,
- capable of both read-only inspection and write operations,
- useful for one-time tasks without forcing every action into a policy,
- able to scale from a single engineer to a multi-user operations platform.

---

## 3. Architectural Non-Goals for v0.1

The first release does not attempt to provide:

- multi-vendor support,
- automatic remediation,
- topology-aware impact analysis,
- scheduled policies,
- distributed execution at large scale,
- HA deployment,
- configuration compliance across every network domain,
- arbitrary configuration generation by the LLM.

The design must permit these later without requiring a rewrite.

---

## 3a. Capability metadata administration

The code-owned capability registry is executable policy. A sparse database
override layer contributes only descriptions and base-risk labels to the
Settings catalog and new planning decisions. It is resolved by the planning
service within the new plan's transaction; it does not mutate the registry,
modify persisted task/plan/approval/execution history, or supply AI instruction
text. Execution and approval gates continue to use deterministic code-defined
policy. See DATA_MODEL.md §29 and SECURITY.md §4.4a.

---

## 4. System Context

```text
                    ┌─────────────────────┐
                    │   Network Engineer  │
                    └──────────┬──────────┘
                               │
                               ▼
                    ┌─────────────────────┐
                    │      Web UI         │
                    │ Chat / Inventory /  │
                    │ Tasks / Approvals / │
                    │ History             │
                    └──────────┬──────────┘
                               │ HTTPS
                               ▼
                    ┌─────────────────────┐
                    │     Backend API     │
                    │       FastAPI       │
                    └──────────┬──────────┘
                               │
          ┌────────────────────┼─────────────────────┐
          │                    │                     │
          ▼                    ▼                     ▼
┌─────────────────┐  ┌─────────────────┐   ┌─────────────────┐
│ AI Intent Layer │  │ Control Plane   │   │ Inventory / DB  │
│                 │  │                 │   │                 │
│ NL → Intent     │  │ Planner         │   │ PostgreSQL      │
│ Explanation     │  │ Safety          │   │ Audit           │
│ Summarization   │  │ Approval        │   │ Snapshots       │
└────────┬────────┘  │ Execution       │   └─────────────────┘
         │           │ Verification    │
         └──────────►│                 │
                     └────────┬────────┘
                              │
                              ▼
                    ┌─────────────────────┐
                    │ Device Abstraction  │
                    │ Capabilities        │
                    │ Drivers             │
                    │ Transports          │
                    └──────────┬──────────┘
                               │
                      SSH / API / NETCONF
                               │
                               ▼
                    ┌─────────────────────┐
                    │  Network Devices    │
                    └─────────────────────┘
```

---

## 5. UI Architecture

The current static HTML mockups are stored under:

```text
.\designs\mockups
```

They are the current UI design source of truth.

The frontend should implement reusable components based on those screens rather than reproducing each HTML file independently.

Recommended frontend domains:

```text
frontend/
├── app/
│   ├── chat/
│   ├── devices/
│   ├── tasks/
│   ├── approvals/
│   └── history/
│
├── components/
│   ├── layout/
│   ├── device/
│   ├── task/
│   ├── approval/
│   ├── execution/
│   └── shared/
│
├── lib/
│   ├── api/
│   ├── auth/
│   └── types/
│
└── state/
```

Frontend responsibilities:

- collect user intent,
- display inventory,
- render task state,
- render structured plans,
- render approval controls,
- show progress and results,
- expose audit records.

Frontend responsibilities do **not** include:

- deciding device commands,
- deciding whether a requested operation is safe,
- storing credentials,
- applying changes directly,
- bypassing backend approval state.

---

## 6. Backend Domain Boundaries

### 6.1 API Layer

Responsibilities:

- HTTP request handling,
- authentication context,
- request validation,
- response serialization,
- calling application services.

The API layer should not contain vendor-specific network logic.

---

### 6.2 AI Intent Layer

Responsibilities:

- translate natural language into a versioned structured intent,
- summarize results,
- explain proposed changes,
- optionally help users refine ambiguous requests.

The AI layer must not:

- receive device passwords,
- open network connections,
- execute SSH,
- directly mutate network state,
- bypass capability validation,
- bypass RBAC,
- bypass approval.

The primary output is a structured object such as:

```json
{
  "intent_version": "1.0",
  "operation": "change",
  "targets": {
    "devices": ["SW-ACCESS-01"]
  },
  "actions": [
    {
      "capability": "interface.shutdown",
      "parameters": {
        "interface": "Gi1/0/15"
      }
    }
  ],
  "reason": "User asked to shut down Gi1/0/15 on SW-ACCESS-01"
}
```

The intent payload must **not** carry a model-supplied `requires_approval` field: approval requirements are backend policy derived from the resolved capabilities and operation class (ADR-0001, PRD §13 AI-006).

When a chat session references earlier results, any context sent to the AI provider is assembled by the backend as bounded, delimited, redacted structured summaries — never unbounded raw device output (PRD §13 AI-008, SECURITY.md §4.5).

---

### 6.2a Internal MCP and workflow skills

The optional Streamable HTTP MCP adapter is a second authenticated interface to
existing application services, not another control plane. It is disabled by
default and resolves a request-local `CurrentUser` on every call. Strict typed
inputs and existing RBAC protect the nine supported operations; approval remains
available only through the existing human approval interface. The adapter never
opens a driver, accepts credentials/arbitrary CLI, or issues internal HTTP
requests to itself.

The versioned skills in `skills/netcomply/` define ordered calls and stop
conditions for inspection, interface troubleshooting, planning, and execution of
an already-approved task. Their Python contracts are deterministic test
harnesses, not task executors. Read polling is bounded, execution submission is
not repeated, and terminal `PARTIAL` outcomes remain per-device evidence.

### 6.2b Outbound MCP observations

Outbound MCP is a governed client boundary, distinct from the inbound `/mcp`
adapter above. `mcp.manage` registers named Streamable HTTP endpoints and an
empty-by-default, exact-name allowlist; `mcp.read` lists/discovers and
`mcp.invoke` submits calls. HTTPS is mandatory outside development and TLS
certificate verification is independently configurable; an optional token is
write-only and encrypted at rest.

For chat, the backend supplies only enabled, allowlisted tool descriptors. An
AI-proposed `mcp:SERVER/TOOL` alias is untrusted data. Backend canonicalization
replaces it with `external.mcp.invoke` parameters containing the registry UUID,
server/tool identity, and a SHA-256 hash over name, description, and input
schema. The fixed capability is OBSERVE/read, LOW risk, `mcp.invoke`, no device
platform, and no approval or device driver. The alias is never stored as an
executable capability.

An external task uses the ordinary OBSERVE state path and one explicitly
resolved non-device `TaskTarget` (`device_id=NULL`, `target_type="mcp_server"`
selector metadata). It creates one persisted `TaskAction`, no ChangePlan or
device Execution, and the dedicated external runner branch calls one tool once
without entering the device-driver or agent-follow-up paths. Resolution and
execution re-read the remote descriptor, enforce enabled/allowlist/hash, and
validate arguments against its revalidated schema before the call. Registry
deletion is refused after associated task target history exists.

Only text and structured JSON become bounded, redacted `mcp_observation`
results. Descriptions, schemas, arguments/results, and errors are untrusted data,
not instructions or device actions. Outbound transport is Streamable HTTP only;
resource fetching, media, elicitation, OAuth, stdio/subprocess, arbitrary CLI,
and autonomous follow-up are outside the boundary. OBSERVE/read classification
is an administrative trust decision: MCP does not prove a tool is read-only.
See CAPABILITIES.md §7a, TASK_LIFECYCLE.md §3a, SECURITY.md §15b.

The deterministic NetBox inventory import (CAPABILITIES.md §7b) reuses this
client as its source but is a separate backend-owned workflow, not an
`external.mcp.invoke` task. The backend enters it only from explicit chat
commands or its two dedicated endpoints, builds the tool arguments itself, and
reads only the two reviewed NetBox tools. It runs as an OBSERVE task through the
runner's import branch, which stores an owner-bound preview and later creates
inventory rows from it; it involves no device driver, plan, approval, or device
lock and is excluded from the agent follow-up loop. The MCP client bounds each
SSE event to 2 MiB. The two inventory reads accept structured input up to
768 KiB because NetBox returns full device records; generic MCP evidence keeps
its 64 KiB persistence bound. Detail enrichment matches the returned hostname
to the requested switch before using it.

### 6.2c Observation collection

`StateCollector` owns facts/interface persistence for scheduled sweeps and
normalized scoped `OBSERVE` results. Facts and interfaces have independent
stage evidence; a failed refresh retains prior observations but marks them
stale. Scoped evidence is written only while holding collection ownership of
the device and cannot replace a stage whose attempt began later.
`ObservationService` performs bounded, redacted queries and never opens a
connection. A database-backed singleton lease owns an inventory-wide sweep and
is renewed by ownership-checked heartbeats. Current ownership is locked and
revalidated in the same transaction as every evidence/completion commit; an
expired or replaced owner cannot resume writing. The existing `TaskRunner`
hosts its dedicated worker. Collection and write device locks exclude each
other, are renewed after bounded connection/driver operations, and fence the
former owner when renewal fails. Failed/interrupted runs and
open stages are finalized at the worker boundary and startup. All cached
observations are advisory; approved writes always use their fresh pre-check.

### 6.3 Intent Validation Layer

Every AI-produced intent passes through validation.

Validation categories:

1. Schema validation.
2. Known capability validation.
3. Target syntax validation.
4. Parameter validation.
5. RBAC validation.
6. Scope validation.
7. Execution-mode validation.
8. Safety validation.

Invalid AI output is treated as untrusted input.

---

### 6.4 Inventory Service

The inventory is the authoritative source of managed devices.

Responsibilities:

- CRUD for devices,
- tags,
- sites,
- roles,
- platform metadata,
- enabled/disabled state,
- credential references,
- transport configuration,
- device lookup,
- target selection.

Device selection is resolved before execution.

Example:

```text
"all production access switches at HQ"
```

may resolve to:

```json
{
  "resolved_device_ids": [
    "dev-001",
    "dev-002",
    "dev-003"
  ]
}
```

The resulting concrete target list is stored with the task.

---

### 6.5 Capability Engine

The capability engine is a central architectural layer.

It receives a normalized operation such as:

```text
interface.shutdown
```

It determines:

- whether the capability exists,
- whether it is supported by the target platform,
- required parameters,
- whether it is read or write,
- risk classification,
- safety checks,
- approval requirements,
- pre-check behavior,
- execution behavior,
- verification logic,
- rollback options.

The AI does not decide these semantics.

---

### 6.6 Planning Service

The planner turns validated intent into an executable plan.

Inputs:

- normalized intent,
- resolved devices,
- capability metadata,
- current network state,
- user permissions.

Outputs:

- selected targets,
- proposed changes,
- reasons,
- preconditions,
- expected state,
- risk summary,
- approval requirement,
- rollback metadata.

The plan must be persisted before approval.

---

### 6.7 Safety Engine

The safety engine evaluates changes independently from the AI.

Examples of safety checks:

- interface exists,
- interface is not a known uplink,
- interface is not a port-channel member,
- interface is not a trunk if the task is restricted to access ports,
- target device is enabled,
- current state matches the plan's assumptions,
- the proposed change count does not exceed blast-radius thresholds,
- user has permission for the capability.

The safety engine may:

- allow,
- deny,
- require additional approval,
- mark individual changes as skipped,
- elevate risk.

---

### 6.8 Approval Service

Responsibilities:

- store approval requests,
- store approver identity,
- support rejection,
- prevent execution before approval,
- enforce optional separation of duties,
- expire stale plans.

v0.1 rule:

> Every write task requires explicit approval.

---

### 6.9 Execution Engine

Responsibilities:

- obtain device locks,
- re-check preconditions,
- capture pre-change state,
- call driver capability implementation,
- record per-device execution,
- handle partial failure,
- verify results,
- release locks,
- emit audit events.

The execution engine must be deterministic and must not call an LLM to determine device commands during execution.

---

### 6.10 Verification Service

Verification is not optional for write operations.

Examples:

```text
interface.shutdown
```

Expected verification:

```text
admin_status == down
```

A successful command response does not automatically mean a successful task.

---

### 6.11 Audit Service

Audit records should be append-oriented and immutable from normal application flows.

The canonical minimum audit event type list is defined in STATES.md §15. The Audit Service emits those events and may add more specific ones over time; existing event type meanings must not change.

---

## 7. Device Abstraction

Core interfaces should separate:

1. capability semantics,
2. vendor implementation,
3. transport.

Conceptual design:

```text
Capability
   ↓
Device Driver
   ↓
Transport
```

Example:

```text
interface.shutdown
   ↓
CiscoIOSDriver
   ↓
SSHTransport
```

Future:

```text
interface.shutdown
   ↓
VendorXDriver
   ↓
NETCONFTransport
```

The control plane should not need to know CLI syntax.

---

## 8. Normalized Data Model

Vendor-specific raw output must be normalized before reaching higher layers.

Example normalized interface:

```json
{
  "name": "GigabitEthernet1/0/15",
  "short_name": "Gi1/0/15",
  "description": "User Desk",
  "admin_status": "up",
  "oper_status": "down",
  "mode": "access",
  "access_vlan": 100,
  "native_vlan": null,
  "speed_mbps": 1000,
  "duplex": "full",
  "is_port_channel_member": false,
  "is_uplink": false
}
```

Higher application layers must not parse raw Cisco CLI text.

---

## 9. State and Concurrency

### 9.1 Device locking

Write operations acquire a device-scoped lock.

Read operations may usually continue while a write lock exists, unless a capability requires otherwise.

Lock metadata:

```text
device_id
task_id
execution_id
acquired_at
expires_at
```

Locks need expiration/lease behavior to recover from crashed workers.

---

### 9.2 Stale plan detection

Planning and execution are separated by time.

Therefore execution must re-check state.

Example:

```text
Plan time:
Gi1/0/15 is down.

Approval time:
10 minutes later.

Execution pre-check:
Gi1/0/15 is now connected.
```

Netcomply must skip or invalidate that change.

---

### 9.3 Idempotency

Capabilities must define how repeated execution behaves.

Example:

```text
interface.shutdown
```

If interface admin state is already down:

```text
NO_CHANGE
```

should be returned instead of treating the situation as an error.

---

## 10. Data Persistence

PostgreSQL is the authoritative source of truth for application state.

Core entities:

```text
users
roles
user_roles
devices
device_tags
credential_profiles
mcp_servers
tasks
task_targets
task_actions
task_results
change_plans
change_items
approvals
executions
execution_steps
snapshots
audit_events
chat_sessions
chat_messages
```

Future:

```text
runbooks
policies
policy_runs
schedules
findings
topology_nodes
topology_edges
```

---

## 11. Worker Architecture

v0.1 task execution runs in an **in-process asynchronous TaskRunner** inside the backend service (ADR-0007).

Rules for v0.1:

- HTTP handlers create/transition tasks and enqueue work; they never run long network operations inline.
- The TaskRunner sits behind an abstraction so a future queue/worker can replace it without API changes.
- Device write locks are DB-backed with lease/expiry; startup reconciliation cleans up interrupted executions (TASK_LIFECYCLE.md §22.1).
- Concurrency is bounded by configuration (`max_global_concurrency`, per-device serialization for writes).

Preferred future evolution:

```text
API
 ↓
Task Queue
 ↓
Execution Workers
 ↓
Network Devices
```

The application interface abstracts job dispatch so the initial implementation can later move to Redis/Celery/Dramatiq or another queue without rewriting API behavior.

---

## 12. Failure Model

Netcomply must treat network automation as a distributed operation where partial failure is normal.

Possible task outcomes (canonical enum: STATES.md §3):

```text
SUCCESS
PARTIAL
FAILED
CANCELLED
ROLLED_BACK
```

Example:

```text
100 devices targeted
97 succeeded
2 failed
1 skipped due to stale state
```

Result:

```text
PARTIAL
```

Do not collapse this into a generic failure.

---

## 13. Observability

Application observability should include:

### Logs

Structured logs with:

```text
timestamp
service
request_id
task_id
execution_id
device_id
event
severity
message
```

Passwords, tokens, private keys, and sensitive raw prompts must be redacted.

### Metrics

Implemented (v0.5): the process keeps small in-memory counters and gauges
(`app/core/metrics.py`) and renders Prometheus text at `GET /api/metrics`.

```text
netcomply_stuck_tasks_failed_total
netcomply_sweep_errors_total
netcomply_login_failures_total
netcomply_notification_delivery_failures_total
netcomply_email_deliveries_total
netcomply_webhook_deliveries_total
netcomply_worker_heartbeat_timestamp
netcomply_sweep_last_success_timestamp
netcomply_worker_queue_depth
netcomply_tasks_stuck_total
```

The stuck-task sweep logs `stuck_tasks_alert` (error level) when it fails at
least `NETCOMPLY_STUCK_TASK_ALERT_THRESHOLD` tasks in one pass. The health
endpoint `GET /api/health` includes the runner snapshot (`started`,
`worker_count`, `queue_depth`, `last_sweep_at`, `last_sweep_error`).
Counters are saved to `metric_snapshots` every
`NETCOMPLY_METRICS_PERSIST_INTERVAL_SECONDS` and at shutdown, then restored
on startup, so totals survive a restart. Burst alerts: login failures
(`alert_login_failure_burst`), repeated sweep errors (`alert_sweep_errors`),
and delivery retries that run out (`alert_notification_delivery_failed`).

External notification delivery (email SMTP, webhooks) goes through a
database queue (`notification_deliveries`) with a runner loop that retries
failures with a growing delay. Audit retention runs in its own runner loop
(default hourly). Webhook sends use a guard module (`app/core/webhook_guard.py`)
for HTTPS/public-address checks, IP pinning, and HMAC signing.

The bell gets live updates from a server-sent events endpoint that polls
the notifications table every `NETCOMPLY_NOTIFICATION_STREAM_POLL_SECONDS`
and keeps a 30 s client poll as fallback. Audit export streams rows from
the database in keyset-paged batches and writes CSV or PDF bytes as it goes.

Future counters may include:

```text
netcomply_tasks_total
netcomply_task_duration_seconds
netcomply_device_connection_failures_total
netcomply_execution_changes_total
netcomply_execution_failures_total
netcomply_approval_wait_seconds
netcomply_ai_requests_total
```

### Tracing

Future distributed tracing should correlate:

```text
web request
→ task
→ intent
→ plan
→ execution
→ device operations
```

---

## 14. Extensibility

New vendors should be added through drivers, not special cases scattered through the application.

New behaviors should be added through capabilities, not new prompt instructions alone.

New transports should implement transport interfaces.

New AI providers should implement provider interfaces.

New policy/scheduler behavior should wrap Tasks rather than bypass them.

This allows the long-term model:

```text
Policy
   ↓
creates/evaluates Task
   ↓
existing planner
   ↓
existing safety checks
   ↓
existing execution engine
```

---

## 15. Architectural Invariants

The following must remain true:

1. AI output is untrusted until validated.
2. Device credentials never need to be exposed to the LLM.
3. Write operations cannot bypass change planning.
4. Write operations cannot bypass approval in v0.1.
5. Execution always uses supported capabilities.
6. Vendor-specific logic stays in driver implementations.
7. Network state must be normalized.
8. Execution must re-check stale assumptions.
9. Every execution attempt is auditable.
10. Partial failure is a supported first-class outcome.
11. Policies and runbooks must reuse the Task execution model.
12. `.\designs\mockups` remains the frontend prototype reference until superseded by a documented design decision.
