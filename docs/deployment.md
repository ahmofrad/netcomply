# Netcomply — Production Deployment Guide

Target audience: the engineer deploying Netcomply for real network operations.
For development setup see README §10. The safety model (approval-gated writes,
device locks, audit trail) is in ARCHITECTURE.md and SECURITY.md.

---

## 1. Prerequisites

- Docker Engine 24+ with Docker Compose v2.
- Outbound SSH (TCP/22) from the backend container to managed devices.
- A place to store two secrets **outside** the database (secret manager,
  mounted file, or CI/CD variable store).

No other infrastructure is required: v0.1 runs the task runner in-process
(ADR-0007) and uses a single PostgreSQL database.

## 2. Required secrets

Generate both before first boot:

```bash
# Fernet key — encrypts credential-profile secrets at rest
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

# JWT signing secret — API authentication tokens
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Set them in the environment (`.env` next to `docker-compose.yml`, or your
orchestrator's secret injection):

```bash
NETCOMPLY_SECRET_ENCRYPTION_KEY=<fernet key>
NETCOMPLY_JWT_SECRET=<jwt secret>
NETCOMPLY_ADMIN_PASSWORD=<strong first-boot admin password>
```

> **Losing `NETCOMPLY_SECRET_ENCRYPTION_KEY` makes stored device credentials
> unrecoverable.** Back it up with the same care as the database.

## 3. First boot

```bash
docker compose up -d --build
```

The backend runs `alembic upgrade head` automatically on startup, seeds RBAC
roles, and creates the admin user (username `admin`). Set
`NETCOMPLY_ADMIN_PASSWORD` before first boot — otherwise a documented
development default is used (a warning is logged).

Verify:

```bash
curl http://localhost:8000/api/health
# {"status":"ok","environment":"production"}
```

## 4. Production settings

Environment variables (all prefixed `NETCOMPLY_`, see `.env.example`):

| Variable | Default | Production guidance |
|---|---|---|
| `ENVIRONMENT` | `development` | Set `production`. |
| `AUTH_REQUIRED` | `true` | Keep `true`. `false` is a local-dev-only mode. |
| `ADMIN_PASSWORD` | dev default | Always set explicitly. |
| `JWT_TTL_MINUTES` | `720` | Shorten if policy requires. |
| `AI_PROVIDER` | `mock` | `openai` + `AI_API_KEY`/`AI_BASE_URL`/`AI_MODEL` for real intent interpretation. The AI never touches devices (ARCHITECTURE §6.2). |
| `MAX_GLOBAL_CONCURRENCY` | `10` | Max concurrent device operations (TESTING.md §31). Lower for fragile networks. |
| `DEVICE_LOCK_TTL_SECONDS` | `300` | Write-lock lease; crashed runners release on expiry. |
| `WRITE_PLAN_TTL_MINUTES` | `30` | Plan approval expiry. |
| `RATE_LIMIT_PER_MINUTE` | `60` | Login/chat/device-test rate limit. |
| `COLLECTION_ENABLED` / `COLLECTION_INTERVAL_SECONDS` | `true` / `3600` | Periodic interface state collection. |
| `POLICY_SCHEDULE_ENABLED` | `true` | Evaluate enabled policies on their `schedule_seconds`. |

Concurrency model (load safety, TESTING.md §31):

- Reads: bounded by `MAX_GLOBAL_CONCURRENCY` (runner semaphore, 4 workers).
- Writes: additionally serialized **per device** via the `device_locks`
  table — a second writer gets `DEVICE_LOCK_CONFLICT` (409) immediately.
- Never raise `MAX_GLOBAL_CONCURRENCY` beyond what your devices' SSH
  subsystems tolerate (typical IOS-XE: 16 vty sessions, shared with humans).

## 5. Database

The compose file ships PostgreSQL 16 with a named volume (`db-data`). For
production:

- Keep the volume on durable storage; do not publish port 5432 outside the
  host unless required.
- Backup: `docker compose exec db pg_dump -U netcomply netcomply > backup.sql`
- Restore: `cat backup.sql | docker compose exec -T db psql -U netcomply netcomply`
- Back up the database **and** `NETCOMPLY_SECRET_ENCRYPTION_KEY` together.

## 6. Upgrades

```bash
git pull
docker compose up -d --build
```

Migrations run at backend startup and are backward-aware (AGENTS.md §25).
Review release notes for destructive migrations before upgrading.

## 7. Reverse proxy / TLS

The frontend serves HTTP on :3000. Put a TLS-terminating reverse proxy
(nginx, Caddy, Traefik) in front for production use; forward `/` to the
frontend and `/api/` either to the frontend (it proxies) or directly to the
backend :8000.

## 8. Onboarding devices safely

1. Create a credential profile (Settings → Credentials). Prefer a read-mostly
   account; enable secret only if your devices require it.
2. Add the device with `platform=iosxe`. First connection enrolls the SSH
   host key (TOFU) — verify the fingerprint out-of-band.
3. Use **Protected** for devices that must never be written (core switches).
   Protected devices block every write plan item.
4. Run read-only tasks first; keep write tasks small and single-purpose.

## 9. Release-gate verification

Before trusting a deployment with writes, run the gate (TESTING.md §39)
against the isolated E2E stack — it exercises the full
login → read → plan → approve → execute → verify → restore → history flow
with a deterministic fake driver:

```bash
docker compose -f docker-compose.e2e.yml -p netcomply-e2e up -d --build
cd frontend
E2E_BASE_URL=http://localhost:13000 npx playwright test
docker compose -f docker-compose.e2e.yml -p netcomply-e2e down -v
```

Then repeat the same flow against one **lab** device before production use.

## 10. Observability

- Structured JSON logs on stdout (`request_id`, `task_id`, `execution_id`,
  `device_id`, `capability`). Secrets are never logged.
- Audit events answer who/what/when for every security- or network-relevant
  action; query via the History UI or `GET /api/v1/audit-events`.
- Key log events to alert on: `startup_reconciliation`,
  `execution_unhandled_error`, `HOST_KEY_MISMATCH`, repeated
  `DEVICE_LOCK_CONFLICT` (stuck automation competing for a device).
