"""Integration tests run against a real PostgreSQL container (TESTING.md §14).
Marked with pytest.mark.integration; skipped automatically when Docker is
unavailable."""

from __future__ import annotations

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
        pytest.skip("Docker is not available for integration tests")

    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer("postgres:16-alpine") as postgres:
        yield postgres.get_connection_url()


@pytest.fixture(scope="session")
def migrated_db(postgres_url):
    """Run alembic migrations against the test database (TESTING.md §15)."""
    from sqlalchemy.engine import make_url

    parsed = make_url(postgres_url)
    async_url = parsed.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)
    sync_url = parsed.set(drivername="postgresql+psycopg2").render_as_string(hide_password=False)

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

    await runner.stop()
    reset_runner()
    await db_session.dispose_engine()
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
