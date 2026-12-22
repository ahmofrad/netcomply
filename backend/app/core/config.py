"""Application configuration via environment variables (12-factor)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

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

    # Email delivery for approval notifications (Item 3). Empty host = off.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""  # never logged
    smtp_from: str = "netcomply@localhost"
    smtp_starttls: bool = True
    smtp_timeout_seconds: int = 10

    # Monitoring (Item 7). When metrics_token is set, GET /api/metrics needs
    # the X-Metrics-Token header; otherwise it needs an admin login.
    metrics_token: str = ""
    stuck_task_alert_threshold: int = 5
    # Metrics counters are saved to metric_snapshots every interval seconds
    # and restored on startup so totals survive a restart (Item 10).
    metrics_persist_interval_seconds: int = 30
    # Burst alerts (Item 9): log an error when the count in the window hits
    # the threshold.
    login_failure_alert_threshold: int = 10
    login_failure_window_seconds: int = 300
    sweep_error_alert_threshold: int = 3

    # Delivery retry queue (Item 5).
    notification_max_attempts: int = 5
    notification_retry_interval_seconds: int = 30
    notification_retry_base_seconds: int = 60

    # Audit retention (Item 6). 0 keeps audit events forever.
    audit_retention_days: int = 365
    retention_sweep_interval_seconds: int = 3600

    # Webhook safety (follow-up 1). Comma-separated host names or "*.domain"
    # entries. Empty allows any public HTTPS host. A non-empty signing secret
    # adds an X-Netcomply-Signature HMAC header to each webhook POST.
    webhook_allowlist: str = ""
    webhook_signing_secret: str = ""  # never logged
    webhook_allow_private: bool = False
    webhook_format: Literal["auto", "generic", "slack", "teams", "mattermost"] = "auto"

    # HashiCorp Vault KV secret provider.
    vault_addr: str = ""
    vault_token: str = ""  # never logged
    vault_namespace: str = ""
    vault_mount: str = "secret"
    vault_verify_tls: bool = True
    vault_ca_bundle: str = ""
    vault_timeout_seconds: int = 10
    # The notification bell listens on a server-sent events stream that polls
    # the database this often.
    notification_stream_poll_seconds: int = 2

    # Cisco Secure Firewall Threat Defense / Management Center (FMC) REST API.
    # verify_tls stays False by default for self-signed TOFU labs (SHA-256 cert
    # fingerprint is pinned via DeviceHostKey on FMC devices); set True or
    # supply ftd_fmc_ca_bundle to enforce PKI verification.
    ftd_fmc_url: str = ""
    ftd_fmc_verify_tls: bool = False
    ftd_fmc_ca_bundle: str = ""
    ftd_fmc_timeout_seconds: int = 30
    ftd_fmc_deploy_timeout_seconds: int = 1200
    ftd_fmc_deploy_poll_seconds: int = 10

    # HPE ProLiant iLO Redfish (server) TLS verification + timeouts.
    # verify_tls stays False by default for self-signed TOFU labs (SHA-256 cert
    # fingerprint is pinned via DeviceHostKey); set True or supply a CA bundle
    # path to enforce PKI verification.
    ilo_verify_tls: bool = False
    ilo_ca_bundle: str = ""
    ilo_timeout_seconds: int = 30
    ilo_power_timeout_seconds: int = 120
    ilo_power_poll_seconds: int = 2

    # HPE MSA storage XML API (read-only) TLS verification + timeouts.
    # verify_tls stays False by default for self-signed TOFU labs (SHA-256 cert
    # fingerprint is pinned via DeviceHostKey); set True or supply a CA bundle
    # path to enforce PKI verification.
    msa_verify_tls: bool = False
    msa_ca_bundle: str = ""
    msa_timeout_seconds: int = 30

    # Hikvision ISAPI and Dahua CGI cameras (read-only) TLS + timeouts.
    # Camera certificates are often self-signed; verify_tls stays False by
    # default and the SHA-256 certificate fingerprint is pinned by DeviceHostKey.
    hikvision_verify_tls: bool = False
    hikvision_ca_bundle: str = ""
    hikvision_timeout_seconds: int = 30
    dahua_verify_tls: bool = False
    dahua_ca_bundle: str = ""
    dahua_timeout_seconds: int = 30
    onvif_verify_tls: bool = False
    onvif_ca_bundle: str = ""
    onvif_timeout_seconds: int = 30
    camera_onvif_import_enabled: bool = False

    # Shared camera/NVR HTTP safety and read-only sweep behavior. One login at
    # a time per host protects small account lockout limits. Auth failures
    # start a cooldown; later capability calls wait instead of retrying.
    camera_max_concurrent_per_host: int = 1
    camera_retry_attempts: int = 1
    camera_retry_backoff_seconds: float = 1.0
    camera_auth_failure_cooldown_seconds: int = 300
    camera_sweep_enabled: bool = True
    camera_sweep_interval_seconds: int = 3600
    camera_sweep_role: str = ""  # empty = all camera and nvr devices
    camera_sweep_site: str = ""
    # JSON list of named schedules. Each item may set interval_seconds, role,
    # site, and device_types. Empty uses the single legacy sweep settings.
    camera_sweep_schedules_json: str = ""
    camera_sweep_jitter_seconds: int = 0

    # Fortinet FortiGate REST (FortiOS) TLS verification + timeouts.
    # verify_tls stays False by default for self-signed TOFU labs (SHA-256 cert
    # fingerprint is still pinned via DeviceHostKey); set True or supply a CA
    # bundle path to enforce PKI verification.
    fortios_verify_tls: bool = False
    fortios_ca_bundle: str = ""
    fortios_timeout_seconds: int = 30

    # Fortinet FortiManager & FortiAnalyzer JSON-RPC management integrations.
    # Optional base URL overrides; when empty, device management_ip:port is used.
    fortimanager_url: str = ""
    fortimanager_verify_tls: bool = True
    fortimanager_ca_bundle: str = ""
    fortimanager_timeout_seconds: int = 30

    fortianalyzer_url: str = ""
    fortianalyzer_verify_tls: bool = True
    fortianalyzer_ca_bundle: str = ""
    fortianalyzer_timeout_seconds: int = 30

    # Fortinet FortiWeb WAF REST integration.
    fortiweb_verify_tls: bool = False
    fortiweb_ca_bundle: str = ""
    fortiweb_timeout_seconds: int = 30

    ssh_connect_timeout_seconds: int = 15
    ssh_command_timeout_seconds: int = 60

    # Optional vector embeddings for Knowledge Base RAG (when ai_provider=openai).
    knowledge_embeddings_enabled: bool = False
    knowledge_embedding_model: str = "text-embedding-3-small"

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
