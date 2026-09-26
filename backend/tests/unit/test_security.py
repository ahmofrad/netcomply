"""Redaction tests (SECURITY.md §17, TESTING.md §25)."""

from app.core.security import REDACTED, redact_deep, redact_text


def test_redacts_snmp_community():
    out = redact_text("snmp-server community Sup3rSecret RO")
    assert "Sup3rSecret" not in out
    assert REDACTED in out


def test_redacts_tacacs_key():
    out = redact_text("tacacs-server host 10.0.0.5 key mytacacskey123")
    assert "mytacacskey123" not in out


def test_redacts_username_secret_and_enable():
    text = "username admin secret 5 $1$abcd$efghijklmn\nenable secret 9 $9$hashed"
    out = redact_text(text)
    assert "$1$abcd$efghijklmn" not in out
    assert "$9$hashed" not in out


def test_redact_deep_by_key_name():
    payload = {
        "username": "netauto",
        "password": "hunter2",
        "nested": {"enable_secret": "cisco123", "note": "ok"},
        "items": [{"api_key": "abcd1234"}],
    }
    out = redact_deep(payload)
    assert out["username"] == "netauto"
    assert out["password"] == REDACTED
    assert out["nested"]["enable_secret"] == REDACTED
    assert out["nested"]["note"] == "ok"
    assert out["items"][0]["api_key"] == REDACTED


def test_redact_deep_scrubs_embedded_config_secrets():
    payload = {"output": "snmp-server community public RO"}
    out = redact_deep(payload)
    assert "public" not in out["output"]


def test_non_secret_content_untouched():
    text = "Gi1/0/15  User-Desk  notconnect  100  auto"
    assert redact_text(text) == text
