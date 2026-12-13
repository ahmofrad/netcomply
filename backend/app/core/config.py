"""Application configuration via environment variables (12-factor)."""

from __future__ import annotations

from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="NETCOMPLY_", env_file=".env", extra="ignore")

    environment: str = "development"
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://netcomply:netcomply@localhost:5432/netcomply"
    database_url_sync: str = "postgresql+psycopg2://netcomply:netcomply@localhost:5432/netcomply"

    # Fernet key for the local encrypted secret provider. Must be provided
    # outside the database (env var / mounted secret). Generate with:
    #   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    secret_encryption_key: str = ""

    ai_provider: str = "mock"  # mock | openai
    ai_api_key: str = ""  # NETCOMPLY_AI_API_KEY; never logged or serialized
    ai_base_url: str = "https://api.openai.com/v1"
    ai_model: str = "gpt-4o-mini"
    ai_timeout_seconds: int = 30

    # Auth (SECURITY.md §5). Required everywhere except explicit dev mode.
    auth_required: bool = True
    jwt_secret: str = ""  # NETCOMPLY_JWT_SECRET, outside the DB
    jwt_ttl_minutes: int = 720
    admin_username: str = "admin"
    admin_password: str = ""  # NETCOMPLY_ADMIN_PASSWORD; dev default below
    rate_limit_per_minute: int = 60
    mcp_enabled: bool = False

    # Auto-approval policy (ADR-0008): comma-separated capability names whose
    # LOW-risk change plans execute without a human approval click. Empty
    # (default) = every write requires explicit approval. Plans are still
    # generated, persisted, risk-checked, and audited as task.auto_approved.
    # Example: NETCOMPLY_AUTO_APPROVE=interface.set_description,interface.clear_counters
    auto_approve: str = ""

    max_global_concurrency: int = 10
    max_per_site_concurrency: int = 1  # write executions per site at a time
    write_plan_ttl_minutes: int = 30
    device_lock_ttl_seconds: int = 300
    # Runtime stuck-task sweep: non-terminal tasks older than this are
    # failed clearly instead of spinning forever (Item 3).
    stuck_task_timeout_minutes: int = 30
    stuck_sweep_interval_seconds: int = 60
    # Optional webhook URL for approval notifications (Item 5). Empty = off.
    approval_webhook_url: str = ""

    ssh_connect_timeout_seconds: int = 15
    ssh_command_timeout_seconds: int = 60

    @property
    def auto_approve_capabilities(self) -> frozenset[str]:
        from app.approvals.auto_policy import parse_auto_approve_setting

        return parse_auto_approve_setting(self.auto_approve)

    # v0.2: periodic interface state collection (PRD §42)
    collection_enabled: bool = True
    collection_interval_seconds: int = 3600
    collection_stale_after_seconds: int = 7200
    collection_lease_seconds: int = 7200
    # Scheduled policy evaluation (policies evaluate on their schedule_seconds).
    policy_schedule_enabled: bool = True

    @model_validator(mode="after")
    def collection_freshness_covers_interval(self):
        if self.collection_stale_after_seconds < self.collection_interval_seconds:
            raise ValueError(
                "collection_stale_after_seconds must cover collection_interval_seconds"
            )
        return self

    @property
    def is_development(self) -> bool:
        return self.environment == "development"


@lru_cache
def get_settings() -> Settings:
    return Settings()
