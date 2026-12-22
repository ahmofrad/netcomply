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

## 8.3 User Administration

Admin only (`user.manage`). Accounts are disabled, never deleted, so audit
records and task ownership stay intact.

```http
POST /api/v1/users/{user_id}/disable
POST /api/v1/users/{user_id}/enable
PATCH /api/v1/users/{user_id}
```

Disable stops sign-in at once, and existing tokens stop working. Enable
restores the account with the same password and roles; the user signs in again
because old tokens are not revived. Both return the user object. Disabling your
own account returns `422 VALIDATION_FAILED`.

`PATCH` changes `display_name`, `roles`, or `password` (min 8 characters). An
admin cannot change their own roles (`422 VALIDATION_FAILED`), which prevents an
accidental lock-out. Changing roles cannot remove the last enabled admin. An
empty body is also `422`. Disable, enable, and update each emit `user.disabled`,
`user.enabled`, and `user.updated` audit events.

A password reset bumps the account's token version. Every JWT issued before the
reset stops working at once with `401`, so a stolen token does not outlive the
new password.

---

# 9. Device Inventory API

## 9.1 List Devices

```http
GET /api/v1/devices
```

`search` matches the hostname or the management IP address.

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
  "site": {"name": "HQ", "create": false},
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

- `role` must come from the predefined vocabulary (STATES.md §4a): `core`,
  `distribution`, `access`, `edge`, `firewall`, `wireless_controller`,
  `load_balancer`, `storage`, `server`, `camera`, `nvr`, `out_of_band` (case/space-insensitive, e.g.
  `"Wireless Controller"` normalizes). Unknown roles are rejected with `422
  VALIDATION_FAILED` and the allowed list in the message. `null` = no role.
- `site` is an object reference, not a string. `create: true` provisions the
  site inline if it does not exist; `create: false` (default) requires an
  existing site and rejects unknown names with `422 VALIDATION_FAILED`.
  `site: null` leaves the device unassigned.
- `vdom` is an optional string for multi-VDOM FortiGate targets (null = default/root).
- `platform` supports `ios`, `iosxe`, `nxos`, `asa`, `fortios`, `fortiweb`, `fortimanager`, `fortianalyzer`, `ftd`, `ilo`, `msa`, `routeros`, `isapi`, `dahua`, `nvr`, and `fake`.
- `device_type` supports `switch`, `firewall`, `router`, `waf`, `management`, `server`, `storage`, `camera`, and `nvr`.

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

## 9.2b Sites API (v0.10)

Sites are first-class objects.

```http
GET    /api/v1/sites            → list (with device_count)   [device.read]
POST   /api/v1/sites            → create                     [device.create]
PATCH  /api/v1/sites/{id}       → rename/edit                [device.update]
DELETE /api/v1/sites/{id}       → delete (devices keep, unassigned) [device.update]
```

List response:

```json
[
  {"id": "site_01H...", "name": "HQ", "description": null, "device_count": 12}
]
```

Deleting a site never deletes devices — `devices.site_id` is `ON DELETE SET
NULL`. All site mutations are audited (`site.created` / `site.updated` /
`site.deleted`).

---

## 9.2c NetBox inventory import (v0.10)

Deterministic inventory import from the registered outbound MCP server named
`netbox`. Both endpoints queue an audited `OBSERVE` task and return `202` with the
accepted task — `id`, `task_type`, `status`, `error_code`, `error_message`,
`created_at`, and `completed_at`; the task is normally already `READY`. The
result is read from `GET /api/v1/tasks/{task_id}/results`. Neither endpoint
accepts device fields, credentials, server names, or tool names.

```http
POST /api/v1/devices/netbox-import/preview     → 202; queue a preview task
POST /api/v1/devices/netbox-import/confirm     → 202; queue a confirm task
```

Preview request body — optional `device_kind`, `switch` (default), `firewall`, `ftd`, `server`, `storage`, `router`, `camera`, or `nvr`; unknown fields are rejected. An empty body selects `switch`:

```json
{"device_kind": "firewall"}
```

Confirm request body — `preview_id` only; unknown fields are rejected:

```json
{"preview_id": "019b0000-0000-7000-8000-000000000020"}
```

Authorization: `device.create` at the endpoint; queueing also requires
`mcp.invoke`, and execution re-loads the requester and requires `device.create`,
`mcp.invoke`, and `mcp.use`. Both endpoints share the `mcp.invoke` rate limit
(20 requests/minute). Results are available with `task.read`.

The preview task result (`result_type: "netbox_import"`, null `device_id`).
`total_switches` is kept for compatibility and counts all switch and firewall
device candidates:

```json
{
  "preview_id": "019b0000-0000-7000-8000-000000000020",
  "source": {"server_id": "…", "server_name": "netbox", "tool": "netbox_device_by_role"},
  "device_kind": "switch",
  "total_remote_devices": 12,
  "total_switches": 4,
  "new_count": 2,
  "existing_count": 1,
  "conflict_count": 0,
  "unsupported_count": 1,
  "credential_profile_assigned": false,
  "device_connections_attempted": false,
  "expires_at": "2026-12-09T12:28:00+00:00",
  "candidates": [
    {
      "source_id": "42",
      "hostname": "SW-LAB-01",
      "management_ip": "10.20.30.40",
      "vendor": "cisco",
      "platform": "iosxe",
      "device_type": "switch",
      "role": "access",
      "site": "Lab",
      "status": "new",
      "reason": "Ready to import without a credential profile."
    }
  ]
}
```

Candidate `status` is one of `new`, `existing`, `conflict`, `unsupported`
(definitions in CAPABILITIES.md §7b). `preview_id` is a server-generated UUID;
the preview expires 30 minutes after creation and is owned by the requester.
The public result never carries the owner binding, consumption metadata, or the
internal create payload — only the fields shown above are returned per candidate.

The confirm task result:

```json
{
  "preview_id": "019b0000-0000-7000-8000-000000000020",
  "status": "completed",
  "created_count": 1,
  "created": [{"device_id": "…", "hostname": "SW-LAB-01", "management_ip": "10.20.30.40"}],
  "skipped": [],
  "skipped_count": 0,
  "failed": [],
  "failed_count": 0,
  "credential_profile_assigned": false,
  "device_connections_attempted": false,
  "new_count": 0,
  "existing_count": 0,
  "conflict_count": 0,
  "unsupported_count": 0,
  "candidates": []
}
```

Only `new` candidates are created. A `new` candidate whose hostname or
management IP appeared in inventory after the preview is returned in `skipped`
with its reason and is not created. Per-row create errors are returned in `failed`
with `failed_count`; successful earlier rows remain in inventory because creation
commits per row. Task status is `SUCCESS`, or `PARTIAL` when any row failed or
rows were both created and skipped. The result's `status` is `partial` when any
row failed. The UI lists created, skipped, and failed rows separately.

Failures are terminal task states, not synchronous responses — the `202`
only reports queueing, and the reason appears in the task's `error_code` and
`error_message`:

```text
NOT_FOUND             preview does not exist
PERMISSION_DENIED    requester is not the preview owner, or lost a required permission
TASK_STATE_CONFLICT   preview already consumed, or expired
```

A failed NetBox call, an unrecognized result shape, a missing required tool, or
more than 100 switch candidates fails the preview with `VALIDATION_FAILED`; an
unreachable MCP server fails it with `MCP_SERVER_UNAVAILABLE` and a globally or
personally disabled one with `MCP_SERVER_DISABLED`. No device is added in any of
these cases. A replayed confirm against a consumed preview fails with
`TASK_STATE_CONFLICT`.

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

## 9.3a Device impact

```http
GET /api/v1/devices/{device_id}/impact
```

Requires `device.read`. Returns linked cameras for an NVR, or linked NVRs for a
camera, from confirmed `camera_links` rows. The response includes `device_id`,
`hostname`, `device_type`, `affected_cameras`, `affected_nvrs`, `cameras`,
`nvrs`, `network_context` (latest topology upstream switch/port and stored
interface state when available), and a plain message. It opens no device
connection.

---

## 9.3b Camera and NVR fleet endpoints

All require `device.read` unless noted. They return stored evidence only and
open no device connection.

```http
GET    /api/v1/cameras/health?status=&site=&role=&unread_only=&search=&limit=&offset=
GET    /api/v1/cameras/unread-report
GET    /api/v1/cameras/links
POST   /api/v1/cameras/links/{link_id}/confirm       (device.update)
DELETE /api/v1/cameras/links/{link_id}               (device.update, proposed only)
GET    /api/v1/cameras/thresholds?device_id=&site_id=
PUT    /api/v1/cameras/thresholds                    (device.update)
GET    /api/v1/cameras/cooldowns
DELETE /api/v1/cameras/cooldowns/{host}              (device.update)
GET    /api/v1/cameras/devices/{device_id}/history?limit=
POST   /api/v1/cameras/sweep                         (device.test, 202)
```

`/cameras/health` returns camera/NVR fleet items with latest checks, unread
fields, recording, retention forecast, change list, network context, summary
counts, and proposed link count. `/unread-report` aggregates unread fields and
unsupported expected capabilities per platform. `/links` returns confirmed
links, proposed discovery links, orphan NVR channels, and confirmed-link channel drift. Thresholds resolve
defaults -> global -> site -> device; PUT replaces the selected scope's override
map. `/cooldowns` lists shared host lockouts; DELETE clears one with an audit
event. `/cameras/sweep` accepts optional `role`, `site`, `device_types`, and
`device_ids`. `POST /api/v1/collection/run` also accepts `device_ids`.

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

## 9.5a Delete Device (v0.10, guarded)

```http
DELETE /api/v1/devices/{device_id}
```

Authorization:

```text
device.delete   (admin role by default)
```

Deletes the device row. Guarded hard delete:

```text
409 DEVICE_HAS_HISTORY  — any task target or change item references the device
422 VALIDATION_FAILED   — device is still enabled (disable first)
404 NOT_FOUND
```

History-free devices (never targeted, never planned) are removed along with
their CASCADE-owned evidence rows (host keys, tags, locks, snapshots, current
interface state). `task_targets`/`change_items` are RESTRICT — devices named
by any task or plan cannot be deleted; disable them instead. Deletion emits an
audited `device.deleted` event carrying hostname/management_ip so the removal
itself remains reconstructable from `audit_events`.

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

The Devices page's **Test all connectivity** action uses this existing endpoint
once per eligible device; it does not introduce a device-control or batch-write
API. Inventory is loaded independently of the current search. Disabled devices
and devices without credential profiles are skipped. A confirmed browser run
paces requests to respect the endpoint's 30-per-minute limit. A returned terminal
task state is displayed immediately; polling is needed only for a returned
unfinished task and continues concurrently with later tests. Task details remain
linked, and individual queue/poll errors are shown
without hiding other devices' outcomes. Stopping new requests cannot cancel
already queued work.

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

Returns only the caller's sessions. Users with `user.manage` see every session.
Pass `archived=true` to list soft-deleted sessions for restore. Chat delete and
restore emit `chat.archived` and `chat.restored` audit events.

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

The natural-language interaction produces a Task for live device or MCP operations, or a read-only `assistant_message` (`task: null`, `metadata.mode: "answer"`) when answering purely from prior session results, inventory metadata, or the capability catalog (emits `chat.answered`).

---

## 11.4 Get Session Messages

```http
GET /api/v1/chat/sessions/{session_id}/messages
```

The API includes `task_id` and `metadata` (such as `followup_tasks` and `mode`) for assistant messages.

### 11.4a Chat Session Stream (SSE)

`GET /api/v1/chat/sessions/{session_id}/stream` emits:
- `task`: state updates on the primary task (`INTERPRETING` → `EXECUTING` → `VERIFYING` → terminal),
- `followup`: `agent_loop` round progress (`parent_task_id`, `task_id`, `round`, `status`, `capabilities`),
- `done`: emitted once after any follow-up rounds and chat summarization complete, carrying `results` and `followups`.

---

## 11.5 Delete (Archive) Chat Session

```http
DELETE /api/v1/chat/sessions/{session_id}
```

Deletion is a soft delete: the session is archived and disappears from the
list, but its messages and task links stay in the database for the audit
trail. Requires `task.create` on your own session.

---

## 11.6 Restore Chat Session

```http
POST /api/v1/chat/sessions/{session_id}/restore
```

Reverses 11.5. The session is unarchived and returns to the list. Ownership
rules are the same as every other session endpoint. Response is the session
object:

```json
{
  "id": "chat_01H...",
  "title": "Check uplinks",
  "created_at": "2026-09-23T12:00:00Z"
}
```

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

Each item also carries `original_prompt`, so a client can search by text.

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
GET /api/v1/tasks/{task_id}/results?include_followups=false
```

When `include_followups=true`, the response includes a `followups` list grouping child `agent_loop` follow-up task results (`task_id`, `round`, `status`, `reason`, `capabilities`, `items`).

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

The catalog is available to users with `task.read` at **Settings → Capabilities**
(`/settings/capabilities`). It contains registered operations only; clients cannot
create capabilities, change permissions, or supply driver behavior through it.

```http
GET /api/v1/capabilities
PATCH /api/v1/capabilities/{name}
POST /api/v1/capabilities/restore-defaults
```

The two mutations require `capability.manage` (built-in admin only by default).
Only `description` (1–500 characters) and `risk` (`LOW`, `MEDIUM`, `HIGH`, or
`CRITICAL`) may be changed. `access`, `permission`, `supported_platforms`,
`operation_type`, `parameters`, `version`, and `approval_required` are fixed by
code and safety policy. Write plans always require approval.

PATCH accepts a partial object containing `description` and/or `risk`, plus the
current `updated_at` token (or explicitly `null` for an uncustomized row).
Editing an existing customization without that token is also rejected. A conflicting
token returns `409 TASK_STATE_CONFLICT`; unknown names return
`422 UNKNOWN_CAPABILITY`; an empty update returns `422 VALIDATION_FAILED`.
Sending the exact code-default description and risk removes that row's override.

Response (GET items and PATCH):

```json
{
  "name": "interface.list",
  "version": "1.0",
  "description": "List interfaces.",
  "operation_type": "observe",
  "access": "read",
  "risk": "LOW",
  "permission": "interface.list",
  "approval_required": false,
  "supported_platforms": ["fake", "ios", "iosxe"],
  "customized": false,
  "default": {"description": "List interfaces.", "risk": "LOW", "approval_required": false},
  "updated_at": null
}
```

`POST /restore-defaults` deletes all metadata overrides and returns `{ "items": [...] }`.
Changes affect new plans and catalog display, never existing tasks, plans,
approvals, or execution history. Administrator descriptions are not inserted
into AI instruction prompts. Successful changes emit `capability.updated`;
non-empty global restores emit `capability.defaults_restored`.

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

## 18.1 Chat session task stream (v0.10, delivered)

```http
GET /api/v1/chat/sessions/{session_id}/stream
```

Server-Sent Events stream for the session's most recent task. Requires
`task.read` and session ownership (or `user.manage`).

- `event: task` — emitted whenever the latest task's status changes:
  `{"task_id": "...", "status": "EXECUTING", "task_type": "OBSERVE"}`.
- `event: done` — terminal state, carries the task's persisted results:
  `{...task payload, "results": [TaskResult, ...]}`. The stream closes.
- `event: timeout` — emitted at the hard 10-minute cap; the stream closes.

EventSource cannot set Authorization headers, so the JWT may alternatively be
supplied as `?token=` (header takes precedence when both are present). The
database remains authoritative; the 1-second polling endpoints stay available
as a fallback and the chat UI falls back to them on stream failure.

---

# 18a. Collection and internal MCP

`POST /api/v1/collection/run` requires `device.test`, queues a sweep, and
returns `202` with only `id` and `status: QUEUED`. The optional request body can
narrow a camera/NVR sweep with `device_types` (`camera`, `nvr`), `role`, and
`site`; unknown fields are rejected. An empty body queues an inventory-wide
sweep. The run finishes asynchronously. The camera/NVR schedule uses the same
filters from `NETCOMPLY_CAMERA_SWEEP_ROLE` and `NETCOMPLY_CAMERA_SWEEP_SITE`.
`GET /api/v1/collection/status` reports the active/last run,
including active and last-completed sweep coverage separately; scoped
`observe_task` runs never replace the fleet summary. A valid active lease returns
`COLLECTION_ALREADY_RUNNING`; an unavailable worker returns
`COLLECTION_QUEUE_UNAVAILABLE`.

With `NETCOMPLY_MCP_ENABLED=true`, Streamable HTTP MCP is mounted at `/mcp`.
It requires the same `Authorization: Bearer <JWT>` identity as HTTP and applies
RBAC on each invocation. It is not an unauthenticated or shared-admin endpoint.
(EventSource-style clients may pass the JWT as `?token=` when no header is
present; the header takes precedence.) The exact tool surface is:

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

# 18b. Outbound MCP servers (implemented)

These endpoints govern Netcomply's outbound **Streamable HTTP** MCP client. They
do not enable or expose the separate inbound `/mcp` adapter in §18a. `mcp.use`
and its implied `mcp.read` permission are available to Viewers by default;
`mcp.manage` and `mcp.invoke` remain Admin-only by default. Unknown fields in
request bodies are rejected. The sidebar's **MCP connections** button opens a
hover, focus, or click-accessible list of granted objects with personal switches.
The frontend exposes administration at **Settings → MCP Connections**.

A server URL is absolute HTTP(S), at most 512 characters, without URL
credentials, a query, or a fragment; HTTPS is required outside development.
`verify_tls` defaults true. The optional Bearer token (maximum 4096 characters)
is encrypted at rest and write-only. Tool allowlists contain at most 100 exact
remote names; `[]` permits none. Discovery uses `mcp.manage` and is rate-limited
to 20 requests/minute; invocation uses `mcp.invoke` and the same limit.

| Method and path | Permission | Success response |
|---|---|---|
| `GET /api/v1/mcp-servers` | `mcp.read` | `200`; `{ "items": [McpServer, ...] }`, sorted by name. |
| `POST /api/v1/mcp-servers` | `mcp.manage` | `201`; created `McpServer`. |
| `PATCH /api/v1/mcp-servers/{server_id}` | `mcp.manage` | `200`; updated `McpServer`. |
| `DELETE /api/v1/mcp-servers/{server_id}` | `mcp.manage` | `204`; no response body. |
| `POST /api/v1/mcp-servers/{server_id}/discover` | `mcp.manage` | `200`; all discovered tools with per-tool allowlist state and `discovered_total`. |
| `POST /api/v1/mcp-servers/{server_id}/tools` | `mcp.use` + `mcp.invoke` + enabled group/personal scope | `200`; only saved-allowlisted current descriptors, each with `allowlisted: true`. |
| `POST /api/v1/mcp-servers/{server_id}/invoke` | `mcp.invoke` + group grant + personal enablement | `202`; created task ID and current status. |
| `PATCH /api/v1/mcp-servers/{server_id}/preference` | `mcp.use` + group grant | `200`; only the requester's `user_enabled` changes. |
| `GET /api/v1/mcp-groups` | `mcp.manage` | `200`; local access groups with member UUIDs. |
| `POST /api/v1/mcp-groups` | `mcp.manage` | `201`; `{name, description, user_ids}`. |
| `PUT /api/v1/mcp-groups/{group_id}/members` | `mcp.manage` | `200`; complete replacement `{user_ids}`. |


`McpServer` responses never contain a token or its ciphertext:

```json
{
  "id": "019b0000-0000-7000-8000-000000000001",
  "name": "netbox",
  "url": "https://mcp-netbox.example/mcp",
  "enabled": true,
  "verify_tls": true,
  "has_token": true,
  "allowed_tools": ["get_device", "list_sites"],
  "group_ids": ["019b0000-0000-7000-8000-000000000010"],
  "user_enabled": true,
  "accessible": true
}
```

Create request (`name` is a unique, lowercase `^[a-z][a-z0-9_-]{0,63}$` name;
`enabled`/`verify_tls` default true, `bearer_token` defaults null, and
`allowed_tools` defaults to `[]`). The example explicitly supplies all fields:

```json
{
  "name": "netbox",
  "url": "https://mcp-netbox.example/mcp",
  "enabled": true,
  "verify_tls": true,
  "bearer_token": "write-only-secret",
  "allowed_tools": ["get_device"]
}
```

Create accepts `group_ids`; defaults to no access grants. PATCH accepts any of
`url`, `enabled`, `verify_tls`, `bearer_token`, `clear_token` (default false),
`allowed_tools`, and `group_ids`; `name` is immutable. Group IDs are complete
replacement grant membership. Only the relevant group's members see the object;
admins see all objects for management but invocation still requires a grant. A
non-empty `bearer_token` rotates the stored token; otherwise `clear_token: true`
removes it. Omitted/empty token input preserves the existing token unless
`clear_token` is set. The response again includes only `has_token`. `user_enabled`
is the caller's personal preference; `accessible` indicates the view's group-scope
status (administrators receive all objects for management, not an execution bypass).

New groups initially have `user_ids: []`; `PUT .../members` replaces custom-group
membership and emits `mcp_access_group.members_updated`. Group creation emits
`mcp_access_group.created`. The built-in Everyone group receives local and
LDAP-provisioned users automatically; its membership cannot be replaced manually.
Personal/global/group status is independent: `mcp.use` is only the personal menu
permission, never invocation authority. Group scope and preference are checked
for Chat, queueing, and execution. A non-manager's server list contains only
granted objects, including personally disabled ones so they can be re-enabled.
A disabled global server cannot be globally enabled through its personal switch.

Deletion is blocked with `409 MCP_SERVER_HAS_HISTORY` when any task target
references the registry UUID. External-target creation and deletion share a
transaction-scoped PostgreSQL advisory lock over this registry lifecycle, so a
concurrent invocation cannot orphan a newly created task-history reference.
Disable an in-use server instead of deleting its identity or audit history.

The authorized `/tools` route gives an invoker the current descriptors needed to
build a schema-pinned request, without returning unallowlisted descriptors or
allowing administrative changes. Loading these descriptors is not an invocation;
only `/invoke` or a canonicalized Chat request creates an external task.

Discovery returns **every** discovered tool—not just allowed tools—so an
administrator can review and change the saved allowlist. `allowlisted` controls
whether that exact name may enter chat/invoke; it does not make remote
descriptions or schemas executable instructions:

```json
{
  "items": [
    {
      "name": "get_device",
      "description": "Read one device from NetBox",
      "input_schema": {
        "type": "object",
        "properties": {"name": {"type": "string"}},
        "required": ["name"]
      },
      "schema_hash": "<64 lowercase hex SHA-256 characters>",
      "allowlisted": true
    },
    {
      "name": "unreviewed_tool",
      "description": "Untrusted remote description",
      "input_schema": {"type": "object"},
      "schema_hash": "<64 lowercase hex SHA-256 characters>",
      "allowlisted": false
    }
  ],
  "discovered_total": 2
}
```

The schema hash is calculated over the canonical name, description, and
input-schema descriptor. Invocation supplies the exact tool name, argument JSON
object, and optional hash from discovery:

```json
{
  "tool": "get_device",
  "arguments": {"name": "SW-LAB-01"},
  "schema_hash": "<64 lowercase hex SHA-256 characters>"
}
```

If `schema_hash` is omitted, the backend discovers and pins the current
descriptor for this submission. In both cases it revalidates enabled state,
registry UUID/server identity, exact allowlist membership, descriptor hash,
schema, and arguments before queuing and again before the single call. Changed
or removed tools stop for rediscovery. The response reports the persisted task
status, not a synchronous tool result:

```json
{
  "task_id": "019b0000-0000-7000-8000-000000000002",
  "status": "READY"
}
```

Use `GET /api/v1/tasks/{task_id}` and `/results` with `task.read`. The target has
`device_id: null` plus `target_type: "mcp_server"`, `server_id`, `server_name`,
and `tool`; the result has `result_type: "mcp_observation"`, null `device_id`,
and bounded/redacted `data` with remote `structured` JSON and `content` text.
A server that wraps a JSON object/array in `structuredContent.result` or its sole
text item is normalized into `structured` as data; the `summary` field is a short
deterministic display summary. Known NetBox rack inventory is rendered as a table
in the UI. No remote string is evaluated or treated as instructions. Only one
tool action/call exists, so terminal task state is `SUCCESS` or
`FAILED`. Detailed lifecycle and exclusions are in TASK_LIFECYCLE.md §3a and
SECURITY.md §15b.

Failures use the common envelope and, as applicable, `MCP_SERVER_UNAVAILABLE`
(`502`), `MCP_TOOL_NOT_ALLOWED` (`403`), `MCP_TOOL_CHANGED` (`409`),
`MCP_SERVER_DISABLED` (`409`), or `MCP_SERVER_HAS_HISTORY` (`409`). Discovery
failure is still audited. No request accepts arbitrary CLI, device
credentials/control, OAuth, resource fetching, media/elicitation handling, or
agent follow-up.

---

# 18c. Notifications, Delegations, Rollback, and Monitoring (implemented)

Approver notifications (migration `0018_notifications`):

```text
GET  /api/v1/notifications?unread_only=&limit=
     requires task.read; returns own rows plus shared rows (user_id NULL)
POST /api/v1/notifications/{id}/read
     marks a visible row read
```

Notification delivery preferences (migration `0019_delivery_delegation_scale`):

```text
GET  /api/v1/notifications/preferences
     returns {email, email_enabled, webhook_url} for the current user
PUT  /api/v1/notifications/preferences
     body {email?, email_enabled, webhook_url?}
     email must be a valid address; webhook_url must start with http:// or https://
```

When SMTP is configured (`NETCOMPLY_SMTP_HOST`), approval notifications are also
sent by email to approvers with `email_enabled=true`. A per-user webhook URL
(or the global `NETCOMPLY_APPROVAL_WEBHOOK_URL`) receives a JSON POST. Delivery
runs in the background; failures are logged and counted, never raised to the task.

Approval delegation (v0.5):

```text
GET    /api/v1/approvals/delegations
       current user's delegations (admin sees all)
POST   /api/v1/approvals/delegations
       requires task.approve; body {delegate_username, starts_at?, ends_at}
DELETE /api/v1/approvals/delegations/{id}
       delegator, delegate, or admin revokes it
```

During an active delegation, the delegate may call `POST /tasks/{id}/approve`
and `POST /tasks/{id}/reject` without holding `task.approve` themselves. The
approval response includes `delegated_from_user_id` when the actor does not
hold `task.approve`; the audit event carries `delegated_from`.

Rollback:

```text
POST /api/v1/tasks/{id}/rollback
     returns {id, task_id, status, rollback_of}
     creates a normal CHANGE task for VERIFIED items with rollback metadata
```

Chat search and replan (follow-up batch):

```text
GET  /api/v1/chat/search?q=&limit=     full-text search over own sessions
POST /api/v1/tasks/{id}/replan         creates a fresh task for an expired plan
```

Monitoring:

```text
GET /api/health     includes worker {started, worker_count, queue_depth,
                    last_sweep_at, last_sweep_error}
GET /api/metrics    Prometheus text; with NETCOMPLY_METRICS_TOKEN set the
                    X-Metrics-Token header is required, otherwise admin login

Audit export (Item 6):

```text
GET /api/v1/audit-events/export?format=csv|pdf&event_type=&task_id=&device_id=&from=&to=&limit=
    requires audit.read; returns a download (attachment) of the filtered
    events, newest first. limit defaults to 10000 (max 50000). from/to are
    ISO 8601 timestamps. Metadata secrets are redacted in the file. The
    response is streamed in batches of 1000 rows (keyset paging), so large
    exports use little memory.

Notifications live stream (follow-up 8):

```text
GET /api/v1/notifications/stream?token=<jwt>
    requires task.read; text/event-stream. Sends `event: notification` with
    the same JSON as a list item when a new notification appears for the
    user, plus comment keepalives every 15 s. The bell uses EventSource and
    keeps a 30 s poll as fallback.
```

Approval history records from GET /api/v1/approvals now include
`delegated_from` (the delegator username, or null).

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

```text
POST /devices/netbox-import/preview and /confirm
requires device.create + mcp.invoke at queue time;
execution additionally requires mcp.use
```

Backend authorization must inspect the task, not just endpoint name.

---

# 18b. Knowledge Base & RAG Context (migration 0023)

- `GET /api/v1/knowledge` (`knowledge.read`) — list indexed knowledge documents (`source_type`, `tag`, `search` filters).
- `GET /api/v1/knowledge/search?q=...&limit=5&source_type=...` (`knowledge.read`) — hybrid PostgreSQL full-text (`to_tsvector` + GIN) and identifier/tag ranking across indexed document chunks.
- `GET /api/v1/knowledge/{id}` (`knowledge.read`) — retrieve full document body and chunk breakdown.
- `POST /api/v1/knowledge` (`knowledge.manage`) — create and index a markdown/text document (`source_type`: `diagram | sop | ip_plan | vendor_note`).
- `POST /api/v1/knowledge/upload` (`knowledge.manage`) — multipart upload (`.md`, `.txt`, `.json`, max 512 KB UTF-8).
- `PATCH /api/v1/knowledge/{id}` (`knowledge.manage`) — update metadata or content (automatically re-chunks on content update).
- `DELETE /api/v1/knowledge/{id}` (`knowledge.manage`) — remove document and cascade-delete chunks.

---

# 18c. Dry-Run Plans (`PLAN`), `VERIFY` Tasks, Vault Credentials, Multi-Vendor Policies & ChatOps

- `POST /api/v1/tasks`: `type` accepts `"OBSERVE" | "PLAN" | "CHANGE" | "VERIFY"`.
  - `PLAN` performs deterministic pre-checks and builds the versioned `ChangePlan` (with blast-radius risk and rollback metadata) and completes `SUCCESS` without queuing execution.
  - `VERIFY` executes read-only verification checks through the task runner.
- `POST /api/v1/credential-profiles`: accepts `provider: "database_encrypted" | "vault"` and `secret_reference` for HashiCorp Vault KV secret lookup via `VaultSecretProvider` (no plaintext secret persisted in PostgreSQL).
- `POST /api/v1/policies`: supports multi-vendor compliance checks (`interface.unused_ports`, `waf.cert.list`, `waf.policy.list`, `firewall.policy.list`, `ntp.get`, `syslog.get_servers`, `ha.status`) and optional approval-gated remediation (`interface.*`, `firewall.policy.set_status`, `waf.policy.set_status`).
- Notification webhooks format payloads for Slack Block Kit, MS Teams Adaptive Cards, Mattermost, or generic JSON (`NETCOMPLY_WEBHOOK_FORMAT`), with `NETCOMPLY_WEBHOOK_ALLOW_PRIVATE` opt-in for internal ChatOps deployments.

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
