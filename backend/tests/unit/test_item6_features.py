"""Unit tests for Vault provider, ChatOps webhooks, multi-vendor policies, and PLAN/VERIFY."""

# ruff: noqa: S106 - synthetic test fixture credentials only

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.ai.providers.mock import MockAIProvider
from app.core.enums import SecretProviderType
from app.core.errors import NetcomplyError
from app.core.webhook_guard import validate_webhook_url
from app.credentials.provider import VaultSecretProvider, get_secret_provider
from app.models.inventory import CredentialProfile, Device
from app.notifications.delivery import detect_webhook_format, format_chatops_payload
from app.policies.service import PolicyService


@pytest.mark.asyncio
async def test_vault_secret_provider_kv2_and_factory(monkeypatch):
    monkeypatch.setattr(
        "app.credentials.provider.get_settings",
        lambda: SimpleNamespace(
            vault_addr="https://vault.example.internal:8200",
            vault_token="hvs.testtoken",
            vault_namespace="netops",
            vault_mount="secret",
            vault_verify_tls=False,
            vault_ca_bundle="",
            vault_timeout_seconds=5,
        ),
    )

    class _FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "data": {
                    "data": {
                        "username": "netops-svc",
                        "password": "vault-password-123",
                        "enable_secret": "vault-enable-456",
                    }
                }
            }

    captured: dict = {}

    class _FakeClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def get(self, url, headers=None):
            captured["url"] = url
            captured["headers"] = headers
            return _FakeResp()

    monkeypatch.setattr("httpx.AsyncClient", _FakeClient)

    provider = get_secret_provider(SecretProviderType.VAULT.value)
    assert isinstance(provider, VaultSecretProvider)
    profile = CredentialProfile(
        id=uuid.uuid4(),
        name="vault-fw",
        provider_type="vault",
        secret_reference="firewalls/fg-hq-01",
    )
    secret = await provider.get_device_secret(profile)
    assert (
        captured["url"] == "https://vault.example.internal:8200/v1/secret/data/firewalls/fg-hq-01"
    )
    assert captured["headers"]["X-Vault-Token"] == "hvs.testtoken"
    assert captured["headers"]["X-Vault-Namespace"] == "netops"
    assert secret.username == "netops-svc"
    assert secret.password == "vault-password-123"
    assert secret.enable_secret == "vault-enable-456"

    with pytest.raises(NetcomplyError):
        get_secret_provider("unsupported_provider")


def test_chatops_formatting_and_private_webhook_opt_in():
    tid = uuid.uuid4()
    slack = format_chatops_payload(
        url="https://hooks.slack.com/services/T000/B000/XXX",
        kind="approval_waiting",
        title="Approval needed",
        body="Shutdown Gi1/0/5",
        task_id=tid,
        webhook_format="auto",
    )
    assert "blocks" in slack and slack["text"].startswith("*Approval needed*")

    teams = format_chatops_payload(
        url="https://company.webhook.office.com/webhookb2/xxx",
        kind="approval_waiting",
        title="Approval needed",
        body="Shutdown Gi1/0/5",
        task_id=tid,
        webhook_format="auto",
    )
    assert teams["type"] == "message"
    assert teams["attachments"][0]["contentType"] == "application/vnd.microsoft.card.adaptive"

    mm = format_chatops_payload(
        url="https://chat.corp.internal/hooks/abc123",
        kind="approval_waiting",
        title="Approval needed",
        body="Shutdown Gi1/0/5",
        task_id=tid,
        webhook_format="auto",
    )
    assert mm["username"] == "Netcomply"
    assert "attachments" in mm
    assert detect_webhook_format("https://example.test/webhook", "auto") == "generic"

    # Private IPs stay blocked by default, allowed only with opt-in, IMDS always blocked.
    assert (
        validate_webhook_url("https://10.10.0.50/hooks/abc", allowlist="", allow_private=False)
        is not None
    )
    assert (
        validate_webhook_url("https://10.10.0.50/hooks/abc", allowlist="", allow_private=True)
        is None
    )
    assert (
        validate_webhook_url("https://169.254.169.254/latest", allowlist="", allow_private=True)
        is not None
    )


def test_multivendor_policy_evaluators():
    waf = Device(
        hostname="FWB-01", management_ip="192.0.2.30", vendor="fortinet", platform="fortiweb"
    )
    cert_findings = PolicyService._evaluate_capability_data(
        "waf.cert.list",
        waf,
        {
            "certs": [
                {"name": "app-prod", "days_remaining": 12, "status": "expiring_soon"},
                {"name": "app-ok", "days_remaining": 200, "status": "valid"},
            ]
        },
        {"min_days_remaining": 30},
    )
    assert len(cert_findings) == 1
    assert cert_findings[0]["resource_id"] == "app-prod"

    waf_pol_findings = PolicyService._evaluate_capability_data(
        "waf.policy.list",
        waf,
        {"policies": [{"name": "pol-mon", "action": "alert", "monitor_mode": True}]},
        {"require_block_mode": True},
    )
    assert waf_pol_findings[0]["resource_type"] == "waf_policy"

    fw = Device(hostname="FG-01", management_ip="192.0.2.10", vendor="fortinet", platform="fortios")
    fw_findings = PolicyService._evaluate_capability_data(
        "firewall.policy.list",
        fw,
        {
            "policies": [
                {
                    "name": "BAD-ANY-ANY",
                    "status": "enable",
                    "action": "accept",
                    "srcaddr": [{"name": "all"}],
                    "dstaddr": [{"name": "all"}],
                    "service": [{"name": "ALL"}],
                }
            ]
        },
        {"disallow_any_any": True},
    )
    assert fw_findings[0]["resource_id"] == "BAD-ANY-ANY"

    ha_findings = PolicyService._evaluate_capability_data(
        "ha.status",
        fw,
        {"ha_status": {"ha_mode": "active-passive", "sync_status": "out-of-sync"}},
        {},
    )
    assert ha_findings[0]["resource_type"] == "ha_cluster"


@pytest.mark.asyncio
async def test_mock_provider_plan_and_verify_hints():
    mock = MockAIProvider()
    inv = [{"hostname": "SW-01", "platform": "ios", "vendor": "cisco", "device_type": "switch"}]
    plan_intent = await mock.interpret(
        "Dry run shutdown Gi1/0/5 on SW-01", context=[], inventory_digest=inv
    )
    assert plan_intent["operation"] == "plan"

    verify_intent = await mock.interpret(
        "Verify interfaces on SW-01", context=[], inventory_digest=inv
    )
    assert verify_intent["operation"] == "verify"
