# ADR 0004: Write Tasks Require Explicit Approval in v0.1

- Status: Accepted
- Date: 2026-09-23

## Context

Netcomply will initially operate in environments where trust in automated remediation has not yet been established.

Network changes can have high operational impact.

## Decision

Every Task containing a write capability requires explicit approval before execution in v0.1.

Approval references an exact change-plan version.

If the plan changes, approval becomes invalid.

The UI flow should align with the Approval design under:

```text
.\designs\mockups
```

## Consequences

Positive:

- human oversight,
- safer early deployments,
- clear accountability,
- easier debugging and adoption.

Negative:

- slower operational workflow,
- cannot yet provide hands-off remediation.

## Future

Policies may later support automatic remediation for specifically approved low-risk capabilities.

That future behavior must extend the same planner/safety/execution stack rather than bypass it.
