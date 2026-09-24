# ADR 0003: Capability-Based Network Execution

- Status: Accepted
- Date: 2026-09-23

## Context

Netcomply must support natural-language requests while remaining deterministic and vendor-extensible.

A generic arbitrary-command execution API would make authorization and safety difficult.

## Decision

All supported network operations are represented as named capabilities.

Examples:

```text
device.get_facts
interface.list
interface.shutdown
interface.no_shutdown
config.backup
cli.show
```

Capabilities define:

- parameters,
- output schema,
- read/write classification,
- risk,
- pre-checks,
- verification,
- idempotency,
- rollback,
- authorization.

Device drivers implement capabilities.

## Consequences

Positive:

- fine-grained RBAC,
- clear safety semantics,
- vendor independence,
- testable operations,
- predictable audit.

Negative:

- adding new functionality requires implementing a capability,
- truly arbitrary network actions are intentionally constrained.

## Rejected Alternative

Expose generic `run_command` / `run_config` to the AI.

Rejected because it bypasses semantic safety controls.
