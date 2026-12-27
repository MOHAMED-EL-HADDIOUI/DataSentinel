# ADR-0002: PostgreSQL metadata store, transactional outbox and Celery/Valkey execution

- Status: Accepted
- Date: 2026-11-10
- Owners: System Architect, Worker Engineer

## Context

Runs (discovery, profiling, validation) are long-running and must not block HTTP requests. Results, incidents, notification deliveries and asset health must stay consistent even when workers crash or tasks are redelivered. The queue must be open-source and Redis-protocol compatible.

## Decision

- **PostgreSQL 18** is the single source of truth. UUID string primary keys, timezone-aware UTC timestamps, JSONB for validated specs/configs/snapshots, explicit foreign keys, unique/partial indexes (partial unique index enforces one unresolved incident per asset+fingerprint).
- **Transactional outbox**: API/worker write an `outbox_events` row in the same database transaction as the state change (run creation, notification delivery). A Celery Beat task (`publish_outbox`, every 2 s) publishes unpublished rows to Celery with deterministic task ids and marks them published; failures increment `attempts`/`last_error` and are retried.
- **Celery 5.7 + Valkey 9** broker/result backend. Workers use `acks_late`, `prefetch_multiplier=1`, `reject_on_worker_lost`; per-run idempotency is enforced by an atomic `UPDATE runs SET status='RUNNING' WHERE status='QUEUED'` claim. Duplicate deliveries see a terminal/already-running run and exit without side effects.
- **Run finalization is atomic**: within one transaction the worker writes check results, metric observations, baseline models, incidents, incident events, notification delivery + outbox rows, asset health and the run's terminal SUCCEEDED state. A crash therefore cannot leave an incident without its notification outbox entry or a succeeded run without results.
- **Failure handling**: transient connector errors requeue the run with `attempt_count+1`, exponential backoff + jitter via Celery `self.retry`; permanent errors fail immediately; check timeouts surface as `ERROR` results; a `recover_stuck_runs` beat task requeues RUNNING runs whose heartbeat is older than `run_stuck_after_seconds` (up to max attempts) and times out exhausted ones. Scheduler, outbox and recovery tasks take short Valkey `SET NX` locks and are idempotent.
- **Scheduling**: optional in-process cron (`schedule.mode: datasentinel`) is evaluated by a beat task every 20 s against the current UTC minute with idempotency key `schedule:<contract>:<minute>`.

## Alternatives considered

- Postgres-as-queue (`SKIP LOCKED` polling only): simpler, but Celery + Valkey matches the specification and gives retries/scheduling primitives. Kept the outbox so broker outages don't lose work.
- Redis instead of Valkey: Valkey is BSD-licensed and protocol compatible; Celery is configured with `redis://` URLs, which Valkey speaks natively.

## Consequences

- At-least-once task delivery; idempotent handlers are mandatory and tested.
- Beat must run as a single logical instance (documented in the runbook).
- No raw customer rows are stored in the metadata database.

## Validation

Integration tests cover outbox retry/publish, duplicate enqueue, claim idempotency, transient requeue/backoff, permanent failures, timeouts, cancellation, stuck-run recovery, scheduled enqueue idempotency and notification dedupe.
