"""Integration tests run against a real PostgreSQL container (TESTING.md §14).
Marked with pytest.mark.integration; skipped automatically when Docker is
unavailable."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest

# Ryuk (testcontainers' cleanup sidecar) is optional; skip it so tests work
# on offline/restricted Docker setups. Containers are cleaned by context exit.
os.environ.setdefault("TESTCONTAINERS_RYUK_DISABLED", "true")

BACKEND_ROOT = Path(__file__).resolve().parent.parent


def pytest_collection_modifyitems(items):
    for item in items:
        if "integration" in str(item.fspath):
            item.add_marker(pytest.mark.integration)


@pytest.fixture(scope="session")
def postgres_url():
    # An explicit, isolated PostgreSQL DSN also permits a disposable test
    # container on the Docker network (no host Docker socket is needed).
    # It must never point at the application's persistent database.
    external_url = os.environ.get("NETCOMPLY_TEST_POSTGRES_URL")
    if external_url is not None:
        from sqlalchemy.engine import make_url

        if make_url(external_url).database != "netcomply_test":
            raise RuntimeError("Integration tests require a database named netcomply_test.")
        yield external_url
        return

    docker = pytest.importorskip("docker")
    try:
        client = docker.from_env()
        client.ping()
    except Exception:
        import warnings

        warnings.warn(
            "Docker is unavailable, so integration tests are skipped. Point "
            "NETCOMPLY_TEST_POSTGRES_URL at a netcomply_test database to run them.",
            stacklevel=2,
        )
        pytest.skip("Docker is not available for integration tests")

    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer("postgres:16-alpine") as postgres:
        yield postgres.get_connection_url()


def _worker_db_url(request, postgres_url):
    """Per-worker database URL under pytest-xdist (Item 8).

    Default (no xdist): the shared netcomply_test database, unchanged.
    With ``-n auto`` each worker gets its own database
    ``netcomply_test_<worker_id>``, created empty on first use. The worker
    then runs ``alembic upgrade head`` on it, so no two workers share a
    schema and no worker ever drops another worker's tables.
    """
    worker_id = os.environ.get("PYTEST_XDIST_WORKER") or getattr(
        request.config, "worker_id", "master"
    )
    if worker_id == "master" or not os.environ.get("NETCOMPLY_TEST_POSTGRES_URL"):
        return postgres_url
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    parsed = make_url(postgres_url)
    worker_db = f"netcomply_test_{worker_id}"
    admin_url = parsed.set(database="postgres").set(drivername="postgresql+psycopg2")
    engine = create_engine(admin_url.render_as_string(hide_password=False))
    try:
        # CREATE DATABASE cannot run inside a transaction block.
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            exists = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :d"), {"d": worker_db}
            ).scalar_one_or_none()
            if not exists:
                connection.execute(text(f'CREATE DATABASE "{worker_db}"'))
    finally:
        engine.dispose()
    return parsed.set(database=worker_db).render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def migrated_db(postgres_url, request):
    """Run alembic migrations against the test database (TESTING.md §15)."""
    from sqlalchemy.engine import make_url

    parsed = make_url(_worker_db_url(request, postgres_url))
    async_url = parsed.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)
    sync_url = parsed.set(drivername="postgresql+psycopg2").render_as_string(hide_password=False)

    # An external database is reused between runs; reset the schema so every
    # session starts clean. Under xdist the database belongs to this worker
    # alone, so the reset is still safe and keeps repeat runs deterministic.
    if os.environ.get("NETCOMPLY_TEST_POSTGRES_URL"):
        from sqlalchemy import create_engine, text

        engine = create_engine(sync_url)
        with engine.begin() as connection:
            # An aborted previous run can leave sessions attached to this
            # database; DROP SCHEMA then waits forever. Clear them first and
            # put a lock timeout on the reset so a hang becomes a clear error.
            connection.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND pid <> pg_backend_pid()"
                )
            )
            connection.execute(text("SET lock_timeout = '15s'"))
            connection.execute(text("DROP SCHEMA public CASCADE"))
            connection.execute(text("CREATE SCHEMA public"))
        engine.dispose()

    env = os.environ.copy()
    env["NETCOMPLY_DATABASE_URL"] = async_url
    env["NETCOMPLY_DATABASE_URL_SYNC"] = sync_url
    env.setdefault(
        "NETCOMPLY_SECRET_ENCRYPTION_KEY",
        "Zm9vYmFyZm9vYmFyZm9vYmFyZm9vYmFyZm9vYmFyZm8=",
    )

    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"alembic upgrade failed:\n{result.stdout}\n{result.stderr}"
    return {"async": async_url, "sync": sync_url}


@pytest.fixture()
async def client(migrated_db, monkeypatch):
    monkeypatch.setenv("NETCOMPLY_DATABASE_URL", migrated_db["async"])
    monkeypatch.setenv("NETCOMPLY_DATABASE_URL_SYNC", migrated_db["sync"])
    monkeypatch.setenv(
        "NETCOMPLY_SECRET_ENCRYPTION_KEY",
        "Zm9vYmFyZm9vYmFyZm9vYmFyZm9vYmFyZm9vYmFyZm8=",
    )
    monkeypatch.setenv("NETCOMPLY_JWT_SECRET", "test-jwt-secret-not-for-production")
    monkeypatch.setenv("NETCOMPLY_AUTH_REQUIRED", "true")
    # Deterministic AI: never call a real provider from integration tests.
    monkeypatch.setenv("NETCOMPLY_AI_PROVIDER", "mock")
    # Collection scheduler must not fire inside tests; tests drive sweeps manually.
    monkeypatch.setenv("NETCOMPLY_COLLECTION_ENABLED", "false")
    monkeypatch.setenv("NETCOMPLY_POLICY_SCHEDULE_ENABLED", "false")

    from app.core.config import get_settings
    from app.database import session as db_session

    get_settings.cache_clear()
    await db_session.dispose_engine()

    from httpx import ASGITransport, AsyncClient

    from app.core.ratelimit import reset_rate_limits
    from app.core.seed import run_seeds
    from app.execution.runner import get_runner, reset_runner
    from app.main import create_app
    from app.topology.service import clear_topology_cache

    reset_rate_limits()  # in-memory limiter is per-process; isolate tests
    clear_topology_cache()  # process-global graph cache must not leak across tests
    reset_runner()
    runner = get_runner()
    await runner.start()

    # Seed RBAC + admin, then authenticate the default client as admin.
    async with db_session.get_sessionmaker()() as session:
        await run_seeds(session)

    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        login = await c.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": "netcomply-dev"},
        )
        assert login.status_code == 200, login.text
        c.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
        yield c

    # Teardown must always finish. A background agent-loop follow-up can
    # still hold a connection when the test ends; without a bound, the next
    # fixture or the engine dispose waits forever and the suite "stalls".
    try:
        await asyncio.wait_for(runner.stop(), timeout=30)
    except TimeoutError:
        print("warning: task runner did not stop within 30s", flush=True)
    reset_runner()
    try:
        await asyncio.wait_for(db_session.dispose_engine(), timeout=30)
    except TimeoutError:
        print("warning: database engine did not dispose within 30s", flush=True)
    get_settings.cache_clear()


@pytest.fixture()
async def unauthed_client(migrated_db, monkeypatch):
    """Client without credentials, for negative auth tests."""
    monkeypatch.setenv("NETCOMPLY_DATABASE_URL", migrated_db["async"])
    monkeypatch.setenv("NETCOMPLY_DATABASE_URL_SYNC", migrated_db["sync"])
    monkeypatch.setenv(
        "NETCOMPLY_SECRET_ENCRYPTION_KEY",
        "Zm9vYmFyZm9vYmFyZm9vYmFyZm9vYmFyZm9vYmFyZm8=",
    )
    monkeypatch.setenv("NETCOMPLY_JWT_SECRET", "test-jwt-secret-not-for-production")
    monkeypatch.setenv("NETCOMPLY_AUTH_REQUIRED", "true")
    monkeypatch.setenv("NETCOMPLY_AI_PROVIDER", "mock")
    monkeypatch.setenv("NETCOMPLY_COLLECTION_ENABLED", "false")

    from app.core.config import get_settings
    from app.database import session as db_session

    get_settings.cache_clear()
    await db_session.dispose_engine()

    from httpx import ASGITransport, AsyncClient

    from app.core.ratelimit import reset_rate_limits
    from app.main import create_app

    reset_rate_limits()
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c

    await db_session.dispose_engine()
    get_settings.cache_clear()
