# ADR-0011: Optional Valkey-backed distributed rate limiter

- Status: Accepted
- Date: 2026-12-21
- Owners: Backend/API Engineer, Security Engineer

## Context

The v0.1.0 API used an in-process sliding-window rate limiter. That is correct for a single API process (Compose profile B) but with multiple API replicas behind a load balancer each replica allowed `limit` requests per window, effectively multiplying the login/ingest/profile limits by the replica count.

## Decision

- Extend `Settings` with `rate_limit_backend: Literal["memory", "valkey"] = "memory"` (`RATE_LIMIT_BACKEND`) and `rate_limit_redis_url: str = ""` (`RATE_LIMIT_REDIS_URL`, defaults to `CELERY_BROKER_URL` when empty).
- Keep `InMemoryRateLimiter` as the default for local/dev/single-process use.
- Add `ValkeyRateLimiter` using a single atomic Lua script over a Redis/Valkey sorted set per key:
  - prune entries older than `now - window`, return `{0, retry_after}` when `ZCARD >= limit` (retry computed from the oldest score), otherwise `ZADD` a unique member and refresh `EXPIRE key window+1`.
  - Uses wall-clock `time.time()` (shared across processes) and a configurable key prefix `datasentinel:ratelimit:`.
  - Redis timeouts are bounded (1 s connect/read by default) so a slow broker cannot hang request handling.
  - On `redis.RedisError` the limiter logs a safe warning (`rate_limit_backend_unavailable` with exception class only) and falls back to a per-process `InMemoryRateLimiter` window, preserving local protection without taking auth/ingestion offline.
- `build_rate_limiter(settings)` selects the implementation; `create_app` uses it and closes the Redis client on shutdown. Production startup logs a `rate_limit_in_memory` warning if the memory backend is selected.
- API package declares `redis>=6.4,<8` explicitly (previously transitive through Celery in worker only).

## Alternatives considered

- Fixed-window counters (`INCR` + `EXPIRE`): simpler but permits burst doubling at window boundaries; sliding-window sorted sets keep semantics identical to the in-memory limiter.
- Token bucket: different semantics from existing tests/docs; not worth changing.
- Gateway-only rate limiting: rejected as the sole mechanism; application limits protect individual auth/ingest endpoints even when the gateway does not.
- Fail closed on Valkey outage: availability tradeoff; per-process fallback keeps a local limit while logging the outage. Operators needing strict fail-closed behaviour can enforce it at the gateway/network layer.

## Consequences

- Multi-replica deployments should set `RATE_LIMIT_BACKEND=valkey`; Compose/local defaults remain `memory`.
- Kubernetes manifests set `RATE_LIMIT_BACKEND=valkey` and `RATE_LIMIT_REDIS_URL=redis://valkey:6379/2`.
- Rate-limit keys include client IP or org id; they are stored in Valkey (private) and not logged. No schema/API changes.

## Validation

`tests/unit/test_rate_limit.py` (in-memory window/expiry, backend selection, fallback on Redis error) and `tests/integration/test_rate_limit_valkey.py` (two limiter instances sharing state/retry-after/TTL against real Valkey; app wiring with valkey backend).
