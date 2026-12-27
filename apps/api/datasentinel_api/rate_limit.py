from __future__ import annotations

import threading
import time
import uuid
from collections import defaultdict, deque
from typing import Any, cast

import redis
import structlog
from fastapi import Request

from datasentinel_api.errors import ApiError

log = structlog.get_logger("datasentinel.rate_limit")


class InMemoryRateLimiter:
    """Sliding-window in-memory limiter for expensive/auth endpoints.

    Suitable for a single API process (local/single-host deployment). For
    multi-replica deployments set ``RATE_LIMIT_BACKEND=valkey`` so all API
    replicas share the same window state.
    """

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, limit: int, window_seconds: int = 60) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            bucket = self._hits[key]
            cutoff = now - window_seconds
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, int(bucket[0] + window_seconds - now))
                return False, retry_after
            bucket.append(now)
            return True, 0

    def close(self) -> None:
        return None


class ValkeyRateLimiter:
    """Distributed sliding-window limiter backed by Valkey/Redis sorted sets.

    The Lua script atomically prunes expired entries, checks the limit, records
    the hit and refreshes the key TTL. If Valkey is unreachable the limiter logs
    a warning and falls back to a per-process in-memory window so auth and
    ingestion endpoints keep enforcing a local limit instead of failing open.
    """

    _SCRIPT = """
    local key = KEYS[1]
    local now = tonumber(ARGV[1])
    local window = tonumber(ARGV[2])
    local limit = tonumber(ARGV[3])
    local member = ARGV[4]
    redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)
    local count = redis.call('ZCARD', key)
    if count >= limit then
      local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
      local retry = window
      if oldest[2] then
        retry = math.max(1, math.ceil(tonumber(oldest[2]) + window - now))
      end
      return {0, retry}
    end
    redis.call('ZADD', key, now, member)
    redis.call('EXPIRE', key, window + 1)
    return {1, 0}
    """

    def __init__(
        self,
        url: str,
        *,
        prefix: str = "datasentinel:ratelimit:",
        timeout_seconds: float = 1.0,
        fallback: InMemoryRateLimiter | None = None,
    ) -> None:
        self.prefix = prefix
        self.client = redis.Redis.from_url(
            url,
            socket_connect_timeout=timeout_seconds,
            socket_timeout=timeout_seconds,
            decode_responses=True,
        )
        self._script = self.client.register_script(self._SCRIPT)
        self._fallback = fallback or InMemoryRateLimiter()

    def check(self, key: str, limit: int, window_seconds: int = 60) -> tuple[bool, int]:
        now = time.time()
        member = f"{time.time_ns()}:{uuid.uuid4().hex}"
        redis_key = f"{self.prefix}{key}"
        try:
            result = cast(
                Any,
                self._script(keys=[redis_key], args=[now, window_seconds, limit, member]),
            )
            allowed, retry_after = result
            return bool(int(allowed)), int(retry_after)
        except redis.RedisError as exc:
            log.warning("rate_limit_backend_unavailable", error=exc.__class__.__name__)
            return self._fallback.check(key, limit, window_seconds)

    def close(self) -> None:
        self.client.close()


def build_rate_limiter(settings: object) -> InMemoryRateLimiter | ValkeyRateLimiter:
    backend = getattr(settings, "rate_limit_backend", "memory")
    if backend == "valkey":
        url = getattr(settings, "rate_limit_redis_url", "") or getattr(
            settings, "celery_broker_url", "redis://localhost:6379/0"
        )
        return ValkeyRateLimiter(str(url))
    return InMemoryRateLimiter()


def client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def enforce_rate_limit(request: Request, key: str, limit: int, window_seconds: int = 60) -> None:
    limiter: InMemoryRateLimiter | ValkeyRateLimiter | None = getattr(
        request.app.state, "rate_limiter", None
    )
    if limiter is None:
        return
    allowed, retry_after = limiter.check(key, limit, window_seconds)
    if not allowed:
        raise ApiError(
            429,
            "rate_limited",
            "Too many requests. Please retry later.",
            headers={"Retry-After": str(retry_after)},
        )
