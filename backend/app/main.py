"""FastAPI application factory."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import (
    approvals,
    approvals_history,
    audit,
    auth,
    cameras,
    capabilities,
    chat,
    collection,
    credentials,
    delegations,
    devices,
    executions,
    identity,
    knowledge,
    mcp_servers,
    notifications,
    policies,
    runbooks,
    tasks,
    topology,
    users,
)
from app.core.config import get_settings
from app.core.context import RequestIdMiddleware, get_request_id
from app.core.errors import ErrorCode, NetcomplyError
from app.core.logging import configure_logging, get_logger
from app.database.session import get_db
from app.execution.runner import get_runner

log = get_logger(__name__)


def _error_envelope(code: str, message: str, request: Request, details: dict | None = None) -> dict:
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details or {},
            "request_id": get_request_id(request),
        }
    }


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # ADR-0007: in-process runner; startup reconciliation happens here.
        runner = get_runner()
        await runner.start()
        from app.core.seed import run_seeds
        from app.database.session import get_sessionmaker

        async with get_sessionmaker()() as session:
            await run_seeds(session)
        mcp_server = getattr(app.state, "mcp_server", None)
        if mcp_server is not None:
            async with mcp_server.session_manager.run():
                yield
        else:
            yield
        await runner.stop()

    app = FastAPI(title="Netcomply API", version="0.1.0", docs_url="/api/docs", lifespan=lifespan)
    app.add_middleware(RequestIdMiddleware)

    @app.exception_handler(NetcomplyError)
    async def netcomply_error_handler(request: Request, exc: NetcomplyError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.http_status,
            content=_error_envelope(exc.code.value, exc.message, request, exc.details),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # exc.errors() can embed the raw (bytes) input for malformed bodies;
        # echoing it breaks JSONResponse serialization and would turn a 422
        # into a 500. Echo only JSON-safe scalar fields, never the payload.
        errors = [
            {
                "type": e.get("type"),
                "loc": [str(part) for part in e.get("loc", [])],
                "msg": e.get("msg"),
            }
            for e in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=_error_envelope(
                ErrorCode.VALIDATION_FAILED.value,
                "Request validation failed.",
                request,
                {"errors": errors},
            ),
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        log.error("unhandled_exception", error=str(exc))  # redaction processor scrubs secrets
        return JSONResponse(
            status_code=500,
            content=_error_envelope(
                ErrorCode.INTERNAL_ERROR.value, "An internal error occurred.", request
            ),
        )

    app.include_router(auth.router, prefix="/api/v1")
    app.include_router(users.router, prefix="/api/v1")
    app.include_router(users.mcp_groups_router, prefix="/api/v1")
    app.include_router(devices.router, prefix="/api/v1")
    app.include_router(devices.sites_router, prefix="/api/v1")
    app.include_router(mcp_servers.router, prefix="/api/v1")
    app.include_router(credentials.router, prefix="/api/v1")
    app.include_router(tasks.router, prefix="/api/v1")
    app.include_router(approvals.router, prefix="/api/v1")
    app.include_router(approvals_history.router, prefix="/api/v1")
    app.include_router(executions.router, prefix="/api/v1")
    app.include_router(audit.router, prefix="/api/v1")
    app.include_router(chat.router, prefix="/api/v1")
    app.include_router(collection.router, prefix="/api/v1")
    app.include_router(cameras.router, prefix="/api/v1")
    app.include_router(runbooks.router, prefix="/api/v1")
    app.include_router(policies.router, prefix="/api/v1")
    app.include_router(capabilities.router, prefix="/api/v1")
    app.include_router(topology.router, prefix="/api/v1")
    app.include_router(notifications.router, prefix="/api/v1")
    app.include_router(delegations.router, prefix="/api/v1")
    app.include_router(identity.router, prefix="/api/v1")
    app.include_router(knowledge.router, prefix="/api/v1")

    from app.mcp.server import mount_mcp

    mount_mcp(app, enabled=settings.mcp_enabled)

    @app.get("/api/health")
    async def health() -> dict:
        return {
            "status": "ok",
            "environment": settings.environment,
            "worker": get_runner().health_snapshot(),
        }

    @app.get("/api/metrics")
    async def metrics(request: Request, session: AsyncSession = Depends(get_db)):
        """Prometheus text metrics (Item 7).

        With NETCOMPLY_METRICS_TOKEN set, the X-Metrics-Token header grants
        access. Otherwise an authenticated admin (user.manage) is required.
        """
        import secrets

        from fastapi.responses import PlainTextResponse

        from app.core.metrics import render_prometheus

        if settings.metrics_token:
            supplied = request.headers.get("X-Metrics-Token", "")
            if not secrets.compare_digest(supplied, settings.metrics_token):
                raise NetcomplyError(
                    "Invalid metrics token.",
                    code=ErrorCode.PERMISSION_DENIED,
                    http_status=403,
                )
        else:
            from app.core.auth import get_current_user

            current = await get_current_user(request, session)
            current.require("user.manage")
        return PlainTextResponse(
            render_prometheus(), media_type="text/plain; version=0.0.4; charset=utf-8"
        )

    return app


app = create_app()
