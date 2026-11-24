# Netcomply API Specification

## 1. Purpose

This document defines the HTTP API contract for Netcomply.

The API is the trusted application boundary between the frontend and the Netcomply backend. It must expose inventory, chat, tasks, approvals, executions, and audit data without leaking device credentials or allowing the frontend to bypass authorization, planning, or safety controls.

The current frontend prototype is stored in:

```text
.\designs\mockups
```

The API should support the flows represented by those mockups:

- Chat / Home
- Devices / Inventory
- Approval / Change Plan
- Execution
- Completed Task
- History / Audit

---

## 2. API Principles

The Netcomply API follows these principles:

1. The API is resource-oriented.
2. The backend is authoritative for task state.
3. The frontend never directly calls network devices.
4. Write operations never bypass capability validation.
5. Write execution never bypasses approval in v0.1.
6. Sensitive fields are never returned to the browser.
7. Long-running work is represented as Tasks/Executions, not synchronous HTTP blocking.
8. Every mutating request is auditable.
9. Errors are structured and machine-readable.
10. API behavior should remain stable enough for the web UI and future CLI clients.

---

## 3. Base URL

Recommended development base:

```text
/api/v1
```

Examples:

```text
GET  /api/v1/devices
POST /api/v1/tasks
GET  /api/v1/tasks/{task_id}
```

Versioning is explicit so breaking API changes can be introduced later.

---

## 4. Authentication

v0.1 may support local authentication.

Future authentication providers may include:

```text
OIDC
SAML
LDAP / Active Directory
```

Recommended request model:

```http
Authorization: Bearer <token>
```

or secure session cookies if the web app uses session-based authentication.

Authentication and authorization are distinct.

Authentication answers:

```text
Who is this user?
```

Authorization answers:

```text
May this user perform this capability against these resources?
```

---

## 5. Common Response Envelope

For ordinary resource responses, the API may return the resource directly.

For list responses, use:

```json
{
  "items": [],
  "page": {
    "limit": 50,
    "offset": 0,
    "total": 0
  }
}
```

For action endpoints:

```json
{
  "status": "accepted",
  "task_id": "task_01H..."
}
```

---

## 6. Common Error Envelope

All API errors should follow a common structure:

```json
{
  "error": {
    "code": "DEVICE_AUTHENTICATION_FAILED",
    "message": "Authentication failed for the selected device.",
    "details": {
      "device_id": "dev_01H..."
    },
    "request_id": "req_01H..."
  }
}
```

Fields:

```text
code       stable machine-readable code
message    safe human-readable message
details    optional structured context
request_id correlation identifier
```

Do not return:

- passwords,
- tokens,
- private keys,
- raw stack traces,
- decrypted credentials,
- sensitive configuration excerpts.

---

## 7. Standard HTTP Status Usage

Recommended mappings:

```text
200 OK
201 Created
202 Accepted
204 No Content

400 Bad Request
401 Unauthorized
403 Forbidden
404 Not Found
409 Conflict
422 Unprocessable Entity
429 Too Many Requests

500 Internal Server Error
502 Upstream/Device Error
503 Service Unavailable
504 Timeout
```

A device failure does not always need to become an HTTP 5xx if the Task resource was created successfully. Often the API should return `202 Accepted`, then the Task reaches `FAILED` or `PARTIAL`.

---

# 8. Authentication Endpoints

## 8.1 Login

```http
POST /api/v1/auth/login
```

Request:

```json
{
  "username": "network.engineer",
  "password": "..."
}
```

Response:

```json
{
  "user": {
    "id": "usr_01H...",
    "username": "network.engineer",
    "display_name": "Network Engineer",
    "roles": ["engineer"]
  },
  "access_token": "..."
}
```

If cookie-based authentication is used, avoid returning the token in JSON.

---

## 8.2 Current User

```http
GET /api/v1/auth/me
```

Response:

```json
{
  "id": "usr_01H...",
  "username": "network.engineer",
  "display_name": "Network Engineer",
  "roles": ["engineer"],
  "permissions": [
    "device.read",
    "task.create",
    "interface.list",
    "interface.shutdown"
  ]
}
```

---

# 9. Device Inventory API

## 9.1 List Devices

```http
GET /api/v1/devices
```

Optional query parameters:

```text
vendor
platform
site
role
tag
enabled
search
limit
offset
```

Example:

```http
GET /api/v1/devices?vendor=cisco&role=access&site=hq
```

Response:

```json
{
  "items": [
    {
      "id": "dev_01H...",
      "hostname": "SW-HQ-01",
      "management_ip": "10.10.10.11",
      "vendor": "cisco",
      "platform": "iosxe",
      "model": "C9200L-48P-4G",
      "os_version": "17.x",
      "device_type": "switch",
      "role": "access",
      "site": "hq",
      "tags": ["production", "building-a"],
      "transport": "ssh",
      "enabled": true,
      "protected": false,
      "protected_reason": null,
      "last_seen_at": "2026-09-23T12:10:00Z",
      "connectivity_status": "reachable"
    }
  ],
  "page": {
    "limit": 50,
    "offset": 0,
    "total": 1
  }
}
```

Credential values must never be present.

---

## 9.2 Create Device

```http
POST /api/v1/devices
```

Request:

```json
{
  "hostname": "SW-HQ-01",
  "management_ip": "10.10.10.11",
  "vendor": "cisco",
  "platform": "iosxe",
  "device_type": "switch",
  "role": "access",
  "site": "hq",
  "tags": ["production", "building-a"],
  "transport": {
    "type": "ssh",
    "port": 22
  },
  "credential_profile_id": "cred_01H...",
  "enabled": true,
  "protected": false,
  "protected_reason": null
}
```

Response:

```json
{
  "id": "dev_01H...",
  "hostname": "SW-HQ-01",
  "management_ip": "10.10.10.11",
  "vendor": "cisco",
  "platform": "iosxe",
  "enabled": true,
  "protected": false
}
```

Authorization:

```text
device.create
```

Uniqueness violations (`hostname` case-insensitive or `management_ip`) return:

```text
409 DEVICE_ALREADY_EXISTS
```

---

## 9.3 Get Device

```http
GET /api/v1/devices/{device_id}
```

Response may include:

```text
inventory metadata
latest discovered facts
tags
connectivity state
supported capabilities
recent tasks
```

It must not include secrets.

---

## 9.4 Update Device

```http
PATCH /api/v1/devices/{device_id}
```

Only supplied fields are changed.

Example:

```json
{
  "site": "hq",
  "tags": ["production", "building-b"],
  "enabled": true
}
```

---

## 9.5 Disable Device

Prefer logical disablement over immediate deletion:

```http
POST /api/v1/devices/{device_id}/disable
```

Response:

```json
{
  "id": "dev_01H...",
  "enabled": false
}
```

Disabled devices should not be targetable for ordinary tasks.

---

## 9.6 Test Connectivity

```http
POST /api/v1/devices/{device_id}/test
```

This creates a one-time read Task.

Response:

```json
{
  "status": "accepted",
  "task_id": "task_01H..."
}
```

The frontend should poll or subscribe to task updates rather than hold the HTTP request open.

## 9.7 Host Key Management

v0.1 uses accept-new (TOFU) host key verification with persisted fingerprints (SECURITY.md §10.1, DATA_MODEL.md §9.1).

```http
GET /api/v1/devices/{device_id}/host-keys
```

Returns stored fingerprints for the device (fingerprints are not secrets; they are public-key identifiers).

```http
POST /api/v1/devices/{device_id}/host-keys/reset
```

Clears the stored fingerprint so the next connection re-enrolls. This is a privileged, audited action (`device.host_key_enrolled` on re-enrollment). Use it only after verifying the device was legitimately replaced or re-imaged.

A connection that fails due to a changed fingerprint surfaces `HOST_KEY_MISMATCH`; the UI must direct the operator to this flow rather than silently retrying.

---

# 10. Credential Profile API

## 10.1 List Credential Profiles

```http
GET /api/v1/credential-profiles
```

Response:

```json
{
  "items": [
    {
      "id": "cred_01H...",
      "name": "Cisco Production RW",
      "provider": "database_encrypted",
      "username_hint": "netauto",
      "created_at": "2026-09-20T10:00:00Z"
    }
  ]
}
```

Never expose passwords.

---

## 10.2 Create Credential Profile

```http
POST /api/v1/credential-profiles
```

Request:

```json
{
  "name": "Cisco Production RW",
  "provider": "database_encrypted",
  "secret": {
    "username": "netauto",
    "password": "..."
  }
}
```

The response must not echo the secret.

---

# 11. Chat API

## 11.1 Create Chat Session

```http
POST /api/v1/chat/sessions
```

Response:

```json
{
  "id": "chat_01H...",
  "created_at": "2026-09-23T12:00:00Z"
}
```

---

## 11.2 List Sessions

```http
GET /api/v1/chat/sessions
```

---

## 11.3 Send Chat Message

```http
POST /api/v1/chat/sessions/{session_id}/messages
```

Request:

```json
{
  "content": "Show me down access ports on HQ switches."
}
```

Recommended response:

```json
{
  "message": {
    "id": "msg_01H...",
    "role": "user",
    "content": "Show me down access ports on HQ switches."
  },
  "task": {
    "id": "task_01H...",
    "status": "INTERPRETING"
  }
}
```

The natural-language interaction should produce a Task rather than directly executing network code inside the chat handler.

---

## 11.4 Get Session Messages

```http
GET /api/v1/chat/sessions/{session_id}/messages
```

The API may include task references for assistant messages.

---

# 12. Task API

## 12.1 Create Explicit Task

```http
POST /api/v1/tasks
```

This endpoint supports programmatic creation without chat.

Example read task:

```json
{
  "type": "OBSERVE",
  "targets": {
    "device_ids": ["dev_01H..."]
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

Write task:

```json
{
  "type": "CHANGE",
  "targets": {
    "device_ids": ["dev_01H..."]
  },
  "actions": [
    {
      "capability": "interface.shutdown",
      "parameters": {
        "interface": "Gi1/0/15"
      }
    }
  ]
}
```

The backend still performs all validation and planning.

---

## 12.2 List Tasks

```http
GET /api/v1/tasks
```

Filters:

```text
status
type
requester_id
device_id
created_after
created_before
limit
offset
```

---

## 12.3 Get Task

```http
GET /api/v1/tasks/{task_id}
```

Response:

```json
{
  "id": "task_01H...",
  "type": "CHANGE",
  "status": "AWAITING_APPROVAL",
  "requester": {
    "id": "usr_01H...",
    "display_name": "Network Engineer"
  },
  "original_prompt": "Shutdown Gi1/0/15 on SW-HQ-01.",
  "intent": {
    "intent_version": "1.0",
    "operation": "change"
  },
  "created_at": "2026-09-23T12:00:00Z",
  "updated_at": "2026-09-23T12:00:05Z"
}
```

---

## 12.4 Get Task Targets

```http
GET /api/v1/tasks/{task_id}/targets
```

---

## 12.5 Get Task Results

```http
GET /api/v1/tasks/{task_id}/results
```

Read-task example:

```json
{
  "task_id": "task_01H...",
  "status": "SUCCESS",
  "summary": {
    "devices_scanned": 5,
    "interfaces_checked": 216,
    "matches": 4
  },
  "items": [
    {
      "device_id": "dev_01H...",
      "hostname": "SW-HQ-01",
      "resource": "Gi1/0/15",
      "data": {
        "admin_status": "up",
        "oper_status": "down",
        "crc_errors": 120
      }
    }
  ]
}
```

---

## 12.6 Cancel Task

```http
POST /api/v1/tasks/{task_id}/cancel
```

Cancellation is a request flag, not an immediate state (TASK_LIFECYCLE.md §10). If the task is in a pre-execution state, it transitions directly to `CANCELLED`. If execution is in flight, the response shows the current status with `cancel_requested: true`; the task becomes `CANCELLED` once no further device mutations will occur.

Response:

```json
{
  "id": "task_01H...",
  "status": "EXECUTING",
  "cancel_requested": true
}
```

or, when cancellation completes immediately:

```json
{
  "id": "task_01H...",
  "status": "CANCELLED",
  "cancel_requested": true
}
```

If not cancelable (already terminal):

```text
409 TASK_NOT_CANCELLABLE
```

---

# 13. Change Plan API

## 13.1 Get Change Plan

```http
GET /api/v1/tasks/{task_id}/plan
```

Response:

```json
{
  "id": "plan_01H...",
  "task_id": "task_01H...",
  "version": 1,
  "status": "AWAITING_APPROVAL",
  "risk": "MEDIUM",
  "expires_at": "2026-09-23T12:35:00Z",
  "summary": {
    "devices": 1,
    "changes": 2
  },
  "items": [
    {
      "id": "chg_01H...",
      "device": {
        "id": "dev_01H...",
        "hostname": "SW-HQ-01"
      },
      "resource": {
        "type": "interface",
        "id": "GigabitEthernet1/0/15"
      },
      "capability": "interface.shutdown",
      "before": {
        "admin_status": "up",
        "oper_status": "down"
      },
      "proposed": {
        "admin_status": "down"
      },
      "risk": "MEDIUM",
      "prechecks": [
        {
          "name": "interface_exists",
          "status": "PASS"
        },
        {
          "name": "not_uplink",
          "status": "PASS"
        }
      ]
    }
  ]
}
```

This structure should directly support the Approval mockup in `.\designs\mockups`.

---

# 14. Approval API

## 14.1 Approve Plan

```http
POST /api/v1/tasks/{task_id}/approve
```

Request:

```json
{
  "plan_version": 1,
  "comment": "Approved for change window."
}
```

Response:

```json
{
  "task_id": "task_01H...",
  "plan_version": 1,
  "status": "APPROVED",
  "approved_by": "usr_01H...",
  "approved_at": "2026-09-23T12:10:00Z"
}
```

Important:

If the current plan version is 2 but request approves version 1:

```text
409 PLAN_VERSION_MISMATCH
```

---

## 14.2 Reject Plan

```http
POST /api/v1/tasks/{task_id}/reject
```

Request:

```json
{
  "plan_version": 1,
  "comment": "Do not change this switch during business hours."
}
```

---

# 15. Execution API

## 15.1 Start Execution

Depending on product choice, approval may automatically enqueue execution.

If explicit start is retained:

```http
POST /api/v1/tasks/{task_id}/execute
```

Preconditions:

```text
Task is CHANGE
Plan exists
Plan version approved
Plan not expired
User authorized
```

Response:

```json
{
  "status": "accepted",
  "execution_id": "exec_01H..."
}
```

---

## 15.2 Get Execution

```http
GET /api/v1/executions/{execution_id}
```

Response:

```json
{
  "id": "exec_01H...",
  "task_id": "task_01H...",
  "status": "VERIFYING",
  "started_at": "2026-09-23T12:11:00Z",
  "progress": {
    "total": 2,
    "completed": 1,
    "failed": 0,
    "skipped": 0
  }
}
```

---

## 15.3 Get Execution Steps

```http
GET /api/v1/executions/{execution_id}/steps
```

Response:

```json
{
  "items": [
    {
      "id": "step_01H...",
      "device_id": "dev_01H...",
      "change_item_id": "chg_01H...",
      "stage": "PRECHECK",
      "status": "SUCCESS",
      "started_at": "...",
      "finished_at": "..."
    },
    {
      "id": "step_01H2...",
      "stage": "EXECUTION",
      "status": "SUCCESS"
    }
  ]
}
```

---

## 15.4 List Task Executions

```http
GET /api/v1/tasks/{task_id}/executions
```

All execution attempts for a task, latest attempt first (retry attempts have
increasing `attempt_number`).

Response:

```json
{
  "items": [
    {
      "id": "exec_01H...",
      "task_id": "task_01H...",
      "change_plan_id": "plan_01H...",
      "attempt_number": 2,
      "status": "SUCCESS",
      "started_at": "...",
      "finished_at": "..."
    }
  ]
}
```

---

# 16. History / Audit API

## 16.1 List Audit Events

```http
GET /api/v1/audit-events
```

Filters:

```text
task_id
device_id
actor_id
event_type
created_after
created_before
limit
offset
```

Response:

```json
{
  "items": [
    {
      "id": "audit_01H...",
      "event_type": "task.approved",
      "actor": {
        "id": "usr_01H...",
        "display_name": "Senior Engineer"
      },
      "task_id": "task_01H...",
      "created_at": "2026-09-23T12:10:00Z",
      "metadata": {
        "plan_version": 1
      }
    }
  ]
}
```

---

# 17. Supported Capability API

Useful for UI and future integrations:

```http
GET /api/v1/capabilities
```

Response:

```json
{
  "items": [
    {
      "name": "interface.list",
      "version": "1.0",
      "access": "read",
      "risk": "low"
    },
    {
      "name": "interface.shutdown",
      "version": "1.0",
      "access": "write",
      "risk": "medium"
    }
  ]
}
```

---

# 18. Streaming / Realtime Updates

The frontend execution screen benefits from near-real-time progress.

Options:

```text
Server-Sent Events
WebSocket
Polling
```

Recommended v0.1:

- polling if implementation speed matters,
- SSE if straightforward,
- WebSocket only if bidirectional realtime interaction is needed.

Example SSE endpoint:

```http
GET /api/v1/tasks/{task_id}/events
```

Event:

```text
event: task.execution.step
data: {"stage":"VERIFYING","device":"SW-HQ-01"}
```

The task database remains authoritative; streams are convenience delivery mechanisms.

---

# 18a. Collection and internal MCP

`POST /api/v1/collection/run` requires `device.test`, queues an inventory-wide
sweep, and returns `202` with only `id` and `status: QUEUED`. The run finishes
asynchronously. `GET /api/v1/collection/status` reports the active/last run,
including active and last-completed sweep coverage separately; scoped
`observe_task` runs never replace the fleet summary. A valid active lease returns
`COLLECTION_ALREADY_RUNNING`; an unavailable worker returns
`COLLECTION_QUEUE_UNAVAILABLE`.

With `NETCOMPLY_MCP_ENABLED=true`, Streamable HTTP MCP is mounted at `/mcp`.
It requires the same `Authorization: Bearer <JWT>` identity as HTTP and applies
RBAC on each invocation. It is not an unauthenticated or shared-admin endpoint.
The exact tool surface is:

| Tool | Required authority / purpose |
|---|---|
| `inventory_search` | `device.read`; bounded inventory filters. |
| `device_observations_get` | `device.read`; bounded cached facts/interfaces with per-stage timestamps, errors, and `stale`. Never opens a driver. |
| `capability_catalog_list` | Capabilities permitted to this identity, optionally filtered by platform; includes parameter JSON schema. |
| `task_create` | `task.create` plus every requested capability permission; explicit device UUIDs and registered actions only. |
| `task_get` | `task.read`; current task, targets, actions, and persisted results. |
| `plan_get` | `task.read`; current plan, before/proposed evidence, risk, version, expiry, approvals, and persisted rollback metadata. |
| `approved_task_execute` | `task.approve`; submits only an existing, unexpired exact-version-approved task. Does not approve. |
| `execution_get` | `task.read`; execution and per-step evidence, retaining `PARTIAL`. |
| `collection_run_request` | `device.test`; same asynchronous collection service as HTTP. Its ID is a collection-run ID, not an execution ID. |

Tool inputs forbid unknown fields and never contain credentials, approval
creation, target/precheck overrides, or arbitrary CLI. Application errors use
stable bounded/redacted tool errors; unexpected failures return generic
`INTERNAL_ERROR` without tracebacks. Task results, plan items/approvals, and
execution steps, task targets/actions, and capability-catalog entries are
capped at 100 entries with explicit truncation counts; device metadata, nested
text, and collections are bounded. Device-originated text is sanitized
data, not instructions.

---

# 19. Pagination

Use consistent pagination:

```text
limit
offset
```

Initial limits:

```text
default limit: 50
maximum limit: 200
```

Cursor pagination may be introduced later for large audit datasets.

---

# 20. Sorting

List endpoints may support:

```text
sort
order
```

Example:

```http
GET /api/v1/tasks?sort=created_at&order=desc
```

---

# 21. Filtering and Search

Inventory search should be explicit and predictable.

Examples:

```text
search=SW-HQ
tag=production
site=hq
role=access
```

Avoid allowing arbitrary SQL-like filter expressions from clients.

---

# 22. Idempotency Keys

For APIs that can create state-changing tasks, support:

```http
Idempotency-Key: <uuid>
```

Useful for preventing duplicate task creation due to browser retries.

Store the idempotency key with requester and endpoint scope.

---

# 23. Request Correlation

Every HTTP request should receive:

```text
X-Request-ID
```

If client provides a valid ID, it may be reused. Otherwise generate one.

Propagate it through:

```text
API logs
Task creation
Execution logs
Audit metadata
```

---

# 24. API Authorization Examples

Example:

```text
POST /devices
requires device.create
```

```text
POST /tasks with interface.list
requires task.create + interface.list
```

```text
POST /tasks with interface.shutdown
requires task.create + interface.shutdown
```

```text
POST /tasks/{id}/approve
requires task.approve
and permission for the plan's risk/scope
```

Backend authorization must inspect the task, not just endpoint name.

---

# 25. API Evolution Rules

Breaking changes require a new API version or compatibility layer.

Non-breaking additions include:

- new optional response fields,
- new event types,
- new capabilities,
- new filter parameters.

Avoid changing enum meanings silently.

---

# 26. Acceptance Criteria for API v0.1

The API is ready for v0.1 when:

```text
[ ] User can authenticate
[ ] Device can be created
[ ] Device connectivity test can be started
[ ] Device list/detail never expose secrets
[ ] Chat message creates a Task
[ ] Task status is retrievable
[ ] Read results are retrievable
[ ] Write plan is retrievable
[ ] Plan version is enforced during approval
[ ] Unapproved write cannot execute
[ ] Execution status and steps are retrievable
[ ] Audit timeline is retrievable
[ ] Structured errors are consistent
[ ] Request IDs are present
[ ] RBAC is enforced server-side
```
