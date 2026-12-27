from __future__ import annotations

import logging

import pytest
from datasentinel_application.security import (
    FernetSecretCipher,
    SecretDecryptionError,
    redact_text,
    validate_outbound_url,
)
from datasentinel_application.settings import Settings
from datasentinel_domain.credentials import (
    generate_api_key,
    generate_session_token,
    hash_api_key,
    hash_password,
    hash_session_token,
    verify_password,
)
from datasentinel_domain.errors import RuleError
from datasentinel_observability.logging import _redact_processor

pytestmark = pytest.mark.unit


def test_password_hashing_scrypt() -> None:
    encoded = hash_password("correct horse battery staple")
    assert encoded.startswith("scrypt$")
    assert "correct horse" not in encoded
    assert verify_password("correct horse battery staple", encoded)
    assert not verify_password("wrong password", encoded)
    assert not verify_password("x", "not-a-hash")
    # Salts differ between calls.
    assert hash_password("correct horse battery staple") != encoded
    with pytest.raises(ValueError):
        hash_password("short")


def test_api_and_session_tokens() -> None:
    secret, prefix, digest = generate_api_key()
    assert secret.startswith("ds_") and len(secret) > 40
    assert secret.startswith(prefix) and len(prefix) == 12
    assert digest == hash_api_key(secret) and digest != secret
    token = generate_session_token()
    assert len(token) >= 32
    assert hash_session_token(token) != token
    assert len(hash_session_token(token)) == 64


def test_fernet_cipher_round_trip_and_tamper() -> None:
    from cryptography.fernet import Fernet

    cipher = FernetSecretCipher(Fernet.generate_key())
    token = cipher.encrypt('{"password": "hunter2"}')
    assert "hunter2" not in token
    assert cipher.decrypt(token) == '{"password": "hunter2"}'
    with pytest.raises(SecretDecryptionError):
        cipher.decrypt(token[:-2] + "xx")
    with pytest.raises(ValueError):
        FernetSecretCipher(b"not-a-key")


def test_redaction_helpers() -> None:
    text = "connecting with password=hunter2 to host"
    assert "hunter2" not in redact_text(text, ["hunter2"])
    event = _redact_processor(
        None, "info", {"event": "login", "password": "p", "api_key": "k", "nested": "ok"}
    )
    assert event["password"] == "***REDACTED***"
    assert event["api_key"] == "***REDACTED***"
    assert event["nested"] == "ok"
    assert logging.getLogger("x") is not None


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/x",
        "file:///etc/passwd",
        "http://user:pass@example.com/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[fd00:ec2::254]/",
        "not-a-url",
        "",
    ],
)
def test_outbound_url_rejects_unsafe_targets(url: str) -> None:
    with pytest.raises(RuleError):
        validate_outbound_url(url, allow_private_hosts=True)


def test_outbound_url_private_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    # Resolve localhost deterministically if DNS is available.
    with pytest.raises(RuleError):
        validate_outbound_url("http://127.0.0.1:9099/hook", allow_private_hosts=False)
    assert (
        validate_outbound_url("http://127.0.0.1:9099/hook", allow_private_hosts=True)
        == "http://127.0.0.1:9099/hook"
    )
    with pytest.raises(RuleError):
        validate_outbound_url("http://10.0.0.5/hook", allow_private_hosts=False)
    assert validate_outbound_url("http://10.0.0.5/hook", allow_private_hosts=True)
    assert validate_outbound_url("https://93.184.216.34/hook", allow_private_hosts=False)


def test_pinned_network_backend_uses_validated_ip_but_preserves_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpcore
    from datasentinel_outbound.http import PinnedNetworkBackend

    captured: list[tuple[str, int]] = []

    def fake_connect(self, host, port, timeout=None, local_address=None, socket_options=None):
        captured.append((host, port))
        return object()

    monkeypatch.setattr(httpcore.SyncBackend, "connect_tcp", fake_connect)
    backend = PinnedNetworkBackend("hooks.example.com", "203.0.113.10")
    backend.connect_tcp("hooks.example.com", 443)
    backend.connect_tcp("other.example.com", 80)
    assert captured == [("203.0.113.10", 443), ("other.example.com", 80)]


def test_logging_trace_context_processor(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from datasentinel_observability import logging as obs_logging

    span_context = SimpleNamespace(is_valid=True, trace_id=0xABC, span_id=0xDEF)
    monkeypatch.setattr(
        obs_logging.trace,
        "get_current_span",
        lambda: SimpleNamespace(get_span_context=lambda: span_context),
    )
    event = obs_logging._add_trace_context(None, "info", {"event": "request_completed"})
    assert event["trace_id"] == f"{0xABC:032x}"
    assert event["span_id"] == f"{0xDEF:016x}"
    invalid = SimpleNamespace(is_valid=False, trace_id=0, span_id=0)
    monkeypatch.setattr(
        obs_logging.trace,
        "get_current_span",
        lambda: SimpleNamespace(get_span_context=lambda: invalid),
    )
    assert "trace_id" not in obs_logging._add_trace_context(None, "info", {"event": "x"})


def test_task_trace_binds_traceparent_and_celery_ack_policy() -> None:
    from datasentinel_application.trace_context import bind_traceparent, current_traceparent

    from datasentinel_worker.celery_app import celery_app
    from datasentinel_worker.tracing import task_trace

    traceparent = "00-" + "5" * 32 + "-" + "6" * 16 + "-01"
    with bind_traceparent("00-" + "7" * 32 + "-" + "8" * 16 + "-01"):
        with task_trace("unit-task", traceparent):
            assert current_traceparent() == traceparent
        assert current_traceparent() == "00-" + "7" * 32 + "-" + "8" * 16 + "-01"
    assert current_traceparent() is None
    assert celery_app.conf.task_acks_late is True
    assert celery_app.conf.task_acks_on_failure_or_timeout is False
    assert celery_app.conf.task_reject_on_worker_lost is True


def test_production_settings_validation() -> None:
    # Development defaults are fine.
    Settings(app_env="development", _env_file=None).validate_for_runtime()
    with pytest.raises(RuntimeError):
        Settings(app_env="production", _env_file=None).validate_for_runtime()
    strong = Settings(
        app_env="production",
        _env_file=None,
        session_secret="x" * 48,
        encryption_key="a" * 44,
        cors_origins=["https://app.example.com"],
    )
    strong.validate_for_runtime()
    weak_cors = Settings(
        app_env="production",
        _env_file=None,
        session_secret="x" * 48,
        encryption_key="a" * 44,
        cors_origins=["*"],
    )
    with pytest.raises(RuntimeError):
        weak_cors.validate_for_runtime()


def test_env_prefix_aliases(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS", "true")
    monkeypatch.setenv("DATASENTINEL_ALLOWED_FILE_ROOTS", "examples/sample-data, /tmp/x")
    monkeypatch.setenv("DATASENTINEL_ENCRYPTION_KEY", "k" * 44)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.allow_private_source_hosts is True
    assert settings.allowed_file_roots == ["examples/sample-data", "/tmp/x"]
    assert settings.encryption_key == "k" * 44
