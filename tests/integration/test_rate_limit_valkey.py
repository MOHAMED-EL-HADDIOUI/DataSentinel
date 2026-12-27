from __future__ import annotations

import os
import uuid

import pytest
import redis
from datasentinel_application.settings import Settings

from datasentinel_api.main import create_app
from datasentinel_api.rate_limit import ValkeyRateLimiter

pytestmark = pytest.mark.integration

VALKEY_URL = os.environ.get("TEST_VALKEY_URL", "redis://localhost:6379/3")


def _valkey_available() -> bool:
    try:
        client = redis.Redis.from_url(VALKEY_URL, socket_connect_timeout=1, socket_timeout=1)
        try:
            return bool(client.ping())
        finally:
            client.close()
    except redis.RedisError:
        return False


def test_valkey_rate_limiter_shared_window_and_retry_after() -> None:
    if not _valkey_available():
        pytest.skip("Valkey/Redis is not available for distributed rate-limit test")
    prefix = f"datasentinel:test:{uuid.uuid4().hex}:"
    first = ValkeyRateLimiter(VALKEY_URL, prefix=prefix)
    second = ValkeyRateLimiter(VALKEY_URL, prefix=prefix)
    key = "auth:login:203.0.113.10"
    other = "auth:login:203.0.113.11"
    try:
        assert first.check(key, 2, 60) == (True, 0)
        # Second replica sees the hit recorded by the first replica.
        assert second.check(key, 2, 60) == (True, 0)
        allowed, retry = first.check(key, 2, 60)
        assert allowed is False and 1 <= retry <= 61
        assert second.check(key, 2, 60)[0] is False
        assert second.check(other, 2, 60) == (True, 0)
        # TTL is refreshed on writes.
        ttl = first.client.ttl(f"{prefix}{key}")
        assert 0 < ttl <= 61
    finally:
        first.client.delete(f"{prefix}{key}", f"{prefix}{other}")
        first.close()
        second.close()


def test_app_uses_configured_valkey_rate_limiter(test_settings: Settings) -> None:
    if not _valkey_available():
        pytest.skip("Valkey/Redis is not available for distributed rate-limit test")
    settings = test_settings.model_copy(
        update={"rate_limit_backend": "valkey", "rate_limit_redis_url": VALKEY_URL}
    )
    application = create_app(settings)
    try:
        assert isinstance(application.state.rate_limiter, ValkeyRateLimiter)
        assert application.state.app_state.rate_limiter is application.state.rate_limiter
    finally:
        application.state.rate_limiter.close()
        application.state.engine.dispose()
