# ADR 0005: Vendor-Specific Logic Lives Behind Device Drivers

- Status: Accepted
- Date: 2026-09-23

## Context

Netcomply starts with Cisco IOS/IOS-XE over SSH but is intended to support additional vendors and transports.

Embedding Cisco commands throughout business logic would make later expansion expensive.

## Decision

Vendor/platform-specific behavior will be isolated behind Device Drivers.

Transport is conceptually separate from vendor behavior.

Example:

```text
interface.shutdown
→ CiscoIOSDriver
→ SSHTransport
```

Future:

```text
firewall.address.list
→ FortiGateDriver
→ RESTTransport
```

Core task, approval, safety, and audit logic must not depend on Cisco CLI syntax.

## Consequences

Positive:

- multi-vendor extensibility,
- testable parser/driver behavior,
- clean architecture,
- transport flexibility.

Negative:

- more abstraction in early v0.1,
- normalization design required.

## Enforcement

No vendor-specific CLI string should appear in generic Task, Planning, Approval, or API services.
