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


def test_redacts_exception_credentials_and_connection_urls():
    text = (
        "password=never-store-this token: never-log-this "
        "enable_secret=do-not-persist authorization: Bearer abc.def.ghi "
        "postgresql://operator:url-secret@db.internal/netcomply"
    )
    out = redact_text(text)
    for secret in (
        "never-store-this",
        "never-log-this",
        "do-not-persist",
        "abc.def.ghi",
        "url-secret",
    ):
        assert secret not in out
    assert "postgresql://operator:[REDACTED]@db.internal/netcomply" in out


def test_redacts_quoted_json_and_every_sensitive_key_in_exception_text():
    text = (
        '{"password": "json-secret", "secret_encryption_key": "key-secret", '
        '"encrypted_secret_blob": "blob-secret", "authorization": "Bearer json-token"}'
    )
    out = redact_text(text)
    for secret in ("json-secret", "key-secret", "blob-secret", "json-token"):
        assert secret not in out


def test_redacts_complete_quoted_secrets_with_spaces_and_delimiters():
    text = '{"password": "two words,; with \\"quoted\\" content", "token": "Bearer two words"}'
    out = redact_text(text)
    assert "two words" not in out
    assert "quoted" not in out
    assert out.count(REDACTED) == 2


def test_redacts_routeros_export_secrets():
    text = "\n".join(
        [
            "/interface wireguard peers",
            'add interface=wg1 public-key="pub-key-ok" preshared-key="wg-shared-secret"',
            "/interface pppoe-client",
            'add name=wan password="pppoe-secret"',
            "/ip ipsec peer",
            'add address=198.51.100.2 secret="ipsec-secret"',
            "/interface wireless security-profiles",
            'set [ find default=yes ] wpa2-pre-shared-key="wifi-secret"',
            "/user",
            'add name=admin password="user-hash-secret" group=full',
            "/snmp community",
            "add addresses=::/0 name=snmp-community-secret read-access=yes",
        ]
    )
    out = redact_text(text)
    for secret in (
        "wg-shared-secret",
        "pppoe-secret",
        "ipsec-secret",
        "wifi-secret",
        "user-hash-secret",
        "snmp-community-secret",
    ):
        assert secret not in out
    assert "pub-key-ok" in out
    assert out.count(REDACTED) >= 6
