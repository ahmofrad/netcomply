# ADR 0006: Tasks Are the Primary Execution Unit

- Status: Accepted
- Date: 2026-09-23

## Context

Not every network operation should become a scheduled rule or policy.

Users often need one-time operations:

```text
Show down interfaces.
Check CRC errors.
Shutdown this port.
Backup these switches.
```

If the architecture starts with Policies as the primary object, simple ad-hoc operations become unnecessarily complex.

## Decision

Task is the primary execution unit in Netcomply.

A Task is one-time by default.

Future Runbooks and Policies create or evaluate Tasks rather than implementing separate execution engines.

Model:

```text
Runbook → Task
Policy → Task
Chat → Task
API → Task
```

## Consequences

Positive:

- natural support for ad-hoc operations,
- one execution path,
- easier audit consistency,
- simpler policy/runbook implementation later.

Negative:

- Task model must be rich enough to support future callers.

## Rejected Alternative

Making every operation a Rule/Policy.

Rejected because one-time operations are a central Netcomply use case.
