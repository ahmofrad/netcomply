# ADR 0001: AI Does Not Directly Control Network Devices

- Status: Accepted
- Date: 2026-09-23

## Context

Netcomply uses an LLM to interpret natural-language network requests.

Allowing the LLM to directly open SSH/API sessions or freely generate configuration commands would create unacceptable safety and reliability risks.

LLM output is probabilistic and may be affected by:

- ambiguity,
- hallucination,
- prompt injection,
- malformed context,
- vendor syntax differences,
- model changes.

## Decision

The AI layer will never directly control network devices.

The AI may produce a structured intent referencing approved Netcomply capabilities.

Execution path:

```text
User
→ AI intent
→ schema validation
→ capability validation
→ target resolution
→ RBAC
→ safety engine
→ planner
→ approval
→ execution engine
→ device driver
```

Device credentials are not exposed to the model.

Vendor CLI/API syntax belongs in deterministic device drivers.

## Consequences

Positive:

- smaller blast radius from AI mistakes,
- deterministic execution,
- testable changes,
- easier audit,
- safer prompt-injection boundary,
- easier multi-vendor support.

Negative:

- more engineering than direct AI-to-SSH,
- capabilities must be implemented before AI can use them,
- less flexibility for unknown ad-hoc configuration actions.

## Rejected Alternative

Directly instructing the LLM to generate Cisco commands and sending them to devices.

Rejected because it makes the model part of the privileged execution path.

## Enforcement

Any feature that allows an LLM response to directly become a device configuration command without capability validation violates this ADR.
