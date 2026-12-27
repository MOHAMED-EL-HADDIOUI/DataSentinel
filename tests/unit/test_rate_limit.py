from __future__ import annotations

import time

import redis
from datasentinel_application.settings import Settings

from datasentinel_api.rate_limit import (
    InMemoryRateLimiter,
    ValkeyRateLimiter,
    build_rate_limiter,
)


def test_in_memory_rate_limiter_limits_and_retries() -> None:
    limiter = InMemoryRateLimiter()
    assert limiter.check("k", 2, 60) == (True, 0)
    assert limiter.check("k", 2, 60) == (True, 0)
    allowed, retry = limiter.check("k", 2, 60)
    assert allowed is False and 1 <= retry <= 60
    assert limiter.check("other", 2, 60) == (True, 0)
    limiter.close()


def test_in_memory_rate_limiter_window_expiry() -> None:
    limiter = InMemoryRateLimiter()
    assert limiter.check("k", 1, 0.05) == (True, 0)  # type: ignore[arg-type]
    assert limiter.check("k", 1, 0.05)[0] is False
    time.sleep(0.08)
    assert limiter.check("k", 1, 0.05)[0] is True


def test_build_rate_limiter_selects_backend() -> None:
    memory = build_rate_limiter(Settings(_env_file=None, app_env="test"))
    assert isinstance(memory, InMemoryRateLimiter)
    valkey = build_rate_limiter(
        Settings(
            _env_file=None,
            app_env="test",
            rate_limit_backend="valkey",
            rate_limit_redis_url="redis://localhost:6379/9",
        )
    )
    assert isinstance(valkey, ValkeyRateLimiter)
    # Falls back to the Celery broker URL when no dedicated URL is configured.
    broker = build_rate_limiter(
        Settings(
            _env_file=None,
            app_env="test",
            rate_limit_backend="valkey",
            celery_broker_url="redis://localhost:6379/8",
            rate_limit_redis_url="",
        )
    )
    assert isinstance(broker, ValkeyRateLimiter)
    valkey.close()
    broker.close()


class _FailingScript:
    def __call__(self, **_kwargs):
        raise redis.RedisError("valkey unavailable")


class _FailingRedis:
    def register_script(self, _script: str):
        return _FailingScript()

    def close(self) -> None:
        return None


def test_valkey_rate_limiter_falls_back_when_backend_unavailable(monkeypatch) -> None:
    monkeypatch.setattr(redis.Redis, "from_url", lambda *_a, **_kw: _FailingRedis())
    limiter = ValkeyRateLimiter("redis://localhost:6379/9", prefix="test:")
    assert limiter.check("key", 2, 60) == (True, 0)
    assert limiter.check("key", 2, 60) == (True, 0)
    allowed, retry = limiter.check("key", 2, 60)
    assert allowed is False and retry >= 1
    limiter.close()
