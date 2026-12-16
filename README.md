# Netcomply

Netcomply is an AI-assisted network operations and compliance platform designed to let network engineers inspect, plan, approve, execute, verify, and audit network changes using natural language.

The product goal is not to give an LLM unrestricted network access. Netcomply separates **intent interpretation** from **network execution**:

> **AI interprets intent. Netcomply validates and controls execution.**

The AI layer translates natural-language requests into structured, validated intents. Netcomply's deterministic backend resolves device targets, maps requests to supported capabilities, evaluates safety constraints, creates a change plan, requires approval when appropriate, executes through vendor-specific drivers, verifies the resulting state, and writes a complete audit trail.

---

## 1. Current Product Direction

Netcomply is being built as a network operations control plane with an AI-first interface.

A user should be able to ask:

```text
Show me every access port that is currently down on all HQ Cisco switches.
```

Netcomply should inspect the relevant devices and return normalized results.

A user should also be able to ask:

```text
Shutdown Gi1/0/15 and Gi1/0/23 on SW-ACCESS-01.
```

For a write operation, Netcomply should:

1. Interpret the request.
2. Resolve the exact devices and interfaces.
3. Generate a structured change plan.
4. Run safety checks.
5. Require approval.
6. Re-check device state immediately before execution.
7. Apply the change through the appropriate device driver.
8. Verify the resulting state.
9. Record all actions in the audit log.
10. Present the result clearly in the UI.

---

## 2. Product Philosophy

Netcomply follows several core principles.

### 2.1 Tasks are first-class

Not every request should become a policy or scheduled job.

Netcomply supports the concept of a **Task** as the default execution unit.

Examples:

```text
Show down interfaces.
Find CRC errors.
Run show spanning-tree vlan 200.
Shutdown these two ports.
Backup running-config from these switches.
```

These are one-time operations unless the user explicitly chooses to save or promote them.

Future object types include:

- **Task** — one-time execution.
- **Runbook** — saved reusable operation executed manually.
- **Policy** — persistent compliance or desired-state rule, optionally scheduled.

### 2.2 Read operations should be easy

Netcomply should make it fast to inspect network state.

### 2.3 Write operations should be deliberate

Configuration changes must be visible, reviewable, and attributable.

### 2.4 AI must not have unrestricted device access

The AI may request approved Netcomply capabilities. It must not directly open SSH sessions or invent arbitrary device commands for configuration changes.

### 2.5 Every change should be explainable

Netcomply must provide evidence:

- what the user asked,
- what the AI interpreted,
- which devices were selected,
- which changes were proposed,
- which safety checks ran,
- who approved,
- what was executed,
- whether verification succeeded,
- whether rollback occurred.

---

## 3. v0.1 Scope

The first release intentionally supports a narrow platform set.

| Area | v0.1 |
|---|---|
| Vendor | Cisco |
| Platforms | IOS / IOS-XE |
| Primary device type | Switch |
| Transport | SSH; NETCONF for IOS-XE (reads + interface writes, v0.3); RESTCONF reads for IOS-XE (v0.3); HTTPS for FortiGate and Cisco FTD (FMC REST API) |
| Authentication | Username/password initially |
| Inventory | Yes |
| Natural-language chat | Yes |
| One-time tasks | Yes |
| Read-only inspection | Yes |
| Configuration changes | Yes |
| Approval workflow | Yes |
| Verification | Yes |
| Audit history | Yes |
| Policies | Yes (manual + scheduled evaluation, approval-gated remediation) |
| Scheduler | Yes (policy evaluation; facts/interface observation collection) |
| Internal MCP | Optional inbound `/mcp`; disabled by default; authenticated, RBAC-enforced, nine typed tools |
| Outbound MCP | Admin-registered Streamable HTTP observations; exact tool allowlist, Admin-only MCP permissions by default; no device driver/control |
| AI workflow skills | Inspection, troubleshooting, planning, approved execution |
| Automatic remediation | No (remediation tasks always require approval) |
| FortiGate | Reads + interface/address-object writes (REST monitor API, v0.2) |
| Cisco FTD | Reads + interface shutdown/description writes via FMC REST API (lab validation pending) |
| NETCONF / RESTCONF | Yes for IOS-XE (NETCONF reads + interface writes, RESTCONF reads — v0.3) |
| Topology graph | Yes (CDP/LLDP-derived) |

The first end-to-end milestone is:

```text
Add Cisco switch
    ↓
Test SSH connectivity
    ↓
Get device facts
    ↓
List interfaces
    ↓
Create task from natural language
    ↓
Produce structured intent
    ↓
Generate change plan
    ↓
Require approval
    ↓
Run fresh pre-check
    ↓
Lock target device
    ↓
Execute change
    ↓
Verify result
    ↓
Write audit trail
    ↓
Show final status in UI
```

---

## 4. UI Mockups

The current Netcomply HTML design mockups are stored in:

```text
.\designs\mockups
```

That folder is the current visual and interaction source of truth for the prototype UI.

It contains the mockups for the main v0.1 screens, including:

- Chat / Home
- Devices / Inventory
- Task Change Plan / Approval
- Task Execution
- Completed Task
- History / Audit Log

When implementing frontend work:

1. Start from the layouts and interaction patterns in `.\designs\mockups`.
2. Preserve the overall information architecture unless a documented product decision changes it.
3. Convert static HTML elements into reusable application components rather than copying markup directly across pages.
4. Use the mockups as product guidance, not as a reason to duplicate hard-coded prototype data.
5. Any intentional UI deviation should be documented in the pull request or an ADR if it changes product behavior.

---

## 5. Recommended Technology Stack

### Backend

- Python
- FastAPI
- Pydantic
- SQLAlchemy
- Alembic
- PostgreSQL

### Network connectivity

- Scrapli for SSH CLI connectivity.
- Optional Nornir integration later for inventory/task execution helpers.
- Vendor-native APIs when future platforms require them.

### Frontend

- React
- Next.js
- TypeScript

### AI

- Provider-independent AI adapter.
- Strict structured output.
- Versioned intent schema.
- No direct device credentials exposed to the model.

### Deployment

Initial:

```text
Docker Compose
```

Future:

```text
Container orchestration / Kubernetes
Distributed workers
HA database
External secrets platform
```

---

## 6. Repository Layout

Recommended project structure:

```text
netcomply/
├── AGENTS.md
├── PRD.md
├── README.md
├── ARCHITECTURE.md
├── STATES.md
├── SECURITY.md
├── CAPABILITIES.md
├── DEVICE_DRIVERS.md
├── TASK_LIFECYCLE.md
│
├── designs/
│   └── mockups/
│       ├── index.html
│       ├── login.html
│       ├── chat.html
│       ├── devices.html
│       ├── device-detail.html
│       ├── add-device.html
│       ├── tasks.html
│       ├── approval.html
│       ├── execution.html
│       ├── completed.html
│       ├── history.html
│       └── styles.css
│
├── backend/
│   ├── app/
│   │   ├── api/
│   │   ├── ai/
│   │   ├── approvals/
│   │   ├── audit/
│   │   ├── capabilities/
│   │   ├── credentials/
│   │   ├── database/
│   │   ├── devices/
│   │   ├── execution/
│   │   ├── inventory/
│   │   ├── models/
│   │   ├── planning/
│   │   ├── safety/
│   │   ├── tasks/
│   │   └── main.py
│   ├── migrations/
│   └── tests/
│
├── frontend/
│   ├── src/
│   └── tests/
│
├── docs/
│   └── adr/
│
├── docker/
├── docker-compose.yml
├── .env.example
└── README.md
```

---

## 7. Core Concepts

### 7.1 Device

A managed network device.

Important fields include:

```text
hostname
management_ip
vendor
platform
model
os_version
device_type
role
site
location
tags
transport
credential_profile
enabled
```

### 7.2 Capability

A controlled operation Netcomply knows how to perform.

Examples:

```text
device.get_facts
device.get_config
interface.list
interface.get
interface.shutdown
interface.no_shutdown
interface.set_description
vlan.list
vlan.create
vlan.assign_interface
config.backup
cli.show
```

Capabilities define the supported execution contract between intent interpretation and device drivers.

### 7.3 Task

A one-time request.

Task classes:

- `OBSERVE`
- `PLAN`
- `CHANGE`
- `VERIFY`

### 7.4 Change Plan

A deterministic description of what Netcomply intends to change before execution.

### 7.5 Execution

A concrete attempt to apply an approved change plan.

### 7.6 Snapshot

A representation of relevant network state captured before or after an operation.

### 7.7 Audit Event

An immutable record of an important user or system action.

---

## 8. Primary Workflow

### Read-only example

```text
User:
Show me all down access ports on HQ switches.
```

Flow:

```text
Chat
→ Intent interpretation
→ Target resolution
→ Capability validation
→ interface.list
→ Cisco driver
→ SSH read commands
→ Normalized results
→ UI response
→ Audit event
```

### Change example

```text
User:
Shutdown Gi1/0/15 on SW-ACCESS-01.
```

Flow:

```text
Chat
→ Intent interpretation
→ Target resolution
→ Capability validation
→ Change planning
→ Safety checks
→ Awaiting approval
→ Approval
→ Fresh pre-check
→ Device lock
→ Pre-change snapshot
→ Execution
→ Verification
→ Post-change snapshot
→ Audit log
→ Final result
```

---

## 9. Development Priorities

Implement in this order:

1. PostgreSQL and migrations.
2. Inventory model.
3. Credential abstraction.
4. Cisco IOS/IOS-XE SSH driver.
5. `device.get_facts`.
6. `interface.list`.
7. Task model.
8. AI intent schema and provider adapter.
9. Change planner.
10. `interface.shutdown`.
11. Approval workflow.
12. Fresh pre-check.
13. Device locking.
14. Verification.
15. Audit logging.
16. Frontend implementation using `.\designs\mockups`.

Do not start by implementing a scheduler, multi-vendor platform, topology engine, or automatic remediation.

---

## 9a. Internal AI operations interfaces

The optional `/mcp` Streamable HTTP endpoint uses the same per-user Bearer JWT
and RBAC as the HTTP API. It is disabled by default and exposes only nine typed
operations for inventory/observations, capability discovery, explicit tasks and
plans, already-approved execution, execution inspection, and collection. It does
not expose approval, credentials, arbitrary CLI, or direct device access.

Four versioned skills in `skills/netcomply/` define device inspection, interface
troubleshooting, change planning, and approved-change execution. Cached
observations include timestamps and staleness; they never replace fresh write
pre-checks. Scheduled collection persists independent facts/interface evidence
under one database-backed sweep lease and existing device locks. See `API.md`
§18a, `ARCHITECTURE.md` §6.2a, §6.2c, and `.env.example` for configuration.

### 9b. Outbound MCP observations

Admins can register external Streamable HTTP MCP servers at **Settings → MCP
Connections**. HTTPS is required outside development; an optional Bearer token
is encrypted and write-only. The exact-name `allowed_tools` list is empty by
default and an empty list allows none. `mcp.read`, `mcp.manage`, and
`mcp.invoke` govern list/discovery, registration management, and invocation;
only Admin has them by default.

Discovery returns all tools with `allowlisted` and `discovered_total`. Only
allowed tools enter chat or can invoke. The backend canonicalizes `mcp:SERVER/TOOL`
aliases to fixed `external.mcp.invoke` values containing registry UUID and a
pinned name/description/schema hash, revalidates everything before one call,
and records a normal read task with a null-device MCP target. Bounded/redacted
text and structured JSON remain untrusted `mcp_observation` evidence, never
instructions or device actions. There is no device plan/driver/approval/
rollback, arbitrary CLI, stdio/subprocess, OAuth, resources/media/elicitation,
or agent follow-up. MCP cannot guarantee read-only behavior, so allowlist only
tools trusted as observations. Outbound is independent of inbound `/mcp`, which
stays disabled by default. Canonical details: `API.md` §18b,
`ARCHITECTURE.md` §6.2b, `CAPABILITIES.md` §7a, `SECURITY.md` §15b,
`TASK_LIFECYCLE.md` §3a, and `DATA_MODEL.md` §16a.

---

## 10. Development

### Backend

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\pip install -e ".[dev]"
```

Commands (from `backend/`):

```text
Test:      .\.venv\Scripts\python -m pytest tests           # unit + integration (integration needs Docker)
Integration without a Docker client:
           $env:NETCOMPLY_TEST_POSTGRES_URL='postgresql+psycopg2://netcomply:netcomply@localhost:5432/netcomply_test'
           .\.venv\Scripts\python -m pytest tests/integration
           # create the database once: docker compose exec db createdb -U netcomply netcomply_test
Unit only: .\.venv\Scripts\python -m pytest tests/unit
Lint:      .\.venv\Scripts\ruff check app tests
Migrate:   .\.venv\Scripts\alembic upgrade head
Dev API:   .\.venv\Scripts\uvicorn app.main:app --reload
Inbound MCP: set NETCOMPLY_MCP_ENABLED=true; connect an authenticated client to /mcp
```

### Full stack (Docker)

```powershell
cp .env.example .env   # then set NETCOMPLY_SECRET_ENCRYPTION_KEY
docker compose up -d --build
```

Generate the secret keys with:

```text
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

The backend container runs `alembic upgrade head` automatically on start, seeds the
default RBAC roles/permissions, and creates the initial admin user. Authentication
is required by default (`NETCOMPLY_AUTH_REQUIRED=true`); in development the initial
credentials are `admin` / `netcomply-dev` (override with `NETCOMPLY_ADMIN_PASSWORD`).
Every API call requires `Authorization: Bearer <token>` from `POST /api/v1/auth/login`.

### Frontend

```powershell
cd frontend
npm install
npm run dev          # dev server on :3000
npm run build        # type-check + production build
npx vitest run       # unit tests
npx playwright test  # E2E against the live stack (needs: compose up + playwright install chromium)
```

The dev server proxies `/api/*` to `http://localhost:8000` (override with `NETCOMPLY_API_URL`).
`docker compose up -d --build` also builds and serves the frontend on :3000.

### Dev mode when Docker bridge NAT is broken

If containers can't reach external hosts (devices, registries), run the app
processes on the host and keep only Postgres in Docker:

```powershell
docker compose up -d db
# backend (loads .env; DB via published port)
.\backend\.venv\Scripts\python -m uvicorn app.main:app --host 0.0.0.0 --port 8000  # from backend/
# frontend (bakes localhost:8000 by default)
npm start   # from frontend/, after npm run build
```

Everything works in this mode: backend → devices via host networking,
frontend → host backend, backend → Postgres via localhost:5432.

### AI provider

The default `mock` provider is a deterministic pattern-matcher for development and
tests. A real OpenAI-compatible provider (OpenAI, Azure, vLLM, Ollama, LiteLLM)
is configured via:

```text
NETCOMPLY_AI_PROVIDER=openai
NETCOMPLY_AI_API_KEY=...
NETCOMPLY_AI_BASE_URL=https://api.openai.com/v1   # or your compatible endpoint
NETCOMPLY_AI_MODEL=gpt-4o-mini
```

The provider's output passes through the identical validation pipeline as the mock
(schema → capability allow-list → parameters → RBAC → safety).

### Development without lab hardware

Register devices with `vendor: "fake"`, `platform: "fake"` to exercise the full
stack (inventory, connectivity test, facts, TOFU host key enrollment) against the
built-in fake driver — no Cisco device required.

---

## 11. Documentation Map

Read these files before making major architectural changes:

### `PRD.md`

Product requirements and product behavior.

### `AGENTS.md`

Rules for AI coding agents and contributors working on the repository.

### `ARCHITECTURE.md`

System components, boundaries, flows, ownership, and architectural constraints.

### `STATES.md`

Canonical state machines and enums (task, plan, item, execution, risk, error codes). The single source of truth for status values.

### `SECURITY.md`

Security model, credential handling, authorization, audit requirements, and LLM-specific threats.

### `CAPABILITIES.md`

Definition of Netcomply capabilities and how new capabilities must be designed.

### `DEVICE_DRIVERS.md`

Vendor adapter architecture and driver implementation contract.

### `TASK_LIFECYCLE.md`

Task states, transitions, approval rules, retry semantics, stale-state handling, and execution behavior.

---

## 12. Architecture Rule

This rule is non-negotiable:

```text
AI does not control network devices.

AI describes intent.
Netcomply validates intent.
Netcomply plans changes.
Netcomply enforces safety.
Netcomply executes through trusted drivers.
Netcomply verifies results.
```

Any code path that bypasses this separation should be considered an architectural defect.

---

## 13. Definition of a Successful v0.1

Netcomply v0.1 is successful when a network engineer can:

1. Add a Cisco IOS/IOS-XE switch.
2. Test connectivity.
3. Ask a natural-language question about interfaces.
4. Receive trustworthy normalized results.
5. Ask Netcomply to change one or more interfaces.
6. Review the proposed change.
7. Approve or reject the change.
8. Observe execution progress.
9. Receive verification results.
10. Review a complete audit trail.

Only after this flow is stable should development expand toward historical state, reusable runbooks, policies, scheduling, additional vendors, or automatic remediation.
