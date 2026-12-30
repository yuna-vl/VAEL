"""Unit tests for pre-save secret and PII redaction."""

from __future__ import annotations

from vael.core.redactor import REDACTED, scrub_source_fields, scrub_text


def test_scrubs_connection_url_passwords() -> None:
    text = (
        "Connect to postgresql://vael:SuperSecret123@127.0.0.1:5432/vael "
        "and redis://:redispass99@localhost:6379/0 "
        "or https://alice:my-token@example.com/repo"
    )
    res = scrub_text(text)
    assert "SuperSecret123" not in res.text
    assert "redispass99" not in res.text
    assert "my-token" not in res.text
    assert f"postgresql://vael:{REDACTED}@127.0.0.1:5432/vael" in res.text
    assert f"redis://:{REDACTED}@localhost:6379/0" in res.text
    assert f"https://alice:{REDACTED}@example.com/repo" in res.text
    assert res.redaction_count == 3


def test_scrubs_api_keys_bearer_and_kv_secrets() -> None:
    text = (
        "Authorization: Bearer abcdef1234567890\n"
        "OPENAI_KEY sk-proj-1234567890abcdef1234567890\n"
        "password=my_plain_password\n"
        "SSN: 123-45-6789\n"
    )
    res = scrub_text(text)
    assert "abcdef1234567890" not in res.text
    assert "sk-proj-1234567890abcdef1234567890" not in res.text
    assert "my_plain_password" not in res.text
    assert "123-45-6789" not in res.text
    assert res.redaction_count == 4


def test_scrub_source_fields_scrubs_content_title_and_uri() -> None:
    res = scrub_source_fields(
        content="Notes with api_key=secret_value_12345",
        title="DB setup postgresql://admin:topsecret@db.internal:5432/prod",
        uri="https://user:uripass@wiki.local/page",
    )
    assert "secret_value_12345" not in res.content
    assert "topsecret" not in res.title
    assert "uripass" not in res.uri
    assert res.total_redactions == 3
