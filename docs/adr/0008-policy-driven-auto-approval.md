# ADR-0008: Policy-driven auto-approval for LOW-risk write capabilities

Date: 2026-11-29
Status: Accepted (v0.10)

## Context

ADR-0004 fixed the v0.1 rule: every configuration write requires explicit
human approval. That rule made the first release defensible, but at scale it
produces friction that trains operators to approve without reading. The
majority of day-to-day writes on non-production devices are trivial
(`interface.set_description`, `interface.clear_counters`), and each one costs
the approver a context switch for zero risk reduction.

Approval is backend policy by design (PRD §13 AI-006): the LLM never decides
whether approval is required. That same policy layer can *relax* the
requirement deterministically — as long as the relaxation is explicit,
audited, and fails closed.

## Decision

Introduce `NETCOMPLY_AUTO_APPROVE` (default: empty = ADR-0004 behavior) — a
comma-separated list of capability names whose change plans execute without a
human approval click, subject to ALL of:

1. the plan's overall risk is LOW;
2. every actionable item's capability is on the allow-list AND still
   registered as a write AND still LOW risk (registry drift fails closed);
3. no targeted device is protected;
4. at least one actionable item exists (all-NO_CHANGE plans short-circuit to
   SUCCESS before approval either way).

Auto-approval happens in the runner immediately after planning, through
`AutoApprovalPolicy` (`backend/app/approvals/auto_policy.py`), and submission
mirrors `ExecutionSubmissionService.submit_approved`'s invariants (task
APPROVED, plan APPROVED, no active execution).

## Invariants preserved

- Plans are still generated, persisted, versioned, TTL-bound, and inspectable
  before execution — the operator sees the same plan, just without clicking.
- Fresh pre-check, device write locks, staleness detection, partial-success
  aggregation, and audit coverage are unchanged; the execution path is
  byte-identical to a human-approved one.
- The audit trail records `task.auto_approved` with the policy basis, and the
  `Approval` row carries a null `approver_id` — a policy approval is never
  presented as a human one.
- HIGH/CRITICAL capabilities and protected devices can never be allow-listed
  into auto-approval; the policy re-checks the registry rather than trusting
  the config string.

## Consequences

- Operators get zero-click execution for genuinely trivial changes on
  non-protected devices.
- The default posture remains "every write requires approval"; enabling
  auto-approval is an explicit deployment decision recorded in configuration.
- A future per-role or per-tag extension (e.g. auto-approve only for the
  engineer role, or only for devices tagged `lab`) can extend
  `AutoApprovalPolicy.evaluate` without changing the submission path.
- Rejected alternative: auto-approving by risk alone (without a capability
  allow-list) — rejected because risk classification is coarse-grained and a
  single misclassified capability would silently widen the policy.
