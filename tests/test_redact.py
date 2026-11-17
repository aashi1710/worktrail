from __future__ import annotations

from issuetrail.redact import redact

FAKE_SECRETS = [
    "sk-test-abcdef1234567890",
    "sk-ant-api03-abcdefghijklmnop",
    "ghp_abcdefghijklmnopqrstuvwxyz0123456789",
    "github_pat_abcdefghijklmnopqrstuvwxyz",
    "AKIAABCDEFGHIJKLMNOP",
    "xoxb-123456789012-abcdefghijkl",
    "Bearer abcdefghijklmnopqrstuvwxyz",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop",
    "sk-live-1234567890abcdef",
]


def test_fake_secrets_never_survive_redaction() -> None:
    text = "\n".join(FAKE_SECRETS)
    cleaned = redact(text)
    for secret in FAKE_SECRETS:
        assert secret not in cleaned


def test_key_value_and_env_lines_are_redacted() -> None:
    text = "api_key=super-secret-value\nOPENAI_API_KEY=another-value\ntoken: abcdef123456"
    cleaned = redact(text)
    assert "super-secret-value" not in cleaned
    assert "another-value" not in cleaned
    assert "abcdef123456" not in cleaned
    assert "<redacted>" in cleaned


def test_emails_and_url_credentials_are_redacted() -> None:
    cleaned = redact("mail dev@example.com https://user:pass@example.com/path")
    assert "dev@example.com" not in cleaned
    assert "user:pass" not in cleaned
    assert "<email>" in cleaned


def test_private_key_block_is_redacted() -> None:
    text = (
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA1234567890\n-----END RSA PRIVATE KEY-----"
    )
    assert "MIIEowIBAAKCAQEA" not in redact(text)


def test_redaction_is_stable() -> None:
    text = "token=abcdef123456 and dev@example.com"
    assert redact(redact(text)) == redact(text)
