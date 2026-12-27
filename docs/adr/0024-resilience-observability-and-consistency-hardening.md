# ADR-0024: Resilience, consistency and observability hardening

- Status: Accepted
- Date: 2026-12-22
- Owners: Backend/API Engineer, Platform/Infrastructure Engineer, Security Engineer

## Context

The 20-concept compliance audit (`docs/operations/system-design-compliance.md`) identified actionable gaps: no outbox/delivery dead-letter replay, no outbound circuit breaker, no optimistic concurrency on notification channel updates, a DNS-rebinding window between URL validation and outbound connection, no database-backed transactional retry for deadlock/serialization failures, scheduler safety relying on TTL Valkey locks without a database lock, incomplete trace/alert/observability coverage, missing per-org sort indexes/query-count tests, and missing CDN/LB hardening details.

## Assumptions

- Same scale assumptions as the compliance matrix: single-region profile B/C, ~10M rows in hot metadata tables, tens of API reads/s, 2 worker processes × 2 replicas by default.
- No user-supplied SLO numbers; use documented API targets (<300 ms p95 reads, <700 ms p95 writes) and 99.9% non-5xx availability as alert thresholds to tune with real traffic.
- Production HA PostgreSQL/Valkey depends on external managed infrastructure; this change provides safe application-side behavior, backups/restore drill script, Kubernetes disruption guards and documented failover boundaries, and marks real managed failover as environment-limited where it cannot be run locally.

## Design brief (before coding)

| # | Concept | Status | Decision |
| --- | --- | --- | --- |
| 1 | DNS | APPLIES | Resolve and validate outbound destination once, then connect via a pinned httpcore network backend to the validated IP while preserving original Host/SNI; no second DNS lookup on the request path. |
| 2 | Load balancing | APPLIES | Add preStop drain to API/web pods, PDBs for multi-replica workloads, verify stateless multi-instance behavior and run a local failover proxy drill; keep DB-backed sessions. |
| 3 | CDNs | APPLIES | Preserve hashed immutable static caching and add `Cache-Control: no-store` on all API/metrics responses; verify headers with curl. |
| 4 | Caching | N/A | No application data cache; all reads hit PostgreSQL and responses are no-store. Revisit only if measured read latency misses targets. |
| 5 | Rate limiting | APPLIES | Retain sliding-window memory/Valkey limiter with local fallback, 429/Retry-After and burst/shared-store tests. |
| 6 | Horizontal scaling | APPLIES | Stateless API/web, DB sessions, shared Valkey rate limiter, workers stateless, singleton beat with DB advisory locks; run 2-instance session and lock tests. |
| 7 | SQL vs NoSQL | APPLIES | Extend PostgreSQL schema via Alembic for DLQ/trace/version/circuit fields and indexes; Valkey remains ephemeral transport/cache-free coordination. |
| 8 | Indexing | APPLIES | Add composite/expression indexes for tenant list sorts (channels, assets, runs, deliveries, audit, outbox) and query-count regression tests + EXPLAIN checks. |
| 9 | ACID transactions | APPLIES | Translate PostgreSQL 40P01/40001 into retryable application transaction error, retry whole DB service operations with bounded backoff+jitter, keep failure-injection rollback tests. |
| 10 | Replication | APPLIES | Explicit single-primary read/write routing (no replica lag), documented managed-HA failover/RPO/RTO, reproducible backup/restore drill script run here; actual managed failover remains environment-unverified. |
| 11 | Sharding | N/A | Below stated 10M-row/throughput thresholds; threshold recorded in compliance matrix. |
| 12 | Consistent hashing | N/A | No custom key partitioning; single PostgreSQL owner and single Valkey instance. |
| 13 | CAP theorem | APPLIES | Document consistency-first PostgreSQL, availability-first local rate-limit fallback, durable outbox during broker outage, and bounded timeouts; verify slow-dependency fail-fast. |
| 14 | Eventual consistency | APPLIES | Keep outbox async state/visibility/reconciliation; add notification channel `version` + `expected_version`/409 conflict so concurrent PATCHes cannot silently overwrite. |
| 15 | Consensus | APPLIES | Use PostgreSQL session advisory locks for scheduler leadership (released on connection loss) plus existing Valkey fast lock; no custom consensus code. |
| 16 | Message queues | APPLIES | Add outbox `dead_lettered_at`/max attempts, skip dead letters from publishing, replay API/audit, failed delivery retry API/UI, dead-letter gauge and poison/redelivery tests. |
| 17 | Idempotency | APPLIES | Retain run/delivery/schedule idempotency; add outbound `X-DataSentinel-Delivery` header and idempotent/replayable delivery retry semantics with tests. |
| 18 | Microservices | APPLIES | Keep documented modular monolith boundaries; add outbox admin use case in application layer and API adapter; regenerate versioned OpenAPI/TS client. |
| 19 | Circuit breakers | APPLIES | Persist per-channel consecutive failure count + open-until in PostgreSQL; closed/open/half-open behavior with configurable threshold/cooldown, fast-fail failed delivery, metrics/logs, and slow/down/recovery tests. |
| 20 | Observability | APPLIES | Add structured request completion logs, trace_id/span_id in logs, request trace context propagation API→outbox→worker→outbound HTTP, SQLAlchemy/worker spans, DB pool/process saturation metrics, Prometheus SLO alert rules; verify live fake OTLP collector and rule tests. |

## Alternatives considered

- Valkey-only circuit breaker state: rejected because Valkey outage/wrong DB could reset breaker state; channel row in PostgreSQL is durable and tenant-scoped.
- Retrying SQLAlchemy `commit()` in place: rejected because a failed transaction loses prior statements; retry the whole application service operation after rollback.
- Rewriting outbound URLs to IP literals: rejected because HTTPS SNI/certificate validation and Host headers would break; use a pinned network backend preserving URL host.
- Separate read replica configuration without consumer code changes: rejected for v0.1; no app read routing exists, so primary-only reads avoid stale data and replica-lag complexity. Revisit when read load saturates the primary.

## Consequences and verification

- One migration adds columns/indexes; existing rows are backfilled for delivery organization scope.
- New endpoints/fields/extensions are covered by OpenAPI/TS regeneration, integration tests, SDK/CLI updates where applicable.
- Runtime verification: full backend/frontend gates, Playwright, live API/web/SDK/CLI smoke, restore drill, LB failover proxy drill, rate-limit burst, slow dependency timeout/circuit test, fake OTLP collector trace log check, EXPLAIN plans.
- The compliance matrix is updated with actual evidence and any environment-limited residuals (managed PostgreSQL/Valkey failover, production Kubernetes ingress/Alertmanager delivery) clearly marked.
