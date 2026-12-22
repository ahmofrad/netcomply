# Netcomply Product Requirements Document (PRD)

**Product:** Netcomply  
**Document version:** 0.1  
**Status:** Initial implementation specification  
**Primary release:** Netcomply v0.1  
**Primary target platform:** Cisco IOS / IOS-XE switches over SSH  
**Document date:** 2026-09-23  

---

# 1. Executive summary

Netcomply is an AI-assisted network operations platform designed to let network engineers interact with network infrastructure in natural language while retaining deterministic, auditable, human-controlled execution.

An operator should be able to write requests such as:

```text
Show me all access interfaces that are currently down on HQ switches.
```

or:

```text
Shut down Gi1/0/15 and Gi1/0/23 on SW-ACCESS-01.
```

or eventually:

```text
Check every Cisco access switch every six hours and flag interfaces that have been continuously disconnected for more than 30 days.
```

Netcomply must distinguish between:

- one-time tasks;
- reusable workflows;
- persistent policies;
- read-only operations;
- planned changes;
- actual network changes.

The central safety principle is that the LLM does not receive unrestricted network access. It converts natural-language requests into a constrained, typed intent model. Netcomply validates the intent, resolves targets, applies deterministic safety rules, generates a proposed plan, asks for approval when the network would be changed, and only then performs device-specific actions through controlled drivers/capabilities.

The first release intentionally focuses on one reliable vertical slice rather than broad vendor coverage.

---

# 2. Vision

Netcomply should become the network engineer's operational control layer: a system that understands natural-language intent, knows the managed network inventory, can safely inspect devices, can propose and execute controlled changes, continuously records evidence, and can later enforce persistent network intent.

The long-term product should let a network engineer interact with heterogeneous infrastructure without needing to remember every vendor-specific command or API while still preserving the rigor required for production network operations.

The product should feel like:

```text
A conversational network engineer assistant
+
A deterministic automation engine
+
A change-management workflow
+
A compliance system
+
An auditable network inventory
```

It must not feel like an uncontrolled chatbot with shell access.

## 2a. Administration navigation and capability metadata

Settings provides separate, permission-aware tabs for Users, Credential
Profiles, Capabilities, Identity, Sites & Roles, and MCP Connections. Its
General page provides browser-local appearance preferences, including a
persistent dark-mode switch synchronized with the application shell. It does
not duplicate section navigation or account and collection status. Legacy
Users and Credential Profiles links redirect to their Settings routes.

Administrators may customize capability descriptions and base-risk labels and
restore code defaults. They must not use this UI to create operations, alter
permissions or parameter schemas, disable safety checks, or bypass mandatory
write approval. Changes affect new plans, not existing history. The precise
authorization and risk rules are defined in SECURITY.md §4.4a and
CAPABILITIES.md §5.

---

# 3. Product goals

## 3.1 Primary goals

Netcomply v0.1 must:

1. let users add and manage Cisco IOS/IOS-XE switches;
2. connect to those devices over SSH;
3. collect and normalize device facts and interface state;
4. provide a conversational interface for one-time network tasks;
5. convert natural-language requests into structured, validated intent;
6. execute read-only tasks safely without unnecessary approval;
7. generate deterministic change plans for write operations;
8. clearly show proposed changes before execution;
9. require explicit approval for all v0.1 configuration writes;
10. re-check relevant state immediately before a change;
11. prevent overlapping Netcomply writes to the same device;
12. execute changes through registered capabilities rather than arbitrary AI-generated CLI;
13. verify results after execution;
14. retain per-device and per-resource results;
15. represent partial failure correctly;
16. provide a complete audit trail;
17. provide a web UI aligned with the supplied prototype mockups.

## 3.2 Secondary goals

The v0.1 architecture should make later additions possible without major redesign:

- additional Cisco platforms;
- FortiGate and other firewall vendors;
- device APIs;
- NETCONF and RESTCONF;
- recurring policies;
- reusable runbooks;
- topology discovery;
- automatic remediation;
- richer RBAC;
- centralized secrets management;
- distributed workers.

---

# 4. Non-goals for v0.1

The following are not required for the initial release:

- broad multi-vendor support;
- autonomous network changes without human approval;
- arbitrary LLM-generated configuration CLI;
- Kubernetes deployment;
- complex distributed job orchestration;
- policy scheduling;
- persistent compliance policies;
- full network topology mapping;
- automated maintenance windows;
- ITSM integrations;
- configuration GitOps;
- enterprise SSO;
- multi-tenancy;
- mobile-first UX;
- packet capture analysis;
- streaming telemetry;
- production-grade HashiCorp Vault deployment.

These may become future roadmap items.

---

# 5. Design source of truth

The current Netcomply HTML design mockups are stored in:

```text
.\designs\mockups
```

Equivalent project-relative POSIX path:

```text
designs/mockups
```

These files are the current UI/UX reference for v0.1 and include mockups for:

1. Login
2. Chat / Home
3. Devices / Inventory
4. Device Detail
5. Add / Edit Device
6. Tasks List
7. Task / Change Plan / Approval
8. Task Execution
9. Completed Task Details
10. History / Audit Log

The mockups also demonstrate required non-happy-path states such as partial failure, failure, empty, loading, and error states.

Implementation should preserve their main navigation and information hierarchy unless this PRD is updated.

The HTML should be treated as a prototype rather than copied as final production code.

---

# 6. Product principles

## 6.1 Natural language at the top, deterministic execution at the bottom

The interface may be conversational, but execution must be deterministic and validated.

## 6.2 One-time operations are first-class

Not everything is a rule and not everything requires a scheduler.

A user should be able to ask Netcomply to perform a single read or change task without creating persistent configuration intent.

## 6.3 Human agency for network changes

All v0.1 configuration writes require explicit approval.

## 6.4 Evidence over blind trust

Netcomply should show what it observed, what it intends to change, why it selected the targets, and what happened afterward.

## 6.5 Vendor-specific behavior stops at the adapter boundary

The application core should work with normalized network models and capabilities rather than Cisco CLI syntax.

## 6.6 Fail partially, report precisely

Network operations frequently fail on individual devices. Netcomply must provide per-target outcomes rather than treating all multi-device operations as one binary success/failure.

## 6.7 Safety is a backend property

Frontend confirmations and LLM statements are not sufficient safety controls. Authorization, capability validation, target validation, stale-state detection, locking, and risk checks must be enforced server-side.

---

# 7. Target users

## 7.1 Network Engineer

Primary user.

Needs to:

- inspect switches quickly;
- run one-time tasks;
- avoid repetitive SSH work;
- perform safe bulk changes;
- understand why changes are proposed;
- review failures;
- keep a history of operational work.

## 7.2 Senior Network Engineer / Approver

May review proposed changes from others.

Needs to:

- understand scope and blast radius;
- compare current and proposed state;
- approve or reject changes;
- review audit history;
- investigate failed or partial executions.

## 7.3 Platform Administrator

Manages Netcomply itself.

Needs to:

- add device credentials;
- manage users/roles;
- configure AI provider settings;
- configure concurrency and timeout limits;
- inspect system health and logs.

RBAC can be minimal in the earliest milestone but data models and APIs should not assume every user is an unrestricted administrator.

---

# 8. Core product concepts

## 8.1 Task

A Task is a one-time request.

Examples:

```text
Show down interfaces on SW-HQ-01.
```

```text
Get the IOS version of every HQ switch.
```

```text
Shut down Gi1/0/15 on SW-HQ-01.
```

A Task may be read-only or write-producing.

Tasks do not require schedules.

## 8.2 Runbook

A Runbook is a saved, reusable workflow that users manually launch.

Example:

```text
Branch Switch Security Audit
```

Runbooks are later scope.

## 8.3 Policy

A Policy defines persistent desired state or compliance.

Example:

```text
All unused access ports must be administratively shut down after 30 continuous days of inactivity.
```

Policies may eventually be scheduled.

Policies are later scope and must not be required for one-time tasks.

## 8.4 Chat Session

A Chat Session groups conversational requests and allows references to previous results.

Example:

```text
User: Find interfaces with CRC errors.
Netcomply: 13 found.
User: Only show HQ.
Netcomply: 4 found.
User: Show their switch models.
Netcomply: ...
```

The session should preserve context without letting conversational ambiguity bypass change-plan review.

---

# 9. Task operation classes

Every task should be classified into one of four conceptual classes.

## 9.1 OBSERVE

Read data from the network.

Examples:

```text
Show down interfaces.
Show switch versions.
Show VLANs.
Run show spanning-tree vlan 200.
```

## 9.2 PLAN

Calculate a possible change without modifying the network.

Example:

```text
Show what would change if I shut every unused access interface on SW-HQ-01.
```

## 9.3 CHANGE

Modify network state.

Example:

```text
Shut Gi1/0/15.
```

All v0.1 CHANGE tasks require explicit approval.

## 9.4 VERIFY

Confirm a condition or post-change state.

Examples:

```text
Verify that Gi1/0/15 is administratively down.
Check whether VLAN 200 exists on these switches.
```

---

# 10. v0.1 supported environment

## 10.1 Vendors and platforms

Supported:

```text
Vendor: Cisco
Platforms: IOS / IOS-XE
Device type: Switch

Vendor: Cisco
Platform: FTD (managed through a Firewall Management Center REST API)
Device type: Firewall
```

FortiGate (Fortinet FortiOS REST) is also supported; see CAPABILITIES.md §10.

The implementation should allow later platform drivers without changing task or capability APIs.

## 10.2 Transport

Supported:

```text
SSH
```

Architecture should allow future transports:

```text
NETCONF
RESTCONF
REST APIs
vendor SDKs
```

## 10.3 Authentication

Initial supported authentication:

```text
Username + password
```

Credentials should be accessed through a secret-provider interface.

Netcomply must not send device credentials to the AI provider.

---

# 11. Primary user journeys

## 11.1 Add a device

User opens **Devices** and selects **Add Device**.

Required inputs for v0.1:

- hostname or display name;
- management IP/FQDN;
- vendor;
- platform;
- device type;
- SSH port;
- credential profile;
- optional site;
- optional role;
- optional tags.

The system validates the input and allows a connectivity test.

Inventory uniqueness for v0.1:

- `hostname` is unique, case-insensitive;
- `management_ip` is unique.

This makes natural-language hostname targeting unambiguous in the v0.1 single-environment model. A request that cannot resolve to exactly one enabled device must fail with `TARGET_AMBIGUOUS` or `TARGET_NOT_FOUND` rather than guessing.

Expected result:

```text
Connected
Hostname: SW-ACCESS-01
Vendor: Cisco
Platform: IOS-XE
Model: C9200L-48P-4G
Software version: <detected>
```

Device facts should be persisted.

## 11.2 Read-only conversational query

User opens **Chat** and submits:

```text
Show me down interfaces on SW-ACCESS-01.
```

Netcomply:

1. sends the text to the AI intent interpreter;
2. receives structured intent;
3. validates the schema;
4. resolves the device;
5. validates the capability;
6. executes `interface.list`;
7. displays normalized results.

No approval is required because this is read-only.

## 11.3 Change request

User says:

```text
Shutdown Gi1/0/15 and Gi1/0/23 on SW-ACCESS-01.
```

Netcomply:

1. interprets intent;
2. validates capability and parameters;
3. collects current state;
4. checks safety exclusions;
5. generates a change plan;
6. classifies risk/blast radius;
7. shows the approval screen;
8. waits for user approval.

No network change occurs before approval.

## 11.4 Approved execution

After approval:

1. Netcomply refreshes relevant state;
2. compares it to planned state;
3. skips/replans stale items where required;
4. acquires a write lock for the device;
5. captures pre-change evidence/configuration as appropriate;
6. applies the deterministic capability implementation;
7. verifies resulting state;
8. releases the lock;
9. stores execution result;
10. records audit events;
11. shows completed-task details.

## 11.5 Bulk read-only query

User asks:

```text
Show down interfaces on all HQ access switches.
```

Netcomply resolves inventory tags/site/role, runs with bounded concurrency, and returns per-device results.

## 11.6 Partial failure

If 20 devices are targeted and 2 are unreachable, the result should resemble:

```text
Completed with errors
18 succeeded
2 failed
```

The user must be able to see which devices failed and why.

---

# 12. Functional requirements — Chat

## CHAT-001 — Submit request

The user can submit a natural-language request from the Chat screen.

## CHAT-002 — Session history

Requests and Netcomply responses are associated with a chat session.

## CHAT-003 — Structured task creation

Requests that require network activity create Tasks.

## CHAT-004 — Result references

A user can refer to previous results within a session, such as:

```text
Only show HQ.
```

or:

```text
Shutdown those two ports.
```

For writes, Netcomply must render the resolved targets explicitly in a change plan before approval.

## CHAT-005 — Ambiguity handling

Read-only requests may return clarification guidance if necessary.

Write requests with materially ambiguous target scope or operation must not execute until resolved into an explicit plan.

## CHAT-006 — Useful answer formatting

Responses should prefer structured tables/cards for network results rather than dumping raw CLI unless the user requested raw output.

---

# 13. Functional requirements — AI intent interpreter

## AI-001 — Provider abstraction

The backend must use an AI provider interface so the product is not tightly coupled to one LLM provider.

## AI-002 — Structured outputs

The AI must return JSON compatible with a strict intent schema.

Illustrative schema:

```json
{
  "intent_version": "1.0",
  "operation": "observe",
  "targets": {
    "devices": [],
    "device_filters": {
      "site": "HQ",
      "role": "access"
    }
  },
  "actions": [
    {
      "capability": "interface.list",
      "parameters": {
        "oper_status": "down"
      }
    }
  ],
  "reason": "User requested currently down interfaces on HQ access switches"
}
```

## AI-003 — No arbitrary capabilities

The AI may request only capabilities registered in the catalog.

## AI-004 — No device credentials

Device credentials or private keys must never be sent to the AI provider.

## AI-005 — Device output as untrusted data

Data collected from network devices must not be treated as LLM instructions.

## AI-006 — AI cannot bypass approval

The LLM does not control whether a write action requires approval.

## AI-007 — Intent persistence

Persist the final structured intent associated with each Task for auditing and debugging.

## AI-008 — Chat context passed to the AI is bounded and sanitized

When a chat session references earlier results (for example "only show HQ" or "shutdown those two ports"), the backend may provide prior task context to the AI only under these rules:

1. The backend assembles the context; the AI provider does not query Netcomply internals directly.
2. Prior results are summarized into bounded structured records (device id/hostname, capability, normalized fields) rather than raw CLI dumps.
3. Device-originated text included in context is delimited as untrusted data and redacted according to `SECURITY.md`.
4. Context size is capped; older turns are truncated deterministically.
5. For write operations, conversational references must still resolve to an explicit persisted target list and plan before execution.

## AI-009 — Backend-owned agent loop (v0.10+)

During an OBSERVE task's `VERIFYING` phase (before finalizing the assistant message), the backend may run up to `MAX_ROUNDS = 3` bounded follow-up read rounds when cross-device or deeper diagnostic evidence answers the operator's request better (`backend/app/ai/agent.py`). Rules:

1. The loop is owned and driven by the backend. The LLM only proposes
   follow-up intents or `{"done": true}`; it never executes anything.
2. Every follow-up round is a first-class OBSERVE task (`source="agent_loop"`,
   `parent_task_id` linked to the primary task) through the identical
   pipeline: strict schema validation, capability allow-list, parameter
   validation, target resolution, and per-capability RBAC against the
   originating requester's permissions.
3. Follow-up intents must be pure `observe` with read-only capabilities (excluding
   external MCP / NetBox import). Any write, plan, or verify intent ends the loop.
4. Follow-up targets may hop across enabled managed devices in inventory up to
   `MAX_FOLLOWUP_TARGETS = 10`, with blind wildcard widening and duplicate
   steps rejected deterministically.
5. `source="agent_loop"` tasks never spawn further follow-up rounds — recursion is
   structurally impossible.
6. Loop failures are best-effort: they never fail the completed first task, and
   completed rounds are synthesized into the primary assistant summary.

---

# 14. Functional requirements — Capability catalog

## CAP-001 — Registered operation model

Every executable network operation must map to a registered capability.

## CAP-002 — Capability metadata

Capabilities must define:

- name;
- description;
- parameter schema;
- supported operation class;
- read/write status;
- risk category;
- supported platform(s);
- permission requirement;
- validation;
- pre-check;
- execution;
- verification;
- rollback support.

## CAP-003 — Initial capabilities

The first implementation should support:

```text
device.get_facts
device.get_config
interface.list
interface.get
interface.shutdown
interface.no_shutdown
interface.set_description
config.backup
cli.show
```

The minimal first vertical slice may implement only a subset, but the catalog model must support the full initial list.

## CAP-004 — No general write CLI

There must be no unrestricted `cli.configure` capability in v0.1.

## EXT-MCP-001 — Governed outbound MCP observations (implemented)

**MCP-001 — Registered connections.** Only a user with `mcp.manage` may
register or change an outbound MCP connection. A connection has a unique server
name, a backend-reachable Streamable HTTP URL, enabled/TLS-verification
settings, and an explicit allowlist of exact remote tool names. An empty
allowlist permits no tools. HTTPS is required outside development. `mcp.read`
lists connections and discovers tools; `mcp.invoke` invokes an allowed tool. All
three permissions belong only to the Admin role by default. Administration and
manual invocation are available through **Settings → MCP Connections**; the API
is specified in API.md §18b.

**MCP-002 — Optional write-only authentication.** A connection may carry one
Bearer token, encrypted at rest using key material outside the database. The
API exposes only `has_token`; plaintext and ciphertext tokens are never returned.
Updates rotate the token only when a non-empty value is supplied or explicitly
clear it. No OAuth flow is supported.

**MCP-003 — Backend-owned tool identity.** Natural-language aliases use
`mcp:SERVER/TOOL`, but are not executable capabilities. The backend resolves the
registry row to its server-owned UUID and pins the SHA-256 hash of the exact
remote tool name, description, and input schema. Before a tool call it discovers
the descriptor again, verifies that the server is enabled and exact name is
allowlisted, compares the hash, and validates arguments against the current
object-rooted schema with unknown top-level fields rejected. A missing or
changed descriptor stops invocation for rediscovery. Each task contains exactly
one tool action and performs exactly one call. The fixed internal capability
contract is `external.mcp.invoke`: OBSERVE/read, LOW risk, `mcp.invoke`, no
supported device platform, no approval, and no device driver (CAPABILITIES.md
§7a).

**MCP-004 — External target and normal read lifecycle.** An external task
resolves to one non-device target: `task_targets.device_id` is NULL and its
`selector_metadata` identifies `target_type: "mcp_server"`, the registry server
UUID/name, and tool name. It follows the normal
`CREATED → INTERPRETING → RESOLVING_TARGETS → PLANNING → READY → EXECUTING →
SUCCESS / FAILED` read-task progression. It has no device ChangePlan, change
Execution, approval, pre-check/verification, device lock, or rollback.
Canonicalization and argument validation are repeated before execution. Results
remain available through the ordinary task/result endpoints with
`result_type="mcp_observation"` and a null `device_id`.

**MCP-005 — Bounded, untrusted evidence.** Only remote text and structured
JSON results are retained, with redaction and an approximately 64 KiB text
budget plus nesting/collection limits (SECURITY.md §15b). Remote images/audio,
resources, elicitation, and agent follow-up turns are not accepted. Results are
untrusted observations, never instructions and never a source of device actions.
`external.mcp.invoke` is classified OBSERVE/read by Netcomply; MCP provides no
guarantee that a remote tool is side-effect-free. Administrators must review the
implementation and allowlist only tools they trust as observations. Outbound
MCP cannot invoke arbitrary CLI, control a device, use stdio/subprocess
transport, or widen the AI/agent tool boundary.

**MCP-006 — Independent inbound adapter.** This outbound client is separate
from Netcomply's inbound `/mcp` adapter. No outbound server is preconfigured;
the inbound adapter remains disabled by default (`NETCOMPLY_MCP_ENABLED=false`),
and enabling it does not enable external connections. Neither path delegates
Netcomply RBAC, approvals, or device control to a remote MCP server.

## NBI-001 — Deterministic NetBox inventory import (implemented)

**NBI-001a — Explicit commands only.** Switches, firewalls, servers, storage
arrays, routers, cameras, and NVRs can be imported into local inventory from a
registered NetBox MCP server. The workflow is
deterministic and is entered only by explicit operator commands: **Import
devices from NetBox** (preview) and **Confirm NetBox import** (confirm), the
switches/firewalls/servers/storage/routers/cameras/NVRs selector on the Devices
page (preview), or the two dedicated API endpoints (API.md §9.2c). Storage arrays are inventory and monitoring only:
Netcomply reads their health, pools, volumes, and disks over the HPE MSA HTTPS
XML API and sends no storage write commands in this release. Volume, pool, disk,
and controller changes need a future PRD change and a reliable inverse.

MikroTik RouterOS routers are managed over SSH CLI (port 22). Netcomply reads
facts, interfaces, resources, hardware sensors, IPv4/IPv6 routes, ARP and
neighbors, interface errors, redacted config export, inspection reads (IP
addresses, firewall filter/NAT rules, DHCP leases, bridge hosts, IPsec peers,
IP services), fixed allow-listed `cli.show`, and stored redacted export drift
(`config.drift`). It supports only three approval-gated interface writes:
`interface.shutdown`, `interface.no_shutdown`, and
`interface.set_description`. Shutdown blocks IPv4/IPv6 management-IP and
default-route interfaces (including recursive, VRF, and policy routes),
bridge, VLAN, and bond member ports and logical interfaces, WAN/tunnel
interfaces (WireGuard, PPPoE, LTE, GRE, EoIP, VXLAN, VRRP, IPIP, L2TP, SSTP,
OpenVPN, PPTP), and protected devices block all writes. Saved interface state
keeps the shutdown block reason for later evidence. Routing, firewall,
bridge/VLAN, address, user, reboot, firmware, and file writes stay out of
scope.

Hikvision and Dahua cameras and NVRs are managed read-only over HTTPS with
HTTP Digest authentication. An optional generic ONVIF camera driver is behind
explicit opt-in NetBox import and sends only fixed read-only SOAP actions.
Netcomply reads facts, health, configured stream metadata, storage status,
optional recording state metadata, and NVR channel source metadata; it never
fetches video, audio, snapshots, or recording content. A shared per-host guard
limits concurrency, retries only transient failures, and stops after a 401 with
a cooldown stored in the database to avoid account lockout across workers.
Multiple scheduled camera/NVR sweeps can be filtered by role, site, and device
type with optional jitter. Collection stores append-only observations and
deterministic checks for firmware, TLS certificate expiry, storage
health/capacity/retention forecast, streams, recording status, clock drift,
resources, and unread data, plus change detection and upstream network
context. NVR channel discovery proposes links for review and reports orphan
channels. Thresholds are configurable per site or device. The fleet health
view, unread/unsupported report, history, and CSV export read stored evidence.
`camera.get_checks` returns the latest checks plus impact links; missing data
stays unknown/unread and is never shown as healthy. New camera alerts and policy
findings create in-app and external notifications. No camera or NVR write
capability exists in this release. Privacy masks, lens/PTZ control, recording
configuration, stream disable, reboot, firmware, user changes, and NVR
channel/recording changes need a future PRD decision and safety design. The AI cannot import inventory on the user's
behalf, cannot select the source server or tools, and cannot supply or alter
device rows. These two commands are recognised by the backend before AI
interpretation.

**NBI-001b — Preview before create.** A preview reads NetBox and classifies every
device candidate as `new`, `existing`, `conflict`, or `unsupported` without
changing inventory. A preview is owned by the requester, expires after 30
minutes, and can be confirmed once. Confirmation applies to the requester's most
recent unexpired preview (chat) or an exact `preview_id` (API).

**NBI-001c — Evidence over guessing.** A record is a candidate only on
affirmative switch, firewall, server, storage, router, camera, or NVR role
evidence — a hostname is never used to infer a type. Only supported Cisco
IOS/IOS-XE switches, Cisco Secure Firewall Threat Defense (FTD) firewalls,
Fortinet FortiOS firewalls, HPE ProLiant servers with iLO, HPE MSA
2040/2050/2060 storage arrays, MikroTik RouterOS/CCR routers, Hikvision IP
camera families DS-2CD/2DE/2DF/2DY/2XC (optional leading `i`), Dahua cameras,
Hikvision NVR models DS-7xxx/8xxx/96xx, and Dahua NVR/HCVR models are imported;
other vendors, platforms, other router vendors, MikroTik models that are not
RouterOS/CCR, other MSA generations, D2700/D3610 expansion enclosures, other
camera/NVR vendors, and unsupported Hikvision or Dahua models are listed as
`unsupported`, never guessed. NetBox role `router` maps to the existing `edge`
role for MikroTik routers; role `camera` maps directly to `camera` and role
`nvr` maps directly to `nvr`. A camera with explicit reviewed NVR evidence
(`nvr`, `nvr_hostname`, `custom_fields`, or an NVR parent) creates a
`camera_links` row when both devices exist; confirmation resolves links after
all imported devices exist. A Cisco FTD model is never mapped to IOS-XE. A
primary management IP is required and its CIDR prefix is removed. More than
100 candidates produces an actionable error rather than a partial import.

**NBI-001d — Never overwrite.** Only `new` candidates are created. Existing
devices are never updated, overwritten, or disabled by an import; a hostname or
management-IP collision with a different device — including a repeated record
within the same NetBox result — is reported as a conflict and left untouched.
Collisions that appear between preview and confirmation are skipped and
reported.

**NBI-001e — Inventory only.** The import creates inventory records only. It
assigns no credential profile and never connects to, configures, or collects from
a device. Imported devices therefore have no credentials until an administrator
assigns a profile; scheduled collection skips devices without one.

**NBI-001f — Honest outcomes.** Preview and confirm results state what was and
was not done: counts per classification, created devices, and skipped records.
A confirmation that both creates devices and skips collisions is reported as
partial. If creating a row fails, the task fails and devices created before the
failure remain in inventory; the report never claims they were undone.

---

# 15. Functional requirements — Device inventory

## DEV-001 — Create device

Users with permission can create a device entry.

## DEV-002 — Edit device

Users with permission can update metadata and connection settings.

## DEV-003 — Enable/disable management

A device can be disabled from Netcomply automation without deleting it.

## DEV-003a — Device deletion (v0.10)

Devices without task or change-plan history may be hard-deleted (`DELETE
/api/v1/devices/{id}`, `device.delete` permission). The device must be
disabled first. Deletion of a device that any task target or change item
references is rejected with `409 DEVICE_HAS_HISTORY` — history (task targets,
snapshots, results) is the audit spine and is never erased to make deletion
convenient; disable such devices instead. Deletion is audited
(`device.deleted`, hostname + IP preserved in event metadata).

## DEV-004 — Test connectivity

The UI can trigger an SSH connectivity test. The Devices page also provides
**Test all connectivity** for the entire inventory, independently of the current
search results. A confirmation dialog identifies eligible devices, skips disabled
or credential-less devices, and explains that tests are read-only and use each
device's existing credential profile. The browser queues the existing per-device
connectivity tasks gradually to respect the endpoint's 30-requests-per-minute
limit. A task returned in a terminal state updates its device result immediately,
without waiting for the rest of the queue; unfinished tasks are polled while
subsequent tests continue. The live view shows the current device, elapsed time,
separate tested/checked progress bars, queue countdowns, readable states, and
per-device task links. Inventory connectivity status updates in place. Minimizing
the wizard keeps the run active and allows it to be reopened. Stopping
new requests does not claim to cancel tasks already queued. The backend remains
authoritative for permission, credential, driver, and host-key enforcement.

## DEV-005 — Device facts

Netcomply can collect and persist normalized device facts.

## DEV-006 — Tags

Devices support tags.

## DEV-007 — Site and role

Devices support a site (a first-class object managed under Settings → Sites &
Roles, referenced by `site_id`; created inline at device-entry when allowed)
and a logical role drawn from a predefined vocabulary (core, distribution,
access, edge, firewall, wireless_controller, load_balancer, storage,
out_of_band — STATES.md §4a). Unknown roles are rejected; `core` escalates
write-task risk. Sites support CRUD and appear as filter/grouping dimensions
(inventory, topology).

## DEV-008 — Search/filter

Device inventory supports search and filtering.

## DEV-009 — Status

The UI can represent last-known connection/test state without implying continuous monitoring when no recent test has occurred.

## DEV-010 — Devices without credentials

A device may exist in inventory without a credential profile (for example when
imported, see NBI-001e). Such a device is listed but is inert: it cannot run a
connectivity test or any task that opens a device connection until an
administrator assigns a credential profile, and scheduled collection skips it.

---

# 16. Functional requirements — Change planning

## PLAN-001 — No direct write from chat

Natural-language write requests must create a change plan before execution.

## PLAN-002 — Current state

Each change item should contain relevant current state.

## PLAN-003 — Proposed state

Each change item should contain the desired/proposed state.

## PLAN-004 — Reason

Each change item should show why it exists.

## PLAN-005 — Scope

A plan must identify affected devices/resources.

## PLAN-006 — Risk

The backend calculates risk and blast radius.

## PLAN-007 — Safety warnings

Plans should show warnings such as:

- detected uplink;
- trunk interface;
- port-channel membership;
- production-tagged device;
- large number of affected interfaces;
- unsupported rollback.

## PLAN-008 — Idempotency

If the requested state already exists, the plan should mark it as no change rather than proposing redundant execution.

---

# 17. Functional requirements — Approval

## APR-001 — Writes require approval

All v0.1 configuration writes require explicit user approval.

## APR-002 — Approval screen

The approval view must show:

- original request;
- resolved devices;
- number of affected devices;
- number of affected resources;
- risk level;
- current state;
- proposed state;
- reason;
- warnings;
- plan creation time;
- the exact plan version being approved;
- plan expiry time.

## APR-003 — Reject

Users can reject a plan.

## APR-004 — Approval audit

Approver identity and time are recorded.

## APR-005 — Future separation of duties

The data model should allow a future setting where users cannot approve their own changes.

This does not need to be enforced in the first milestone unless explicitly enabled.

## APR-006 — Auto-approval tiers (v0.10, delivered)

Approval is backend policy, not an architectural constant. A deployment may
configure `NETCOMPLY_AUTO_APPROVE` as a comma-separated list of capability
names whose LOW-risk plans execute without a human approval click.

Rules (enforced in `backend/app/approvals/auto_policy.py`):

1. The plan's overall risk must be LOW. HIGH/CRITICAL plans always require a human.
2. Every actionable (non-NO_CHANGE, non-BLOCKED) item's capability must be on
   the configured allow-list, must still exist in the registry, must still be
   a write, and must still be LOW risk. Any drift fails closed.
3. No targeted device may be protected.
4. The plan is still generated, persisted, and inspectable exactly like a
   human-approved one; the only difference is recorded in the audit trail as
   `task.auto_approved` with the policy basis. `approver_id` is null — a
   policy approval is never presented as a human one.
5. Default is empty: every write requires explicit approval (APR-001 remains
   the default posture; this requirement is an explicit, audited relaxation).

---

# 18. Functional requirements — Execution

## EXEC-001 — Fresh pre-check

Netcomply re-collects relevant device state after approval and immediately before applying a write.

## EXEC-002 — Stale change protection

If pre-check state no longer supports the approved plan, the item must not be blindly applied.

It should be marked as one of:

```text
STALE
SKIPPED
REQUIRES_REPLAN
```

## EXEC-003 — Device lock

Only one Netcomply write execution may mutate a specific device at a time.

## EXEC-004 — Bounded concurrency

Bulk operations use configurable bounded concurrency.

## EXEC-005 — Pre-change evidence

Capture enough state to identify what existed before execution.

## EXEC-006 — Deterministic execution

Execution is performed by capability and device-driver code, not raw LLM output.

## EXEC-007 — Verification

Each write capability must define a way to verify success where practical.

## EXEC-008 — Partial result handling

Each target/change item has an independent outcome.

## EXEC-009 — Overall status

Overall status must support at least:

```text
SUCCESS
PARTIAL
FAILED
```

## EXEC-010 — Retry

The architecture should allow failed targets to be retried later without re-running successful targets unnecessarily.

A first UI button for retry may be deferred.

## EXEC-011 — Cancellation

Tasks may be cancellable before execution and where safe during long-running work.

The system must not claim cancellation of a device operation that has already been committed.

---

# 19. Functional requirements — Verification and rollback

## VER-001 — Post-check

After a write, collect state required to verify the intended result.

## VER-002 — Verification mismatch

If the command completed but intended state is not observed, mark the item failed verification rather than successful.

## RB-001 — Capability rollback metadata

Capabilities identify whether rollback is supported.

## RB-002 — Safe inverse operation

For `interface.shutdown`, an inverse may be `interface.no_shutdown` if the pre-state proves that the interface was previously enabled.

## RB-003 — Do not fake rollback support

If a change cannot be reliably reversed, the UI/API must say rollback is unavailable.

---

# 20. Functional requirements — CLI show mode

## CLI-001 — Read-only expert command

Netcomply supports a controlled `cli.show` capability for expert users.

Example:

```text
Run show spanning-tree vlan 200 on SW01-SW05.
```

## CLI-002 — Command validation

The backend rejects commands that attempt to enter configuration mode or perform dangerous operations.

Validation must reject, at minimum:

- commands that enter configuration mode;
- command chaining or aliases designed to bypass allow-list validation;
- output modifiers that can write or exfiltrate data (for example `| redirect`, `| tee`, `| append` to local or remote destinations);
- expensive diagnostic commands such as `show tech-support` unless explicitly allowed by policy;
- `reload`, `write`, `erase`, `copy`-to-running, `debug`, and similar dangerous operations.

The v0.1 policy is an explicit allow-list of read-only commands plus platform-aware validation, not a naive "starts with show" check.

## CLI-003 — Aggregated output

Results should preserve device identity and allow raw-output viewing.

---

# 21. Functional requirements — Audit and history

## AUD-001 — Append-oriented events

Network-sensitive actions produce audit events.

## AUD-002 — Original request

Persist the original user request.

## AUD-003 — AI interpretation

Persist the final structured intent.

## AUD-004 — Plan

Persist the final approved/rejected plan.

## AUD-005 — Approval

Persist who approved/rejected and when.

## AUD-006 — Execution evidence

Persist execution results and verification results.

## AUD-007 — Search/filter

History view supports practical filters such as time, user, event type, device, and task.

## AUD-008 — Failure visibility

Failed and partial tasks remain visible in history.

---

# 22. Functional requirements — Credentials

## SEC-001 — Credential profiles

Devices reference credential profiles instead of embedding passwords.

## SEC-002 — Secret-provider abstraction

Credential retrieval is implemented behind an interface.

## SEC-003 — Encryption at rest

If secrets are stored in the Netcomply database in v0.1, they must be encrypted at rest with a key provided outside the database.

## SEC-004 — Redaction

Secrets are excluded/redacted from logs, API responses, audit records, and AI requests.

---

# 23. Functional requirements — RBAC

Initial role concepts:

```text
Viewer
Operator
Engineer
Approver
Admin
```

A minimal MVP may combine some roles, but the authorization model should support distinctions between:

- viewing network data;
- running read-only tasks;
- creating change plans;
- approving changes;
- managing inventory;
- managing credentials;
- managing users/settings.

Authorization is server-side.

---

# 24. Risk model

Each proposed change plan should calculate risk independently of the LLM.

Inputs may include:

- capability base risk;
- device role;
- device tags;
- resource type;
- resource criticality;
- number of affected devices;
- number of affected interfaces/resources;
- whether connectivity may be lost;
- whether rollback is available;
- warnings produced by pre-checks.

Initial risk labels:

```text
LOW
MEDIUM
HIGH
CRITICAL
```

Example interpretation for UI purposes only:

- LOW: small, localized, reversible change;
- MEDIUM: multiple interfaces/devices or connectivity-related action;
- HIGH: large blast radius or critical infrastructure involvement;
- CRITICAL: operation can affect core connectivity or has significant irreversible risk.

Exact scoring should be implemented and tested in backend logic rather than inferred by the UI.

---

# 25. Safety rules for interface shutdown

The first high-value write use case is interface shutdown.

Before proposing or applying a shutdown, Netcomply should gather enough evidence to detect or flag:

- interface existence;
- current admin state;
- current operational state;
- access versus trunk mode where available;
- port-channel membership;
- likely uplink status;
- explicit protected/excluded tags or metadata;
- device reachability.

If an interface is already shutdown:

```text
Result: NO_CHANGE
```

If an interface is a detected or suspected uplink, trunk, port-channel member, management interface, or a protected interface (device-level or interface-level protection), v0.1 blocks the change item as `BLOCKED`. There is no override path in v0.1; the user must adjust the request scope or the inventory protection metadata. See `CAPABILITIES.md` §6.6.

Historical down-duration logic is future functionality unless state-history collection is introduced.

The v0.1 system must not pretend that a currently disconnected port has been unused for N days unless Netcomply actually has historical evidence covering that period.

---

# 26. Task state model

The canonical task state enum is defined in `STATES.md` §3.

State transitions must be controlled by server-side workflow logic.

The API must reject invalid transitions such as approving an already completed task.

---

# 27. Change-item state model

The canonical change-item status enum is defined in `STATES.md` §8.

This allows task-level partial outcomes.

---

# 28. Normalized network models

## 28.1 Device facts

Suggested shape:

```json
{
  "hostname": "SW-ACCESS-01",
  "vendor": "cisco",
  "platform": "iosxe",
  "model": "C9200L-48P-4G",
  "os_version": "...",
  "serial_number": "...",
  "uptime_seconds": 123456
}
```

## 28.2 Interface state

Suggested shape:

```json
{
  "name": "GigabitEthernet1/0/15",
  "short_name": "Gi1/0/15",
  "admin_status": "up",
  "oper_status": "down",
  "description": "User desk",
  "mode": "access",
  "access_vlan": 100,
  "native_vlan": null,
  "speed_mbps": 1000,
  "duplex": "full",
  "is_port_channel_member": false,
  "port_channel": null,
  "is_uplink": false
}
```

The core application should consume normalized models rather than parsing Cisco text itself.

---

# 29. Data model

The canonical data model is defined in `DATA_MODEL.md`. The v0.1 entity set is:

```text
users, roles, permissions, user_roles, role_permissions
devices, device_host_keys, tags, device_tags
credential_profiles
chat_sessions, chat_messages
tasks, task_targets, task_actions, task_results
change_plans, change_items, approvals
executions, execution_steps
device_locks
snapshots
audit_events
idempotency_keys
```

Product-level expectations that the data model must satisfy:

- tasks preserve the original prompt and the final structured intent;
- resolved target lists are persisted with the task;
- write plans are versioned and immutable after approval;
- approvals reference an exact plan version;
- execution attempts are separate records from tasks;
- per-device and per-change results are stored;
- pre/post snapshots are preserved and never overwritten;
- device locks are transactional with lease/expiry;
- audit events are append-oriented;
- secrets are never stored in plaintext;
- device records carry `protected` metadata used by write-safety rules;
- credential profiles may carry an optional encrypted `enable_secret`;
- SSH host key fingerprints are persisted per device (TOFU).

---

# 30. API requirements

The initial backend exposes a versioned REST API under `/api/v1`. The canonical contract — endpoints, payloads, error envelope, pagination, idempotency, and authorization mapping — is defined in `API.md`.

Product-level requirements the API must satisfy:

- device CRUD, connectivity test, and facts refresh;
- chat sessions and messages that create tasks rather than executing inline;
- task creation, retrieval, plan, results, approve, reject, execute, cancel;
- execution and per-step progress retrieval;
- audit event listing with practical filters;
- host key inspection and explicit re-enrollment;
- pagination and filtering on all list endpoints;
- structured machine-readable errors with stable codes (STATES.md §16);
- `Idempotency-Key` support on state-changing creation endpoints.

---

# 31. Backend architecture

Recommended high-level components:

```text
FastAPI API
    ↓
Application Services
    ├── AI Intent Service
    ├── Inventory Service
    ├── Task Service
    ├── Target Resolver
    ├── Capability Registry
    ├── Planning Service
    ├── Safety/Risk Service
    ├── Approval Service
    ├── Execution Service
    ├── Audit Service
    └── Secret Service

Execution Service
    ↓
Device Driver Registry
    ↓
Cisco IOS/IOS-XE Driver
    ↓
SSH/Scrapli
```

The AI provider should not import or call device driver implementations directly.

---

# 32. Frontend architecture

Recommended frontend stack:

```text
Next.js
React
TypeScript
```

The production frontend should implement the UX demonstrated in:

```text
.\designs\mockups
```

Suggested app routes:

```text
/
/chat
/devices
/devices/[id]
/tasks
/tasks/[id]
/approvals
/history
/settings
```

Reusable UI components should include:

- sidebar/navigation;
- status badge;
- risk badge;
- task summary card;
- device table;
- interface results table;
- change plan table;
- approval controls;
- execution progress timeline;
- audit table;
- empty/error/loading states;
- confirmation dialog.

---

# 33. Detailed UI requirements

The mockup set in `./designs/mockups` also includes Login, Device Detail, Add/Edit Device, and Tasks List screens, plus loading/empty/error/partial state examples. Those screens follow the same navigation and information hierarchy as the sections below.

## 33.1 Chat / Home

Reference: Chat mockup under `./designs/mockups`.

Required elements:

- Netcomply side navigation;
- greeting/context area;
- primary natural-language input;
- suggested task shortcuts;
- conversation history/results;
- clear indicator when a request becomes a task;
- links to generated task details.

Example shortcut actions:

```text
Find unused ports
Show device info
Run a custom show command
```

## 33.2 Devices / Inventory

Reference: Devices mockup.

Required elements:

- Add Device;
- search;
- site filter;
- role filter;
- connection/status filter;
- hostname;
- management IP;
- vendor;
- type;
- site;
- status;
- action menu.

## 33.3 Task / Approval

Reference: Approval mockup.

Required tabs/sections may include:

```text
Overview
Plan
Devices
Changes
Logs
```

Required summary information:

- devices affected;
- resource/change count;
- high-risk item count;
- overall risk.

Required actions:

```text
Approve
Reject
```

## 33.4 Task Execution

Reference: Execution mockup.

Required visual states:

```text
Pre-checks
Backup/evidence capture
Applying changes
Verification
Completed
```

The UI should display progressive status and per-device logs/results.

## 33.5 Completed Task

Reference: Completed mockup.

Required summary:

- devices targeted;
- successful changes;
- failed changes;
- duration;
- original request;
- final result;
- per-change results.

## 33.6 History

Reference: History mockup.

Required filters should eventually include:

- event type;
- user;
- date range;
- task/device identifiers.

Rows should make it easy to navigate to related task/device details.

---

# 34. Security requirements

## 34.1 Authentication

The system must require authenticated users in non-development deployments.

The first implementation may use local users while preserving an abstraction for later SSO/OIDC.

## 34.2 Authorization

Permissions are enforced in backend services/routes.

## 34.3 Secret handling

Never expose secrets to:

- LLM prompts;
- browser clients;
- logs;
- audit metadata;
- exception traces returned to users.

## 34.4 Prompt injection

Network-provided text is untrusted data.

The AI layer must not treat device descriptions, banners, or output as system instructions.

## 34.5 SSH safety

Support configurable host-key behavior. Production mode should not silently accept unknown host keys without an explicit policy decision.

## 34.6 Command injection

Never construct shell commands by concatenating untrusted user input.

Device commands should be built from capability templates and validated parameters.

## 34.7 Session and API protection

Use standard protections appropriate to the authentication method, including secure cookies/tokens, CSRF considerations when relevant, and rate limits for sensitive operations.

---

# 35. Reliability requirements

## REL-001 — Timeouts

All device connections and operations have explicit configurable timeouts.

## REL-002 — Connection cleanup

Connections are closed in success and failure paths.

## REL-003 — Retries

Retries may be used for transient read/connectivity failures, but configuration commands must not be blindly retried if execution state is uncertain.

## REL-004 — Per-device persistence

For large tasks, persist results as individual devices complete so progress is not lost if a worker fails.

## REL-005 — No unbounded concurrency

Use configured connection/task concurrency limits.

## REL-006 — Crash recovery architecture

The Task model should make it possible to detect executions left in nonterminal states after process interruption.

Full distributed recovery can be later scope.

---

# 36. Non-functional requirements

## 36.1 Performance

The UI should remain responsive during network tasks.

Initial target:

- hundreds of inventory records;
- dozens of devices in a single task;
- progressive result rendering;
- bounded parallel SSH operations.

## 36.2 Scalability

The architecture should allow the task runner to move from in-process execution to external workers without changing public APIs.

## 36.3 Maintainability

- typed backend models;
- clear domain boundaries;
- device-driver abstraction;
- capability registry;
- migrations for schema changes;
- reusable frontend components;
- tests for safety-critical logic.

## 36.4 Observability

System logs should include correlating identifiers:

```text
request_id
user_id
task_id
execution_id
device_id
capability
```

Secrets must be redacted.

## 36.5 Auditability

An operator or reviewer should be able to reconstruct the decision/execution chain of a network change.

---

# 37. Failure cases Netcomply must handle

The design must explicitly support:

- unknown device hostname;
- ambiguous target selection (a selector resolving to an unexpected device set);
- unreachable device;
- DNS failure;
- connection timeout;
- SSH authentication failure;
- enable/privilege failure;
- unsupported platform;
- parser failure;
- malformed AI output;
- unsupported capability request;
- invalid capability parameters;
- insufficient permission;
- target becomes unavailable after approval;
- target state changes after approval;
- device write lock already held;
- partial multi-device failure;
- command rejection;
- connection loss during a change;
- verification failure;
- rollback failure;
- AI provider timeout/unavailability.

Each failure should produce a stable error code and a user-readable explanation where possible.

---

# 38. Acceptance criteria — First usable vertical slice

Netcomply v0.1 is considered meaningfully usable when all of the following work end-to-end.

## AC-001 — Add Cisco switch

Given valid device and credential information, a user can add a Cisco IOS/IOS-XE switch to inventory.

## AC-002 — Test connection

The user can test SSH connectivity and see a clear success/failure result.

## AC-003 — Collect facts

Netcomply can collect and normalize basic device facts.

## AC-004 — Read interfaces

Netcomply can collect and normalize interface state.

## AC-005 — Natural-language read task

When a user asks:

```text
Show me down interfaces on SW-ACCESS-01.
```

Netcomply creates a task, interprets it into a registered capability, queries the device, and displays normalized results.

## AC-006 — Natural-language write task

When a user asks:

```text
Shutdown Gi1/0/15 on SW-ACCESS-01.
```

Netcomply generates a change plan and does not modify the switch immediately.

## AC-007 — Approval

The plan shows current/proposed state and requires explicit approval.

## AC-008 — Fresh pre-check

Immediately before execution, Netcomply refreshes Gi1/0/15 state.

## AC-009 — Write lock

Netcomply acquires a device-level write lock before mutating configuration.

## AC-010 — Deterministic execution

The Cisco driver applies the registered `interface.shutdown` capability without using arbitrary LLM-generated CLI.

## AC-011 — Verify

Netcomply verifies the interface is administratively down.

## AC-012 — History

The task appears in history with original prompt, structured intent, plan, approval, execution, and verification records.

## AC-013 — Failure visibility

If SSH fails or verification fails, the user sees a clear failed result and the failure is retained in history.

## AC-014 — Mockup alignment

The main frontend screens follow the current HTML design direction stored in:

```text
.\designs\mockups
```

---

# 39. Testing requirements

## 39.1 Backend unit tests

Required coverage should include:

- Pydantic intent validation;
- capability registry;
- capability parameter validation;
- task state transitions;
- risk calculation;
- stale-state logic;
- device-lock behavior;
- normalized model parsing;
- CLI show-command validation;
- secret redaction;
- authorization rules.

## 39.2 Backend integration tests

Required flows:

- database migrations;
- device API lifecycle;
- task creation;
- approval transition;
- execution against a fake driver;
- partial multi-device result;
- audit events.

## 39.3 Frontend tests

Test:

- task status rendering;
- approval controls;
- device inventory filters;
- failure/empty/loading states;
- navigation between Chat, Devices, Tasks, Approvals, History.

## 39.4 End-to-end test

A fake/sandbox Cisco driver should support a complete end-to-end test without a production switch.

---

# 40. Implementation milestones

## Milestone 0 — Project foundation

Deliverables:

- repository structure;
- Docker Compose;
- backend service;
- frontend service;
- PostgreSQL;
- migrations;
- base configuration;
- `AGENTS.md`;
- `PRD.md`;
- mockups retained in `./designs/mockups`.

## Milestone 1 — Inventory and Cisco connectivity

Deliverables:

- device model;
- credential profile model;
- encrypted development secret provider;
- add/edit/list device APIs;
- Devices UI;
- Scrapli Cisco connection;
- connectivity test;
- `device.get_facts`;
- audit events.

## Milestone 2 — Read-only tasks

Deliverables:

- task model/state machine;
- Chat sessions/messages;
- AI provider abstraction;
- structured intent schema;
- capability registry;
- `interface.list`;
- `interface.get`;
- `cli.show` restricted mode;
- read-only task results UI.

## Milestone 3 — Planning and approval

Deliverables:

- change-plan model;
- `interface.shutdown` capability;
- safety checks;
- risk/blast-radius calculation;
- approval APIs;
- Approval UI based on mockups;
- approval audit events.

## Milestone 4 — Execution and verification

Deliverables:

- execution model;
- per-device write lock;
- fresh pre-check;
- pre-change snapshots;
- deterministic Cisco write operation;
- post-change verification;
- partial result model;
- execution progress UI;
- completed task UI;
- history/audit UI.

## Milestone 5 — Hardening

Deliverables:

- failure-mode coverage;
- bounded concurrency;
- improved retry strategy;
- RBAC refinement;
- security review;
- E2E fake-driver suite;
- structured logs;
- operational documentation.

---

# 41. Suggested first implementation backlog

A practical coding order is:

1. scaffold repository;
2. create Docker Compose with backend/frontend/PostgreSQL;
3. add SQLAlchemy/Alembic setup;
4. create Device and CredentialProfile models;
5. create device CRUD APIs;
6. implement secret-provider interface;
7. implement encrypted local secret provider;
8. implement `DeviceDriver` base interface;
9. implement Cisco IOS/IOS-XE Scrapli driver;
10. implement connection test;
11. implement `device.get_facts`;
12. implement normalized Interface model;
13. implement `interface.list`;
14. create Task state model;
15. create AI provider interface;
16. create intent Pydantic schema;
17. create capability registry;
18. implement natural-language read task;
19. build Chat UI using `./designs/mockups`;
20. build Devices UI using `./designs/mockups`;
21. implement `interface.shutdown` planning;
22. implement safety checks and risk calculation;
23. build Approval UI;
24. implement approvals;
25. implement fresh pre-check;
26. implement device write lock;
27. execute shutdown;
28. verify admin-down state;
29. persist snapshots/results;
30. build execution/completed task UI;
31. build history/audit UI;
32. add integration/E2E tests;
33. harden errors, timeouts, concurrency, and redaction.

---

# 42. Future roadmap

## v0.2 — Historical state and richer tasks

Delivered in v0.2 (this branch):

- scheduled interface state collection (in-process, per ADR-0007);
- `interface_state_current` / `interface_state_history` with `state_since`;
- `interface.unused_ports` — "down for N days" queries with explicit evidence coverage;
- retry failed targets (API + UI button);
- additional capabilities: `device.get_config`, `config.backup`, `interface.no_shutdown`, `interface.set_description`.

Still future:

- saved task templates (runbooks);
- richer inventory targeting.

## v0.3 — Runbooks

Delivered in v0.3 (this branch):

- save completed task as runbook (`POST /tasks/{id}/save-as-runbook`);
- parameterized runbooks with `{{variable}}` placeholders;
- manual launch through the standard task pipeline (`POST /runbooks/{id}/launch`);
- write runbooks produce change plans requiring approval like any write task;
- audit trail links launched tasks to their runbook.

Still future:

- runbook versioning and scheduled/policy-triggered execution.

## v0.4 — Policies

Delivered in v0.4 (this branch):

- persistent policy model (`policies`, `policy_runs`, `findings`);
- scheduled evaluation riding the collection sweep, plus manual `evaluate`;
- compliance findings with OPEN/RESOLVED drift transitions;
- approval-required remediation: one change task per affected device through
  the standard plan → approve → execute → verify pipeline (ADR-0004 unchanged);
- policy run history with remediation task linkage.

Constraints in v0.4: conditions are `interface.unused_ports`-class read
capabilities; remediation is a single write capability; remediation always
requires approval.

## AI operations interfaces and observation evidence

Netcomply provides an optional internal MCP adapter at `/mcp`, disabled by
`NETCOMPLY_MCP_ENABLED=false`. It uses the caller's existing Bearer identity
and server-side RBAC; there is no shared MCP administrator credential. Exactly
nine typed operations expose inventory, cached observations, the capability
catalog, explicit tasks/plans, already-approved execution, execution inspection,
and manual collection requests. No approval tool exists.

The adapter and the four versioned skills under `skills/netcomply/` call shared
application services. They never open device connections, accept arbitrary CLI,
receive credentials, or create an independent automation engine. Assistants can
submit an existing approved task only after a separate human approval action;
expired, superseded, or version-unbound approvals fail closed.

Scheduled/manual collection and scoped `OBSERVE` reads persist normalized facts
and interface evidence with independent attempt/success timestamps and bounded,
redacted errors. Observation responses expose freshness and partial coverage.
When a scoped read succeeds but its evidence write is lock-blocked, the read
remains successful and its observation run reports partial coverage.
Cached evidence never substitutes for a change execution's fresh pre-check.
A database singleton lease prevents overlapping inventory-wide sweeps; a
collection-owned device lock prevents collection from overlapping a write.

Still future:

- multi-capability conditions, automatic (approval-free) remediation, policy
  versioning.

## v0.5 — Multi-vendor

Implemented:

- FortiGate via REST API;
- Cisco Secure Firewall Threat Defense (FTD) via the FMC REST API (interface
  reads, interface shutdown/no-shutdown/description writes with deployment
  task wait; lab validation pending).

Potential features:

- Cisco NX-OS;
- Junos;
- additional driver/plugin framework.

## Future — Network graph

Potential sources:

- CDP;
- LLDP;
- LACP;
- STP;
- MAC tables;
- ARP/ND;
- routing neighbors.

Potential user questions:

```text
What depends on this switch?
Which ports are uplinks?
What could be affected if I reload this device?
```

## Future — Controlled automatic remediation

Automatic remediation may be introduced only after:

- stable policy evaluation;
- proven idempotency;
- mature risk classification;
- maintenance windows;
- robust rollback/evidence;
- RBAC/approval policy;
- operational trust.

---

# 43. Product metrics

Once usage exists, useful metrics include:

- tasks created per day;
- read versus change task ratio;
- AI intent parse success rate;
- unsupported intent rate;
- average task completion time;
- device connection failure rate;
- percentage of plans approved/rejected;
- partial execution rate;
- verification failure rate;
- mean time from request to approval;
- most-used capabilities;
- number of manual device logins avoided, if measurable;
- percentage of tasks initiated through Chat versus direct UI actions.

Metrics should be used to improve product quality, not to bypass safety controls.

---

# 44. Open product questions

These questions do not block the initial foundation but should be resolved as implementation progresses.

Resolved on 2026-09-23:

1. ~~Which LLM provider/API is preferred for the first deployment?~~
   **Decision:** Provider-independent adapter (see ARCHITECTURE.md §6.2). The first concrete provider is configured via environment and can be swapped without changing task logic.
2. ~~Should v0.1 support Cisco enable/secret privilege escalation explicitly?~~
   **Decision:** Yes. Credential profiles may include an optional encrypted `enable_secret`. The driver escalates when configured and required. See `DEVICE_DRIVERS.md` §7 and `DATA_MODEL.md` §12.
3. ~~What host-key verification policy is required in the target environment?~~
   **Decision:** Accept-new (TOFU) with explicit enrollment. The first successful connection stores the host key fingerprint; later mismatches fail with `HOST_KEY_MISMATCH`. See `SECURITY.md` §10 and `DEVICE_DRIVERS.md` §7.
7. ~~Should read-only `cli.show` be available to all operators or only an expert role?~~
   **Decision:** `cli.show` is a distinct RBAC permission (`cli.show`) granted explicitly by an administrator. It is not included in the default Viewer or Operator permission set. See `SECURITY.md` §6 and `CAPABILITIES.md` §6.9.
9. ~~Should approved plans expire after a configurable time to reduce stale-state risk?~~
   **Decision:** Yes. `write_plan_ttl` is configurable (default 30 minutes). Expired plans cannot execute and must be replanned. See `TASK_LIFECYCLE.md` §7 and `DATA_MODEL.md` §19.
11. ~~Should Netcomply support SSH jump hosts/bastions in the first production deployment?~~
   **Decision:** Not in v0.1. Devices must be directly reachable from the Netcomply backend. Bastion/jump-host support is deferred to a later release.

Still open:

4. Is local username/password authentication sufficient for the first deployment?
5. Which fields define sites and roles in the real network inventory?
6. Which interface patterns/descriptions should count as protected uplinks initially? (v0.1 will support configurable protected patterns; sensible defaults ship with the product.)
8. How much raw CLI output should be retained in audit history? (v0.1 default: normalized results and bounded excerpts; full configs go to snapshot storage, not audit rows.)
10. When should pre-change configuration backups be mandatory versus capability-specific?
12. What maximum default concurrency is appropriate for the user's network?
13. Which configuration change should be the second write capability after interface shutdown?

---

# 45. Decisions already made

The following decisions are considered established for v0.1 unless deliberately changed:

- Product name is **Netcomply**.
- One-time Tasks are first-class and do not require schedules or policies.
- Policies and Runbooks are separate concepts.
- The AI does not directly control devices.
- Device writes use deterministic registered capabilities.
- v0.1 focuses on Cisco IOS/IOS-XE switches over SSH.
- All v0.1 writes require explicit approval.
- State is refreshed immediately before an approved write.
- Concurrent writes to the same device must be prevented.
- Per-device and per-change results are retained.
- Partial failures are represented explicitly.
- Auditability is a core product feature, not an afterthought.
- The current frontend design reference is stored in `./designs/mockups` (`.\designs\mockups` on Windows-style paths).

---

# 46. Product definition of success for v0.1

Netcomply v0.1 succeeds when a network engineer can safely complete this workflow:

```text
Open Netcomply
    ↓
Add a Cisco switch
    ↓
Verify connectivity
    ↓
Ask a natural-language question
    ↓
Receive normalized network information
    ↓
Ask for a specific configuration change
    ↓
Inspect an explicit plan
    ↓
See its risk and affected resources
    ↓
Approve the plan
    ↓
Netcomply re-checks live state
    ↓
Netcomply applies a deterministic change
    ↓
Netcomply verifies the result
    ↓
User sees exact success/failure evidence
    ↓
The complete action remains available in History
```

If that path is reliable, understandable, and safe, the core of Netcomply exists. Schedulers, policies, additional vendors, topology intelligence, and automatic remediation can then be added as controlled extensions rather than architectural rewrites.
