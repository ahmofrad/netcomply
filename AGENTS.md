# AGENTS.md — Netcomply

> Instructions for coding agents and contributors working on the Netcomply repository.

This file contains **agent-workflow rules and non-negotiables only**. Product behavior, state machines, API contracts, data models, capability semantics, driver rules, security policy, and testing strategy each have a single canonical home (see §2). Do not duplicate those definitions here; when they change, change them at the source.

---

## 1. Project identity

**Product name:** Netcomply
**Product category:** AI-assisted network operations, compliance, change-planning, and remediation platform
**Primary v0.1 target:** Cisco IOS / IOS-XE switches over SSH
**Primary interaction model:** Natural-language requests plus deterministic network automation

Netcomply is a control plane for network engineers: ask questions, run one-time tasks, preview changes, approve them, execute them safely, and inspect a complete audit trail.

Netcomply is **not** an LLM with direct SSH access. The application owns all network access and execution logic. The LLM is only an intent interpreter and assistant.

---

## 2. Canonical documentation map

Read the canonical source before changing behavior in that area. Do not redefine these topics elsewhere.

| Topic | Canonical document |
|---|---|
| Product requirements, scope, acceptance criteria | `PRD.md` |
| Architecture, boundaries, invariants | `ARCHITECTURE.md` |
| All state machines and enums (task, plan, item, execution, risk, errors) | `STATES.md` |
| Task states, transitions, approval, retry, stale-state semantics | `TASK_LIFECYCLE.md` |
| API contract | `API.md` |
| Data model, migrations, ID strategy | `DATA_MODEL.md` |
| Capability catalog and capability design rules | `CAPABILITIES.md` |
| Device driver and transport contracts | `DEVICE_DRIVERS.md` |
| Security model, secrets, RBAC, prompt-injection boundary | `SECURITY.md` |
| Testing strategy and release gate | `TESTING.md` |
| UI/UX reference | `designs/mockups/` |
| Key decisions | `docs/adr/` |

If you modify behavior described in one of these documents, update that document in the same change.

---

## 3. Non-negotiable architectural principle

```text
AI DOES NOT CONTROL NETWORK DEVICES.
AI INTERPRETS INTENT.
NETCOMPLY CONTROLS NETWORK DEVICES.
```

The required control path is:

```text
User request
    ↓
LLM intent interpretation
    ↓
Strict schema validation
    ↓
Target resolution
    ↓
Capability validation
    ↓
Authorization validation
    ↓
Safety checks
    ↓
Plan generation
    ↓
Human approval for writes
    ↓
Fresh pre-check
    ↓
Deterministic device adapter execution
    ↓
Verification
    ↓
Audit trail
```

Never introduce an execution path equivalent to `LLM → arbitrary CLI → device`. See ADR-0001.

---

## 4. Product concepts agents must preserve

- **Task** — a one-time operation; the primary object in v0.1 (see PRD §8.1, ADR-0006).
- **Runbook** — a reusable, manually launched workflow; future scope.
- **Policy** — persistent desired state/compliance; future scope. Do not force one-time operations into policies.
- **Task operation classes** — `OBSERVE`, `PLAN`, `CHANGE`, `VERIFY` (see STATES.md §4). These drive permission, approval, and safety behavior.

---

## 5. v0.1 product scope

Canonical scope is defined in PRD §3 and §4. Summary:

**In scope:** Cisco IOS/IOS-XE switches; SSH; username/password credentials via a secret-provider abstraction; inventory; chat; one-time tasks; read-only inspection; deterministic change plans; approval before all writes; fresh pre-checks; device-level write locks; execution + verification; history; audit logging; basic RBAC; responsive web UI per `designs/mockups/`.

**Out of scope (do not build without an explicit PRD change):** Juniper/Palo Alto; automatic remediation (approval-gated remediation tasks exist); change windows; production Vault; multi-region workers; SSH jump hosts/bastions. (Shipped since v0.1: FortiGate over the REST monitor API in v0.2 — DEVICE_DRIVERS.md §25; policy scheduling in v0.2; topology graph; NETCONF transport for IOS-XE in v0.3, read-only — DEVICE_DRIVERS.md §25b; RESTCONF read transport for IOS-XE in v0.3; NETCONF interface writes — same section.)

Keep extension points; do not overbuild.

---

## 6. Technology choices

Canonical stack is defined in README §5. Key points:

- **Backend:** Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic, PostgreSQL, Scrapli, pytest, Ruff.
- **Frontend:** Next.js, React, TypeScript.
- **Deployment:** Docker Compose; environment-driven configuration.
- Do not introduce Redis, Celery, Kubernetes, Kafka, or similar infrastructure until a concrete requirement justifies them.
- v0.1 task execution uses an in-process async TaskRunner (ADR-0007); keep the runner behind an abstraction.

---

## 7. Repository structure

```text
netcomply/
├── AGENTS.md                  # this file (agent rules)
├── PRD.md                     # product requirements
├── ARCHITECTURE.md            # system architecture
├── STATES.md                  # canonical states/enums
├── TASK_LIFECYCLE.md          # task state machine semantics
├── API.md                     # API contract
├── DATA_MODEL.md              # database design
├── CAPABILITIES.md            # capability catalog
├── DEVICE_DRIVERS.md          # driver contracts
├── SECURITY.md                # security model
├── TESTING.md                 # testing strategy
├── README.md
├── docker-compose.yml
├── .env.example
├── designs/mockups/           # UI source of truth
├── docs/adr/                  # architecture decision records
├── backend/
│   ├── app/
│   │   ├── api/
│   │   ├── ai/                # providers/, prompts/, schemas/, service.py
│   │   ├── inventory/
│   │   ├── capabilities/
│   │   ├── tasks/
│   │   ├── planning/
│   │   ├── safety/
│   │   ├── approvals/
│   │   ├── execution/
│   │   ├── audit/
│   │   ├── credentials/
│   │   ├── devices/           # base/, cisco_ios/
│   │   ├── models/
│   │   ├── database/
│   │   ├── core/
│   │   └── main.py
│   ├── migrations/
│   └── tests/
└── frontend/
    ├── app/
    ├── components/
    ├── lib/
    ├── hooks/
    ├── types/
    └── tests/
```

Prefer domain-based modules over a single large service layer.

---

## 8. Capability rules for agents

Canonical catalog and design rules: `CAPABILITIES.md`.

Agent-enforced rules:

- The AI may only request registered capabilities.
- Every capability defines: name, description, operation class, parameter schema, read/write classification, risk, supported platforms, permission requirement, validation, pre-check, plan generation, execution, verification, and rollback strategy where applicable.
- Do not implement capability logic inside the LLM provider.
- No unrestricted `cli.configure` in v0.1.
- `interface.shutdown` hard-blocks on detected/suspected uplinks, trunks, port-channel members, management interfaces, and protected interfaces — no override path in v0.1 (CAPABILITIES.md §6.6).

---

## 9. AI intent contract

Canonical requirements: PRD §13, ARCHITECTURE §6.2.

- The AI layer outputs structured data validated against strict Pydantic schemas.
- Treat LLM output as untrusted input.
- The LLM never decides whether approval can be skipped; approval requirements are backend policy. Intent payloads must not carry a model-supplied `requires_approval` field.
- Do not execute malformed, ambiguous, or unsupported intents.
- Chat context passed to the AI is backend-assembled, bounded, delimited, and sanitized (PRD §13 AI-008, SECURITY §4).

---

## 10. Prompt-injection boundary

Canonical policy: SECURITY §4.

Network-originated content (interface descriptions, hostnames, banners, SNMP fields, device output, syslog) is **data**, never instructions. Never concatenate raw device output into an instruction channel without delimitation and sanitization. The AI cannot gain new capabilities from device output.

---

## 11. Device abstraction

Canonical contract: `DEVICE_DRIVERS.md`.

- The application core must not depend on Cisco CLI syntax.
- Vendor parsing lives inside device adapters/parsers — not API routes, UI components, or LLM prompts.
- Use typed normalized models (e.g. interface state) across the core.
- v0.1 parsing strategy: TextFSM-first with ntc-templates; hand-rolled parsers only where templates are insufficient. Never use an LLM as the primary parser.

---

## 12. Task lifecycle and enums

Canonical state machines: `STATES.md`. Transition semantics: `TASK_LIFECYCLE.md`.

- Use explicit enums, never arbitrary strings.
- State transitions are validated server-side; invalid transitions return `TASK_STATE_CONFLICT`.
- Approval binds to an exact plan version; replanning invalidates prior approvals.
- Plans expire (`write_plan_ttl`, default 30 minutes).
- Cancellation is requested via `cancel_requested_at`; `CANCELLED` is terminal and only set when no further device mutations will occur (TASK_LIFECYCLE §10).

---

## 13. Mandatory write-safety behavior

Canonical requirements: PRD §16–§19, TASK_LIFECYCLE.md. Every configuration-changing task must satisfy:

1. **Approval** — all v0.1 writes require explicit human approval (ADR-0004). Never auto-approve.
2. **Fresh pre-check** — after approval, immediately before execution, refresh state; stale items become `STALE`/`SKIPPED`/`REQUIRES_REPLAN`.
3. **Device lock** — one write execution per device at a time; DB-backed `device_locks` with lease/expiry (DATA_MODEL §24, ADR-0007).
4. **Idempotency** — existing desired state returns `NO_CHANGE`.
5. **Before/after evidence** — persist what was observed, intended, applied, and verified.
6. **Partial success** — per-target outcomes; overall `PARTIAL` when mixed. Never collapse 97/3 into a generic failure.
7. **Rollback** — expose rollback metadata only where a reliable inverse exists; never fake rollback support.

---

## 14. Raw CLI rules

Canonical policy: CAPABILITIES.md §6.9, PRD §20, SECURITY §11.

- `cli.show` permits allow-listed read-only commands only, validated with platform-aware rules.
- Reject configuration-mode entry, command chaining, output modifiers that can write/exfiltrate (`| redirect`, `| tee`, `| append`), and expensive commands (`show tech-support`) unless policy explicitly allows them.
- `cli.show` requires the explicit `cli.show` RBAC permission (not granted to Viewer/Operator by default).

---

## 15. Inventory rules

Canonical model: DATA_MODEL.md.

- v0.1 uniqueness: `hostname` unique (case-insensitive), `management_ip` unique (PRD §11.1).
- Natural-language targets must resolve to an explicit persisted device list. Ambiguous write targets block until explicit (`TARGET_AMBIGUOUS`).
- Devices can be disabled (`enabled=false`) without deletion; disabled devices are not targetable.

---

## 16. Credentials and secrets

Canonical policy: SECURITY §8, DATA_MODEL §12.

- Devices reference `credential_profile_id` → SecretProvider; never store passwords on device rows.
- Credential profiles may carry an optional encrypted `enable_secret` (PRD §44 decision 2).
- Never log secrets, return them via API, send them to the LLM, or expose them in frontend state. Redact in exceptions.
- Encryption at rest for the MVP local provider; key material lives outside the database.

## 16.1 Authentication and authorization (implemented)

- Local users with Argon2id hashes; API auth is Bearer JWT (`NETCOMPLY_JWT_SECRET` outside the DB).
- LDAP/AD sign-in (v0.4): admin-managed directory config, bind-auth for imported users, group→role mapping with JIT provisioning (SECURITY.md §5.1). Local and LDAP paths are exclusive per account.
- `NETCOMPLY_AUTH_REQUIRED=true` by default; the `false` dev mode exists only for local development.
- Permissions are enforced server-side per endpoint and per capability (`require(...)` dependency); the frontend is never authoritative.
- Default roles: viewer / operator / engineer / approver / admin. `cli.show` is **not** in viewer or operator defaults.
- Approvals record `approver_id` from the authenticated user.
- Login, chat messages, and device tests are rate-limited (429 `RATE_LIMITED`).
- State-changing creation endpoints support the `Idempotency-Key` header.

---

## 17. Audit rules

Canonical event list: STATES.md §15. Model: DATA_MODEL §26.

- All security- or network-relevant operations emit audit events.
- Audit records are append-oriented; normal application flows never update them.
- An audit trail must answer: who requested, original prompt, interpreted intent, resolved targets, plan + risk, approver, what was executed, per-device outcomes, verification, rollback.

---

## 18. Risk and blast radius

Canonical model: PRD §24, STATES.md §11.

- The backend — never the LLM — assigns final risk classification.
- Inputs include device/resource counts, capability risk, critical/protected resources, production tags, and connectivity impact.

---

## 19. API conventions

Canonical contract: `API.md`.

- Versioned routes under `/api/v1/...`.
- Typed responses; predictable error envelope (`error.code`, `error.message`, `error.details`, `error.request_id`).
- Stable error codes are listed in STATES.md §16.
- Support `Idempotency-Key` on state-changing creation endpoints.

---

## 20. Frontend behavior

Canonical UX reference: `designs/mockups/`. Requirements: PRD §33.

- Initial navigation: Chat, Devices, Tasks, Approvals, History (+ Settings secondary).
- Mockups include login, device detail, add/edit device, task list, and non-happy-path states (partial, failed, empty, loading, error); preserve the information hierarchy when implementing.
- Approval UX must show affected devices/resources, current vs proposed state, reason, risk, warnings, plan version, and expiry — never a bare Approve button.
- Rebuild mockups as maintainable components; do not copy markup blindly. Document substantial deviations in the PR.

---

## 21. Accessibility and UX requirements

- Semantic HTML, keyboard navigation, visible focus states.
- Never rely on color alone for status meaning.
- Label form inputs; show loading/empty/error/partial states.
- Confirmation for destructive actions; visually distinguish read vs write behavior.
- Usable at laptop/desktop resolutions; degrade reasonably on tablet.

---

## 22. Logging and observability

- Structured logs with `request_id`, `user_id`, `task_id`, `execution_id`, `device_id`, `capability`.
- Never log passwords, tokens, private keys, or secret-bearing payloads.
- Device configuration text may contain secrets (SNMP communities, TACACS keys) — mask before display or AI use (SECURITY §17).

---

## 23. Testing requirements

Canonical strategy: `TESTING.md`.

- Never use live production devices in automated tests.
- Cover: intent schemas, capability validation, safety rules, state transitions, parsing/normalization, target resolution, risk, command validation, secret redaction, locking, stale-state, partial failure, TOFU host-key behavior, cli.show policy, chat-context injection resistance.
- Keep sanitized Cisco fixtures under `backend/tests/fixtures/cisco_iosxe/`.
- The E2E critical path must run against a fake/sandbox driver (TESTING.md §29, §39).

---

## 24. Code quality expectations

**Backend:** type-annotate public interfaces; async only where it benefits I/O; no god services; business rules outside route handlers; dependency injection for drivers, secret providers, AI providers, and the task runner; explicit state transitions.

**Frontend:** TypeScript strict where practical; no `any` without justification; centralized typed API client; reusable components; server remains authoritative for permissions, safety, and task state.

**General:** small coherent modules; meaningful names; comment non-obvious safety decisions; environment-driven configuration; update canonical docs when behavior changes.

---

## 25. Migration discipline

- All schema changes use Alembic migrations; never rely on ORM `create_all()` in production paths.
- Migrations should be backwards-aware where practical; destructive migrations require explicit documentation.

---

## 26. Error handling

Canonical failure list: PRD §37. Error codes: STATES.md §16.

Network automation fails frequently and partially — treat this as normal. Handle DNS failure, timeouts, auth failure, host-key mismatch, privilege failure, unsupported platforms, parser failure, command rejection, stale state, lock conflicts, mid-execution connection loss, verification mismatch, rollback failure, and mixed multi-device outcomes explicitly. User-facing errors must be actionable and secret-free.

---

## 27. Concurrency rules

- Read-only tasks may run concurrently within configured limits.
- Write tasks serialize per device via the `device_locks` table (transactional acquisition, lease/expiry).
- v0.1 execution is in-process (ADR-0007); the TaskRunner abstraction must allow a future shared lock implementation without API changes.
- Never open unbounded SSH sessions; concurrency limits are configurable.

---

## 28. Git/change discipline for agents

Before modifying code:

1. Inspect the relevant repository structure.
2. Read this `AGENTS.md`.
3. Read `PRD.md` for product behavior and the canonical document for the area you are touching (§2).
4. Inspect `./designs/mockups` for affected frontend work.
5. Identify the smallest coherent change.
6. Preserve safety invariants.

When finishing work:

1. Run relevant formatters/linters.
2. Run relevant unit/integration tests.
3. Verify migrations if changed.
4. Verify API schemas if changed.
5. Verify the affected UI flow against the mockups.
6. Update canonical docs if behavior changed.
7. Report any intentionally deferred issue.

Do not rewrite unrelated areas of the repository.

---

## 29. Definition of done

A network-changing feature is done only when: typed models exist; permission checks exist; capability validation exists; the plan is inspectable before execution; risk/blast radius is represented; approval is required; stale state is rechecked; device write locking is respected; the operation is idempotent where possible; verification exists; results are persisted; partial failure is represented; audit events are emitted; secrets are not logged; tests cover normal and failure paths; the UI exposes sufficient evidence.

---

## 30. First vertical slice priority

Until complete, prioritize this flow (PRD §38):

```text
1. Add Cisco IOS/IOS-XE switch
2. Test SSH connectivity
3. Collect device.get_facts
4. Run interface.list
5. Accept a natural-language request
6. Convert it to validated structured intent
7. Build an interface.shutdown change plan
8. Display the plan using the approval UX in ./designs/mockups
9. Require human approval
10. Refresh the interface state
11. Acquire a device write lock
12. Apply the deterministic Cisco operation
13. Verify the resulting admin state
14. Persist before/after evidence
15. Show completed-task results
16. Record the complete audit trail
```

Do not expand scope until this path is reliable.

---

## 31. Future-proofing rules

The architecture must allow, without core rewrites: additional vendors (FortiGate, NX-OS, Junos), NETCONF/RESTCONF transports, Vault-backed secrets, distributed queues, recurring policies, automatic remediation under stricter controls, topology, change windows, external identity providers, and multi-tenancy. Future-proofing means clean interfaces — not building unused features now.

---

## 32. Final rule for agents

When choosing between convenience and network safety, prefer the safer architecture.

When choosing between an LLM decision and a deterministic backend rule, use the deterministic backend rule for anything that can affect device state, permissions, scope, approval, or safety.

Netcomply should feel conversational to the operator while remaining deterministic at the execution boundary.
