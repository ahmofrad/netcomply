# ADR 0007: v0.1 Task Execution Runtime Is an In-Process Async Runner

- Status: Accepted
- Date: 2026-09-23

## Context

Netcomply v0.1 must execute tasks that can be long-running and involve multiple devices. The architecture must support future migration to external workers/queues, but v0.1 should avoid introducing Redis, Celery, or similar infrastructure prematurely.

At the same time, task execution must not block HTTP request handlers, must enforce per-device write locks, and must recover predictably from process crashes.

## Decision

v0.1 will run task execution through an **in-process asynchronous TaskRunner** hosted by the backend service.

Key rules:

1. Task execution is orchestrated by a `TaskRunner` service running inside the backend process.
2. The TaskRunner is hidden behind an abstraction so a future external queue/worker can replace it without changing the public task API.
3. HTTP handlers only create/transition tasks and enqueue work; they do not perform long-running network operations inline.
4. Device write locks are stored in PostgreSQL (`device_locks`) and acquired transactionally.
5. Locks include lease/expiry metadata so a crashed worker does not permanently block a device.
6. On backend startup, a reconciliation pass scans for executions/tasks left in non-terminal states and marks them appropriately (for example `FAILED`, `CANCELLED`, or `REQUIRES_REPLAN` depending on state and evidence).
7. Read-only tasks may run concurrently subject to configured limits; write tasks serialize per device through the lock table.

## Consequences

Positive:

- avoids premature distributed-system complexity,
- keeps deployment simple (Docker Compose),
- preserves a clean migration path to external workers,
- makes lock and recovery semantics explicit.

Negative:

- a single backend process is a scaling ceiling,
- process crash recovery must be implemented carefully,
- long-running tasks compete with API work for process resources unless concurrency is bounded.

## Future Migration

When Netcomply needs horizontal scaling or stronger isolation, the `TaskRunner` interface should move to an external queue/worker model. That change should not require redesigning tasks, approvals, capabilities, or audit flows.

## Enforcement

Any v0.1 implementation that executes long-running network work directly inside an HTTP request handler should be considered a defect.
