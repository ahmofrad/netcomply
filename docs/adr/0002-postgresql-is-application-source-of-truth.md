# ADR 0002: PostgreSQL Is the Application Source of Truth

- Status: Accepted
- Date: 2026-09-23

## Context

Netcomply needs durable state for:

- inventory,
- task lifecycle,
- change plans,
- approvals,
- executions,
- audit events,
- snapshots,
- chat references.

The platform may later add queues, caches, search engines, and object storage.

## Decision

PostgreSQL will be the authoritative application database for Netcomply state.

Redis or future queues may hold transient coordination state but must not become the only source of truth for business-critical task state.

Large raw artifacts may later be stored in object storage with references persisted in PostgreSQL.

## Consequences

Positive:

- strong transactional guarantees,
- mature relational modeling,
- JSONB support where useful,
- clear migration path,
- good audit/query capabilities.

Negative:

- schema discipline required,
- high-volume raw telemetry may require separate storage later.

## Rejected Alternatives

Using Redis as primary state storage.

Rejected because task, approval, and audit history require durable transactional storage.

Using document-only storage for the entire application.

Rejected because core relationships are strongly relational.
