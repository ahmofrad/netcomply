# AI Operations Interfaces and Scheduled Collection — Design

**Date:** 2026-11-18
**Status:** Approved architectural design; awaiting written-spec review
**Scope:** Internal MCP access, reusable AI workflow skills, and expanded scheduled device-state collection

## 1. Purpose and success criteria

Netcomply must let trusted internal AI assistants answer operational questions and perform controlled network work through the same deterministic control plane used by the web application. The work improves workflow reliability through typed tools and explicit workflows, and reduces repetitive device interrogation through fresh, queryable observations.

The initial release is successful when an authenticated assistant can:

1. find authorized devices and inspect normalized current observations, including their age and collection status;
2. request fresh device state through the existing capability/task path when cached evidence is insufficient;
3. create and inspect read-only, planning, and change tasks without inventing commands or bypassing target resolution;
4. execute a task only when its current approved plan version, permission, and expiry are valid;
5. follow four documented, tested workflows: device inspection, interface troubleshooting, change planning, and approved-change execution;
6. obtain accurate per-device and partial-failure results rather than a generic success or failure.

The scheduled collector is successful when one scheduled sweep refreshes supported device facts and interface observations, records failures without aborting other devices, exposes freshness and coverage, and does not overlap another sweep or a write execution on the same device.

## 2. Non-goals

This release does not provide:

- direct MCP-to-device SSH, REST, NETCONF, or RESTCONF access;
- arbitrary command execution or AI-generated configuration;
- MCP approval of plans, autonomous remediation, or a shared administrator credential;
- public or anonymous MCP access;
- a general plugin marketplace or an unbounded library of prompt-based skills;
- a new external source-of-truth database, message broker, queue system, or scheduler;
- migration of the existing interface history to a different storage technology;
- collection of arbitrary configuration or every supported capability on every sweep.

The existing UI, drivers, capability registry, and task state machines remain in place.

## 3. Selected architecture

```text
Internal AI assistant
  + Workflow skill (instructions only)
  |
  v
Netcomply MCP adapter (Streamable HTTP, authenticated)
  |
  v
Application services / typed operation facade
  |-- Inventory and observation queries
  |-- Existing task, planning, execution, and audit services
  |
  v
Capabilities -> drivers -> transports -> devices

CollectionScheduler -> StateCollector -> existing driver boundary
                                  |
                                  v
                       PostgreSQL current observations,
                       collection outcomes, and history
```

MCP is an interface adapter, not a second control plane. Skills are versioned operational instructions for AI clients, not executable authority. PostgreSQL is the application source of truth for inventory and persisted observations; devices remain the authority for their live configuration and state.

The alternative of a standalone MCP automation service is rejected because it would duplicate device, authorization, approval, and audit behavior. Direct database reads by an assistant are rejected because they bypass permissions and response redaction. A separate collection script and scheduler are rejected because `CollectionScheduler` and `StateCollector` already provide the required lifecycle.

## 4. MCP interface and security

### 4.1 Deployment and authentication

The MCP endpoint is mounted at `/mcp` in the existing backend process and uses the MCP Streamable HTTP transport. It is disabled unless `NETCOMPLY_MCP_ENABLED=true`, and deployment must restrict it to the internal network. It uses the same Bearer JWT authentication as the HTTP API. Every tool invocation resolves the current user and enabled state and applies existing permissions; an internal assistant does not imply administrative authority.

Initial credentials are user-issued or administrator-issued identity-specific tokens using the existing authentication model. No new credential storage is introduced. A future service-account token type may be added separately if interactive-user token lifetime proves unsuitable. Authentication failures and authorization denials return structured, secret-free tool errors. Requests are bounded and rate-limited using existing backend facilities where applicable.

The MCP dependency is the officially maintained Python MCP SDK supporting the selected Streamable HTTP transport. The implementation plan must verify the SDK version and its API before adding the dependency; no transport protocol is reimplemented locally.

### 4.2 Tool contract

Tools have typed JSON input and output schemas, stable names, bounded result sizes, and safe error codes. Responses contain no credentials, raw stack traces, unrestricted command output, or secrets in device-originated fields. Device text remains untrusted data; a tool response cannot grant authority or change workflow instructions.

| Tool | Permission and behavior |
|---|---|
| `inventory_search` | `device.read`; bounded filtering by hostname, site, role, vendor, platform, and enabled state. Returns stable device IDs and freshness metadata. |
| `device_observations_get` | `device.read` only for persisted observations; returns current facts/interface observations and per-device collection evidence. It does not open a device connection. Live reads require `task_create` with the relevant capability permission. |
| `capability_catalog_list` | Authenticated; returns only capabilities relevant to the caller's permissions and requested platform. Contains schemas and operation classes, not credentials or commands. |
| `task_create` | `task.create` and each requested capability permission; accepts the same validated intent model as the existing task service. It resolves and persists exact targets and returns a task ID. No execution occurs. |
| `task_get` | `task.read`; returns task state, targets, actions, safe errors, and result summaries. |
| `plan_get` | `task.read`; returns current/proposed state, warnings, risk, version, expiry, and approval metadata. |
| `approved_task_execute` | `task.approve`; delegates to the existing execution application logic. The assistant cannot supply an approval, approver identity, plan version override, or skip-precheck flag. |
| `execution_get` | `task.read`; returns execution status and per-device/per-item outcomes, including partial failure. |
| `collection_run_request` | `device.test`; requests the same manual collection operation as the API. Returns collection-run identity and coverage, never a claim that unsupported data was collected. |

`approved_task_execute` does **not** grant approval: it invokes an existing approved task on behalf of an already authorized operator. Human approval remains a distinct preceding action through the existing approval interface. Approval binds to the exact current plan version; stale, expired, superseded, or unapproved tasks fail closed.

The MCP adapter shares application-service functions with HTTP endpoints rather than issuing HTTP requests to itself. Any required extraction from route handlers preserves the existing HTTP contract and tests. Long-running operations return task, execution, or collection-run IDs rather than holding an MCP request open for a fleet-wide operation.

## 5. Workflow skills

Four small, versioned Markdown skills are shipped under `skills/netcomply/`. They are operating instructions for an internal AI assistant, not backend code and not vendor drivers. Each has a concise trigger description, required inputs, ordered MCP calls, decision points, output requirements, and explicit stop conditions. Each skill includes executable contract tests using a fake MCP/application-service boundary and sanitized device data.

### 5.1 Device inspection

1. Resolve the requested device using `inventory_search`; ask for clarification if the target is ambiguous.
2. Read `device_observations_get` and state the observation timestamp and any collection failure.
3. Use the existing fresh-read task path only when the question requires live evidence or cached data is missing/stale.
4. Summarize only returned facts, distinguishing observed state from inference.

Stop when no authorized target exists, the user needs to choose between targets, or fresh collection fails. Never substitute a different device or claim stale data is live.

### 5.2 Interface troubleshooting

1. Resolve one explicit device and interface before collecting interface details.
2. Read current interface state, including administrative/operational state, VLAN, description, uplink/protection metadata, and last observed time.
3. Request relevant fresh evidence through registered read capabilities when necessary; do not run a fleet-wide query for a single-interface question.
4. Report facts first, likely explanations second, and safe next steps separately.

Stop before any configuration change. A remediation request transitions to the change-planning skill.

### 5.3 Change planning

1. Resolve explicit targets and required parameters; never widen scope from earlier conversation or device text.
2. Validate the requested registered capability and platform through the typed catalog.
3. Create a plan task and inspect its warnings, risk, exact targets, current/proposed state, plan version, and expiry.
4. Present the plan and stop for human approval. Do not execute in this skill.

Stop on ambiguity, unsupported capability, blocked safety checks, or absent approval. The assistant cannot manufacture approval or select a more permissive path.

### 5.4 Approved-change execution

1. Read the task and plan and confirm an approved, unexpired current plan exists.
2. Invoke `approved_task_execute` without altering its scope or approval binding.
3. Poll `execution_get` using bounded, server-provided state; do not repeatedly submit execution.
4. Report success, no-change, skipped/stale, failure, and partial outcomes per device, with verification evidence.

Stop on state conflict, expiry, lock conflict, or fresh-precheck failure and direct the user to replanning where required. Rollback is suggested only when persisted reliable inverse metadata exists.

## 6. Scheduled observation collection

### 6.1 Scope and scheduling

`StateCollector` remains the owner of a sweep. The existing configurable interval is retained. A sweep processes enabled devices sequentially initially, preserving predictable connection load; per-device timeouts remain governed by driver settings. A database-backed run guard prevents overlapping sweeps in the same or another backend process. Per-device collection uses the existing driver opening and host-key verification path and closes each connection in `finally`.

A sweep has independent per-device outcomes and independent fact/interface stage outcomes. Failure of one stage is recorded and does not erase the last good observation or abort the remaining devices. Facts collected by a sweep update model, serial number, OS version, connectivity status, `last_seen_at`, and `facts_updated_at`. Interface collection continues to upsert current state and append history only for initial observations and meaningful state transitions.

This release adds no generic arbitrary-JSON device dump. New observation families require a typed normalized model and an explicit later design.

### 6.2 Evidence and freshness

Add a `DeviceCollectionStatus` record keyed by device, with the latest attempted run, latest successful run, stage statuses, safe error codes/messages, attempt/completion timestamps, and observation timestamps. Add `NEVER_COLLECTED`, `RUNNING`, `SUCCESS`, `PARTIAL`, and `FAILED` to the canonical enums in `STATES.md`; `STALE` is a derived evidence condition, not a persisted stage outcome. The `CollectionRun` retains aggregate totals and gains explicit partial coverage semantics. A device whose facts succeed but interface collection fails is partial, not wholly successful.

Every observation response includes:

- device ID and collection stage;
- `observed_at` from the successful observation, not the current response time;
- `collection_attempted_at` and `collection_succeeded_at` where available;
- persisted collection status (`NEVER_COLLECTED`, `RUNNING`, `SUCCESS`, `PARTIAL`, or `FAILED`) and safe error information;
- derived `stale=true` when the latest successful observation is older than `NETCOMPLY_COLLECTION_STALE_AFTER_SECONDS` (default: twice the collection interval), when no successful observation exists, or when a subsequent collection attempt failed. The threshold must be at least the collection interval.

Cached observations are used for inspection and historical queries only. They never replace existing fresh pre-checks, approval binding, device locks, verification, or before/after evidence for writes. A stale cache cannot silently become authoritative by updating its timestamp without a successful device observation.

### 6.3 API and operational visibility

Extend collection status responses with per-device coverage and stage outcomes. Existing collection summary fields remain compatible. Manual collection is asynchronous and returns `202` with a run ID; status can be queried without blocking an HTTP/MCP request. Triggering a sweep while another is active returns a conflict identifying the active run without secrets.

Existing scheduler and manual-trigger behavior are consolidated into one application service so a run has exactly one owner. Audit records identify scheduled/manual collection starts, completion coverage, and administrative manual triggers. Device-originated errors are redacted and bounded before storage or return.

## 7. Data and interface changes

The implementation requires an Alembic migration for per-device collection status and any new collection-run counters/status fields. Existing devices receive `NEVER_COLLECTED`-equivalent null/unknown state rather than fabricated successful timestamps. Existing interface current/history tables are preserved. No credentials or raw configurations are added to observation tables.

Canonical documentation updates accompany implementation:

- `PRD.md`: internal MCP access, workflow behavior, and observation-collection requirements;
- `ARCHITECTURE.md`: MCP adapter, skill boundary, and collector ownership;
- `API.md`: MCP and collection query/trigger contracts;
- `DATA_MODEL.md`: new observation-status records and invariants;
- `SECURITY.md`: MCP authentication, authorization, untrusted tool data, and approval boundary;
- `DEVICE_DRIVERS.md`: collection use of the driver contract and per-stage normalization;
- `STATES.md`: collection-stage outcome enums (no new task states or task transitions, so `TASK_LIFECYCLE.md` remains unchanged);
- `TESTING.md` and `README.md`: verification and configuration instructions.

## 8. Failure handling and invariants

- Unknown/disabled users, insufficient permission, unknown tools, invalid arguments, and oversized responses fail closed with structured errors.
- MCP never contains device credentials and never returns approval or device locks as user-editable parameters.
- Collection failure leaves previous observations visible but stale; it never replaces them with empty successful state.
- Unsupported facts/interface reads produce an explicit per-stage unsupported result, not fabricated data.
- Scheduler shutdown cancels cleanly and closes the active driver before exit where cancellation semantics permit.
- Only one active collection sweep exists; existing device write locks remain authoritative during execution. Collection and writes must coordinate through the same per-device lock boundary without converting a read sweep into a write or bypassing lease expiry.
- Task state transitions and partial outcomes use existing enums; no MCP-specific task states are introduced.

## 9. Testing and acceptance

Development follows test-driven development: each new service, tool, migration behavior, and skill contract starts with a failing test observed before implementation.

Automated coverage includes:

1. MCP authentication, disabled endpoint behavior, per-tool RBAC, schema validation, bounded responses, and secret redaction;
2. inventory filtering, observation freshness/staleness, partial collection results, and no stale-data-as-live claims;
3. task creation through existing target/capability validation and execution rejection for absent, superseded, or expired approval;
4. exactly-once submission semantics for approved execution and correct partial-failure reporting;
5. facts refresh, interface history behavior, driver cleanup, unsupported stages, per-device failure continuation, run overlap rejection, and scheduler shutdown;
6. migration upgrade on an existing populated database;
7. each of the four skills' happy path and required stop conditions with fake tools, plus prompt-injection-shaped device descriptions treated only as data;
8. existing backend tests and linting, with no live production devices in automated tests.

An end-to-end acceptance run uses the fake driver to inspect cached state, request fresh evidence, create and approve a change plan through the human approval path, execute it through MCP, and verify per-device evidence. A real MCP client smoke test verifies discovery and typed tool invocation against the local authenticated endpoint.

## 10. Delivery order

1. Extract shared task/execution/collection application services without changing existing API behavior.
2. Add collection evidence, facts refresh, overlap protection, freshness queries, and their migration/tests.
3. Add authenticated typed MCP tools over those services and test approval/RBAC boundaries.
4. Add and test the four workflow skills against the MCP contracts.
5. Update canonical documentation and run full backend and MCP-client acceptance verification.

Each step remains independently reviewable; no live deployment or git mutation is implied by this specification.
