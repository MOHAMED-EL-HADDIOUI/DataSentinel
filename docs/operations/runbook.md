# Operations runbook

## Deployment profiles

| Profile | Use | How |
| --- | --- | --- |
| A — Local demo | Development, evaluation | `docker compose up -d postgres valkey`; run API/worker/beat/web locally (`scripts/dev-services.sh`, `scripts/web-services.sh`) |
| B — Single team | One host or small VM | `docker compose --profile full up -d`, TLS reverse proxy in front of web/API, managed backups, real `SESSION_SECRET` + `DATASENTINEL_ENCRYPTION_KEY`, SMTP configured |
| C — Larger installation | Separate API/worker pools | Kubernetes manifests in `deployments/kubernetes/` (or Compose scaled), external PostgreSQL/Valkey recommended, `RATE_LIMIT_BACKEND=valkey` for multiple API replicas, dedicated worker pools, external OTel backend, object storage adapter for artefacts (future) |

Environment variables are documented in `.env.example`. In production (`APP_ENV=production`) startup fails fast when `SESSION_SECRET` is weak/default, `DATASENTINEL_ENCRYPTION_KEY` is missing, or CORS is `*`. API docs/OpenAPI are disabled; `/system/metrics` requires `DATASENTINEL_METRICS_TOKEN` (otherwise 404).

Compose resource limits (profile B defaults, adjust for your hardware): PostgreSQL 1 CPU / 1 GB, Valkey 0.5 CPU / 512 MB, API 1 CPU / 768 MB, worker 2 CPU / 2 GB, scheduler 0.5 CPU / 384 MB, web 1 CPU / 768 MB. The observability stack adds otel-collector 0.5 CPU / 256 MB, Prometheus 0.5 CPU / 512 MB and Grafana 0.5 CPU / 512 MB. Each worker process carries its own DuckDB/Polars memory footprint — scale replicas with `docker compose up -d --scale worker=2` only after raising host memory accordingly.

## Service topology

| Service | Compose service | Command | Notes |
| --- | --- | --- | --- |
| API | `api` | `uvicorn datasentinel_api.main:create_app --factory --host 0.0.0.0 --port 8000` | Runs `alembic upgrade head` before start in Compose |
| Worker | `worker` | `celery -A datasentinel_worker.celery_app:celery_app worker -Q datasentinel --concurrency=2` | Scale replicas horizontally; tasks are idempotent |
| Scheduler / outbox publisher | `scheduler` | `celery -A datasentinel_worker.celery_app:celery_app beat ...` | **Exactly one** active beat instance. Scheduler tasks take a session-scoped PostgreSQL advisory lock (plus a Valkey fast lock) and are idempotent if duplicated briefly |
| Web | `web` | `node apps/web/server.js` (standalone) | Needs `DATASENTINEL_API_INTERNAL_URL` reachable at runtime |
| PostgreSQL | `postgres` | `postgres:18-alpine` | Metadata store |
| Valkey | `valkey` | `valkey/valkey:9-alpine` | Broker/result backend + scheduler locks |

Beat schedule (20 s / 2 s / 30 s): `publish_outbox`, `enqueue_scheduled_runs`, `recover_stuck_runs`.

## Configuration reference (selected)

| Variable | Default | Purpose |
| --- | --- | --- |
| `APP_ENV` | `development` | `development` / `test` / `production` |
| `DATABASE_URL` | local compose DSN | PostgreSQL DSN (`postgresql+psycopg://…`); Compose/K8s runtime pods use the least-privilege `datasentinel_app` role |
| `MIGRATION_DATABASE_URL` | unset | Optional owner/migration DSN for `alembic`; set by Compose API startup migration; Kubernetes migration Job uses owner `DATABASE_URL` |
| `CELERY_BROKER_URL` / `CELERY_RESULT_BACKEND` | `redis://localhost:6379/0` `/1` | Valkey endpoints (Redis protocol) |
| `RATE_LIMIT_BACKEND` | `memory` | `memory` (single API process) or `valkey` (shared sliding-window limiter across replicas) |
| `RATE_LIMIT_REDIS_URL` | empty → `CELERY_BROKER_URL` | Dedicated Redis/Valkey URL for the distributed rate limiter when backend is `valkey` |
| `SESSION_SECRET` | dev placeholder | Required strong value in production |
| `DATASENTINEL_ENCRYPTION_KEY` | derived in dev | Fernet key for secrets at rest; **must be stable** — rotating it requires re-encrypting `data_sources.secret_encrypted` / `notification_channels.secret_encrypted` |
| `DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS` | `false` | Allow loopback/private DB hosts and webhook targets (local dev only) |
| `DATASENTINEL_ALLOWED_FILE_ROOTS` | `examples/sample-data,/tmp/datasentinel` | Comma-separated roots local file/DuckDB connectors may read |
| `DATASENTINEL_METRICS_TOKEN` | empty | Enables token-protected Prometheus metrics |
| `RUN_MAX_ATTEMPTS`→ `run_max_attempts` | `3` | Attempts per run (env name `RUN_MAX_ATTEMPTS`) |
| `run_stuck_after_seconds` (`RUN_STUCK_AFTER_SECONDS`) | `300` | Heartbeat age before a RUNNING run is considered stuck |
| `PUBLIC_BASE_URL` | `http://localhost:3000` | Used in notification links; HTTPS switches cookies to `Secure` |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_STARTTLS` | empty | Email channel delivery |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | empty | Enables OTLP HTTP trace export and API/worker OpenTelemetry spans (SQLAlchemy cursor spans are emitted by a lightweight internal instrumentor); `trace_id`/`span_id` are added to logs |
| `NOTIFICATION_CIRCUIT_BREAKER_THRESHOLD` | `5` | Consecutive retryable failures that open a channel circuit breaker |
| `NOTIFICATION_CIRCUIT_BREAKER_COOLDOWN_SECONDS` | `60` | Open cooldown before a half-open probe delivery is allowed |
| `OUTBOX_MAX_ATTEMPTS` | `10` | Dispatch failures before an outbox event is dead-lettered (replayable via API/CLI) |
| `NEXT_PUBLIC_API_BASE_URL` | `/api/backend` | Browser base path for the generated client |
| `DATASENTINEL_API_INTERNAL_URL` | `http://localhost:8000` | Runtime target for Next.js server components and the `/api/backend` proxy |

### Read/write routing and failover boundary

- **Primary-only by default:** all API/worker reads and writes go to the PostgreSQL primary (`DATABASE_URL`); there is no hidden read-replica routing, so replica lag/read-your-writes anomalies do not occur. `pool_pre_ping=True`/`pool_recycle=1800` reconnect safely after managed failover/DNS changes.
- **Least-privilege database roles:** Compose (`full` profile) and Kubernetes now separate the PostgreSQL bootstrap owner/migration role (`datasentinel`, used only by `alembic` via `MIGRATION_DATABASE_URL` in Compose / `DATABASE_URL` in the migration Job) from the runtime role `datasentinel_app` used by API/worker/scheduler (`DATABASE_URL_APP` / Compose `DATABASE_URL`). `deployments/postgres/init-app-role.sh` (and its Kubernetes ConfigMap copy) creates the runtime role with `NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT`, `CONNECT`, `USAGE` on `public`, `SELECT/INSERT/UPDATE/DELETE` on tables and `USAGE/SELECT` on sequences, plus default privileges for future migration-created tables. For an existing local volume run `docker compose exec postgres /docker-entrypoint-initdb.d/10-datasentinel-app-role.sh` once (new volumes run it automatically); for managed production PostgreSQL have your database administrator provision the same split roles with separate credentials stored in a secret manager. Do not reuse the bootstrap/owner role for runtime pods in production.
- **HA expectation:** the Kubernetes manifests keep single-node PostgreSQL/Valkey for evaluation. Production deployments must point `DATABASE_URL`/`CELERY_BROKER_URL`/`RATE_LIMIT_REDIS_URL` at managed HA PostgreSQL/Valkey with PITR and test their failover RPO/RTO; application-level scheduler work is protected by a PostgreSQL session advisory lock so duplicate runners cannot overlap on the primary.
- **Backups:** `scripts/backup_restore_drill.sh` automates a compressed `pg_dump -Fc`, restore into a fresh scratch database, Alembic head/table-count check and row-count comparison, then cleans up. Keep `DATASENTINEL_ENCRYPTION_KEY` separate from backups so encrypted source/channel secrets can be restored.

- System design compliance matrix (20-concept brief, assumptions, evidence and open risks): [`system-design-compliance.md`](system-design-compliance.md).

## Backups & restore

Back up **PostgreSQL** (source of truth) and the encryption key (stored separately in a secret manager). No customer data lives in DataSentinel volumes beyond aggregate metadata; local file sources and source databases are backed up by their own owners.

```bash
# Backup
docker compose exec -T postgres pg_dump -U datasentinel -d datasentinel -Fc > backup-$(date +%F).dump

# Restore into a fresh database (tested procedure)
docker compose stop api worker scheduler
docker compose exec -T postgres createdb -U datasentinel datasentinel_restore
docker compose exec -T postgres pg_restore -U datasentinel -d datasentinel_restore --no-owner < backup-YYYY-MM-DD.dump
# Point DATABASE_URL at datasentinel_restore, start services, verify:
curl -fsS http://localhost:8000/health/ready
uv run alembic current   # should show head
docker compose start api worker scheduler
```

Restore drill checklist: verify `alembic current` is at head, sign in, check overview counts, trigger a profile run, and confirm a failing contract still opens/reuses incidents. Keep the encryption key with the backup — without it stored source/webhook secrets cannot be decrypted and must be re-entered.

A recorded drill from 2026-12-23 (compressed dump, restore into a fresh scratch database, `alembic_version`/table-count verification and row-count comparison) is documented with actual outputs in [`restore-drill.md`](restore-drill.md). That page also records an Alembic upgrade → downgrade base → upgrade round-trip on an empty database (26 public tables → 1 `alembic_version` → 26 public tables at head `d9a1e6c4f2b7`).

Automated local drill (compressed dump → fresh scratch DB → restore → Alembic/table/count comparison → cleanup):

```bash
scripts/backup_restore_drill.sh
```

## Upgrades

1. Read `CHANGELOG.md` and new ADRs; review `alembic upgrade head --sql` output for destructive changes.
2. Back up PostgreSQL.
3. Stop `api`, `worker` and `scheduler`.
4. Pull/build new images, run `alembic upgrade head`.
5. Start `api`, then `worker` and `scheduler`; verify `/health/ready` and a smoke run.
6. Rollback: redeploy previous image tags and restore the pre-upgrade database dump (migrations are forward-only in production).

## Worker failure & stuck runs

- **Symptom**: runs stay `QUEUED` — check Celery worker logs and Valkey connectivity (`valkey-cli ping`), and check the outbox: unpublished events with growing `attempts`/`last_error` indicate a broker/publisher problem. Beat logs show `publish_outbox` every 2 s.
- **Symptom**: run stuck `RUNNING` — worker crashed or lost connectivity. `recover_stuck_runs` requeues runs whose `heartbeat_at` is older than `run_stuck_after_seconds` (default 300 s) and enqueues a new outbox event. Requeued runs increment `attempt_count`; after `max_attempts` the run becomes `TIMED_OUT` with `error_code=worker_lost`.
- **Cancellation**: cancelling a `QUEUED` run marks it `CANCELLED` immediately; cancelling a `RUNNING` run sets `cancel_requested=true` and the worker stops between checks (a long single query is bounded by its check timeout). Stuck cancelled runs are finalized as `CANCELLED`.
- **Transient source errors** requeue the same run with exponential backoff (5 s, 10 s, 20 s… capped at 60 s + jitter) via Celery retry; permanent errors fail immediately with a safe `error_code`/`error_message`.
- **Duplicate tasks** are safe: `execute_run` claims only `QUEUED` runs; a duplicate delivery for a `RUNNING` or terminal run returns without side effects. Notification tasks skip deliveries that are not `PENDING`.
- **Dead-letter events:** after `OUTBOX_MAX_ATTEMPTS` dispatch failures an outbox row gets `dead_lettered_at`, is skipped by publication and increments `datasentinel_outbox_dead_letters`. List/replay via `GET /api/v1/outbox/dead-letters` and `POST /api/v1/outbox/dead-letters/{event_id}/replay` (OWNER/ADMIN `audit:read`) or CLI `datasentinel operations dead-letters/replay-dead-letter`. Replay resets attempts/error and writes `outbox_event.replayed` audit.
- **Failed notifications:** `FAILED` deliveries can be requeued with `POST /api/v1/notification-deliveries/{delivery_id}/retry`, Settings → Notifications **Retry**, SDK `notifications.retry_delivery` or CLI `datasentinel notifications retry-delivery`; retrying a non-failed delivery returns `409`.
- **Transactional conflicts:** API/worker services retry whole DB operations up to 3 times with short backoff+jitter when PostgreSQL reports `40P01` (deadlock) or `40001` (serialization failure); each retry rolls back and re-reads fresh state before committing.
- **Trace correlation:** API inbound `traceparent` is stored on outbox rows, passed to Celery task kwargs and rebound as the worker task span parent; outbound webhook/Slack/Teams/PagerDuty requests receive `traceparent` and `X-DataSentinel-Delivery`, and logs include `request_id`/`run_id`, `trace_id` and `span_id`.

## Queue depth & metrics

A provisioned Grafana dashboard (**DataSentinel Overview**, uid `datasentinel-overview`) is included under `deployments/observability/grafana-provisioning/dashboards/` with panels for queue depth, active worker tasks, run outcomes/latency, API rate/latency, check outcomes/duration, connector errors and notification deliveries. The provisioning directory is mounted by the optional observability Compose stack; the Prometheus datasource is provisioned with uid `prometheus`:

```bash
docker compose -f docker-compose.yml -f docker-compose.observability.yml --profile observability up -d
# Grafana http://localhost:3001 (admin/admin by default — change for shared environments)
```

`/system/metrics` exposes:

- `datasentinel_api_requests_total{method,route,status}`, `datasentinel_api_request_duration_seconds{method,route}`
- `datasentinel_runs_total{status,trigger_type}`, `datasentinel_run_duration_seconds{kind,status}`
- `datasentinel_checks_total{rule_type,status,severity}`, `datasentinel_check_duration_seconds{rule_type}`
- `datasentinel_queue_depth` (unpublished outbox rows, updated every 2 s)
- `datasentinel_worker_tasks_active`
- `datasentinel_connector_errors_total{connector,error_category}`
- `datasentinel_notifications_total{channel,status}` (includes `circuit_open` fast-fail outcomes)
- `datasentinel_outbox_dead_letters` (dead-lettered events awaiting replay)
- `datasentinel_db_pool_connections{state="size|checked_out|checked_in|overflow"}` plus `datasentinel_process_*` CPU/memory/FD metrics

Labels are bounded (no asset ids, SQL, emails or request ids). Traces are exported via OTLP when `OTEL_EXPORTER_OTLP_ENDPOINT` is set (API FastAPI/SQLAlchemy-cursor spans + worker task/SQL spans; task traceparent propagated through outbox and outbound requests). Structured JSON logs carry request/run correlation ids plus `trace_id`/`span_id` when a span is active. Never include raw values in log fields; the logging pipeline redacts keys containing password/secret/token/authorization/credential/api_key.

SLO alert rules live in `deployments/observability/alert-rules.yml` (mounted into Prometheus by the optional observability Compose stack): 5xx ratio >0.1% over 5m, GET p95 >300ms over 10m, non-GET p95 >700ms over 10m, dead-letter count >0, outbox backlog >500 over 5m, and notification failure/circuit-open rate >0 over 5m. Route Prometheus/Alertmanager alerts to your paging receiver in production; rule evaluation/notification delivery to a live Alertmanager is environment verification outside this sandbox.

## Member invitations

Settings → Members → Pending invitations (or `/api/v1/invitations`, `members:write`) creates an email invitation with a role and 1–30 day expiry (default 7). The plaintext token is shown **once** to the creator; only its SHA-256 hash is stored. Share the `/accept-invite?token=…` link out-of-band or configure SMTP (`SMTP_HOST` etc.) for best-effort invitation emails (`email_sent` in the creation response). Recipients either join with their existing session (email must match; the session switches into the workspace) or create their own account with a chosen password. Tokens are single-use, revocable (`DELETE /api/v1/invitations/{id}`), and acceptance is audited (`invitation.created/accepted/revoked`) without the token. Direct member provisioning via `POST /api/v1/members` remains available for administrators.

## Workspaces

A user account can belong to multiple workspaces. Signed-in session users can create a workspace and switch between memberships without signing out (Settings → Workspace or the sidebar workspace dropdown); `POST /api/v1/auth/switch-organization` re-scopes the active server-side session after verifying membership and records an `auth.workspace_switched` audit event in the target workspace. API keys are permanently bound to one workspace and cannot switch. Session users with a single membership see a static workspace label.

## Retention & workspace export

Retention is configured **per workspace** by an OWNER in Settings → Workspace (`organization:write`) or `PATCH /api/v1/workspace/retention`. Each category is a number of days or empty/null (keep forever):

| Setting | Default (empty) | Notes |
| --- | --- | --- |
| `completed_runs_days` | keep forever | Terminal runs older than the cutoff are deleted with their check results. Queued/running runs are never deleted. |
| `published_outbox_days` | keep forever | Only published outbox rows are deleted; unpublished events are always kept. |
| `asset_profiles_days` | keep forever | Stored profile snapshots. |
| `metric_observations_days` | keep forever | Shorter windows narrow anomaly lookback history. |
| `resolved_incidents_days` | keep forever | Only resolved incidents; open/acknowledged incidents are never deleted. |
| `audit_events_days` | keep forever | Minimum 30 days when set, to protect the audit trail. |

Independently of the settings above, every purge also deletes sessions that expired or were revoked more than 30 days ago (`stale_sessions`) and invitations that expired, were accepted or were revoked more than 30 days ago (`stale_invitations`), as counted in the audit event. Pending unexpired invitations are never deleted.

The Celery beat task `purge_retention` runs hourly (60 s expiry, Valkey lock). Each purge is transactional per workspace, records `workspace.retention_purged` with deleted counts (never payloads), and never touches sources, assets, contracts, members or channels. To see effective values use `GET /api/v1/workspace` (any member) or Settings → Workspace.

Export: `GET /api/v1/workspace/export?limit=500` (requires `audit:read`, i.e. OWNER/ADMIN) downloads `datasentinel-workspace-export.json` with members, invitation metadata, sources, assets, contracts, runs, incidents, channels (config only) and audit events. **Secrets are never exported**: source/channel secret ciphertexts, signing secrets, PagerDuty routing keys, API key hashes, invitation/API-key token hashes and password hashes are stripped (sources/channels carry `has_secret` booleans instead). `truncated: true` means a collection hit the `limit` cap.

## Rate limiting

Auth, source-test, profile-start, webhook/channel-test, OpenLineage and dbt ingest endpoints use sliding-window limits (login/bootstrap 10/min per IP; password change 10/min per user; source tests 30/min per org; profile starts 30/min per org; channel/webhook tests 20/min per org; OpenLineage 600/min per org; dbt 60/min per org). With the default `RATE_LIMIT_BACKEND=memory` each API process keeps its own windows. Set `RATE_LIMIT_BACKEND=valkey` (and optionally `RATE_LIMIT_REDIS_URL`) for multi-replica deployments so all API replicas share state via an atomic sorted-set Lua script; the limiter fails over to a per-process window with a warning if Valkey is temporarily unreachable. Keys contain client IPs/org ids only in Valkey and are never logged.

## Scheduled contracts

Set `schedule.mode: datasentinel` with a 5-field `cron` and IANA `timezone` in the contract. The beat task evaluates active contracts every 20 s against the current minute; runs are created with idempotency key `schedule:<contract_id>:<UTC minute>` so duplicate beat ticks are harmless. Missed minutes while beat was down are **not backfilled** — trigger a manual run or wait for the next tick. Keep `mode: orchestrator` when Airflow/dbt/CI is the owner of timing.

## Workspace settings

- **Rename**: a workspace OWNER can rename the current workspace in Settings → Workspace or via `PATCH /api/v1/workspace` (`{"name": "..."}`; `organization:write`). Names are trimmed, limited to 1–120 characters, audited as `workspace.renamed` (`{from, to}`), and identical values are a no-op. The workspace slug is immutable so sessions, workspace selection and existing links remain stable; renaming preserves members, data and audit history.

## Account settings

- **Display name**: signed-in users update it in Settings → Workspace or `PATCH /api/v1/auth/me` with `{"display_name": "..."}`. Values are trimmed, 1–120 characters, immediately reflected in member lists and the navigation shell, audited as `auth.profile_updated`, and identical values are a no-op. Email addresses are immutable in this release and API keys cannot edit user profiles.
- **Password**: rotate in Settings → Workspace or `POST /api/v1/auth/change-password`; see Secret rotation below.

## Secret rotation

- **Account passwords**: signed-in users rotate their own password in Settings → Workspace (or `POST /api/v1/auth/change-password` with the CSRF header), entering the current password and a new one of at least 8 characters. Success hashes the new password with scrypt, revokes every other unexpired session for that user while keeping the current session, and records `auth.password_changed` with the revoked count (never password material). API keys cannot change passwords.
- **API keys**: create a new key, update consumers, revoke the old key in Settings → API keys (effective immediately).
- **Source passwords**: edit the source (optimistic `expected_version`), paste the new secret; the old ciphertext is replaced and status resets to `UNTESTED` — press Test.
- **Encryption key**: stop writers, decrypt with old key and re-encrypt `data_sources.secret_encrypted` and `notification_channels.secret_encrypted` (small script using `Fernet`), update the env key, restart API/worker, verify source tests.
- **Session secret**: sessions are opaque rows (not signed with the session secret); rotating `SESSION_SECRET` does not invalidate them. Revoke sessions by truncating `sessions` or letting them expire.

## Notification channels

Settings → Notifications (or `/api/v1/notification-channels`) supports five channel types. All use the same durable delivery outbox, per-`(incident, channel, event)` deduplication and retry policy (3 attempts, exponential backoff with jitter; 4xx except 408/429 are permanent, 408/429/5xx/network errors retryable). Every channel can be tested with `POST /api/v1/notification-channels/{channel_id}/test` which uses the stored configuration/secrets and returns a safe result. `PATCH /api/v1/notification-channels/{channel_id}` (or **Edit** in Settings) updates any subset of `name`, `enabled`, `config` and `secret`; include `expected_version` for optimistic concurrency (mismatched/concurrent updates return `409`), type is immutable, secrets are write-only (enter a replacement to rotate, send `null`/tick the clear box to remove optional signing secrets/action tokens), and `notification_channel.updated` audit metadata lists only changed fields/keys. Responses include `version` and `circuit_open_until`.
- **Circuit breaker:** consecutive retryable failures at `NOTIFICATION_CIRCUIT_BREAKER_THRESHOLD` (default 5) set `circuit_open_until` for `NOTIFICATION_CIRCUIT_BREAKER_COOLDOWN_SECONDS` (default 60). While open, new deliveries fail fast with status `FAILED` and safe error text without an outbound call; after cooldown the next attempt is a half-open probe, and success resets the counter/breaker. Failures are visible in `datasentinel_notifications_total{status=...}` and logs.
- **Outbound safety:** webhook/Slack/Teams/PagerDuty URLs are validated and DNS-resolved once, then HTTP connections are pinned to the validated IP via a custom httpcore backend while preserving the original URL host for Host/SNI/TLS certificate validation (closing the validation-to-request DNS-rebinding window). Outbound requests carry `X-DataSentinel-Delivery` and active `traceparent` headers; retryable failures are bounded by timeout/cooldown/bulkheads (worker prefetch=1/concurrency=2).
- **Replay:** failed deliveries can be retried from Settings → Notifications, API `POST /api/v1/notification-deliveries/{id}/retry`, SDK or CLI; this resets attempts/error and creates a new durable outbox task with audit.

| Type | Configuration | Secret storage | Behaviour |
| --- | --- | --- | --- |
| `WEBHOOK` | `{"url": "https://…"}` | optional `signing_secret` encrypted (Fernet) | Signed JSON payload (`X-DataSentinel-Signature: sha256=…`) |
| `EMAIL` | `{"recipients": ["a@example.com", …]}` (≤20) | none (SMTP env config) | Plain-text incident summary via SMTP |
| `SLACK` | `{"url": "https://hooks.slack.com/services/…"}` | optional `signing_secret` (Slack app signing secret) encrypted | Block Kit message with severity fields and Open button; with a signing secret it also carries Acknowledge/Resolve buttons (see below) |
| `TEAMS` | `{"url": "https://…webhook.office.com/…"}` | optional `action_token` encrypted | Adaptive Card 1.4 with FactSet/OpenUrl; with a token it also carries Acknowledge/Resolve submit buttons (see below) |
| `PAGERDUTY` | optional `{"events_url": "https://events.pagerduty.com/v2/enqueue"}` | required `routing_key` (Events API v2 integration key) encrypted; never returned by API/audit/deliveries | Events API v2 `trigger` with `dedup_key = incident id`, severity mapping (`INFO/WARNING/ERROR/CRITICAL` → `info/warning/error/critical`), links and aggregate custom details |

- Slack/Teams webhook URLs, generic webhook URLs and optional PagerDuty `events_url` overrides are validated with the same SSRF policy at channel creation and again at delivery time (metadata endpoints always blocked; private/loopback destinations require `DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS=true` in local/dev environments).
- Payloads never contain raw rows, sample values or secrets (PagerDuty's routing key is sent only in the JSON request body to the Events API endpoint). Delivery errors log only safe classification/status text.
- **Microsoft Teams interactive actions**: Teams card submits post to the Workflows webhook, so the supported path is Power Automate as a bridge: workflow trigger → HTTP action `POST https://<api-host>/api/v1/integrations/teams/actions` with `Authorization: Bearer <action_token>` and JSON `{incident_id, action, user_name}` (values from the card submit `data`). The endpoint verifies the token against enabled TEAMS channels and records ack/resolve with actor `teams:<user_name>`.
- **Slack interactive actions**: create a Slack app, enable Interactivity, set the Request URL to `https://<api-host>/api/v1/integrations/slack/interactions`, and store the app Signing Secret on the channel. Callbacks are verified with Slack's `v0` HMAC signature (±5 min) against enabled Slack channels; acknowledge/resolve then run as the Slack user (actor `slack:<user_id>`, notes recorded on the incident). Unsigned or wrongly signed callbacks receive `401`.
- PagerDuty duplicate events for the same DataSentinel incident reuse the same `dedup_key`; incident recurrence in DataSentinel remains local (notifications are only emitted for a newly opened incident unless a channel is added before the next opening, matching webhook semantics).

## Logs & troubleshooting quick table

| Symptom | Check |
| --- | --- |
| UI shows “The control plane hit a snag” | Is API reachable from web (`DATASENTINEL_API_INTERNAL_URL`)? Check `web.log` and `api.log`. |
| `401 unauthenticated` in browser | Cookie `ds_session` missing/expired; sign in again. |
| `403 csrf_failed` | Client did not send `X-CSRF-Token` matching `ds_csrf` cookie (e.g. custom script using cookie auth). Use API key or update the client. |
| `429 rate_limited` on login/source test | Wait for `Retry-After`; limiter is per API process. |
| Discovery run `FAILED path_not_allowed` | Path is outside `DATASENTINEL_ALLOWED_FILE_ROOTS`; update config and recreate the source. |
| Postgres source test `ok=false … blocked` | Host resolves to loopback/private and `DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS` is not `true`. |
| Notifications `FAILED`: `SMTP is not configured` | Configure SMTP env vars or disable the email channel. |
| Notifications `FAILED`: `Slack/… rejected the notification with HTTP 4xx` | Check the incoming webhook URL or PagerDuty routing key; 4xx responses are permanent and not retried. |
| Slack/Teams/PagerDuty channel rejected at creation (422) | Destinations must be http(s), metadata endpoints are blocked, and private/loopback hosts require `DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS=true`; PagerDuty requires `secret.routing_key` (not `config.routing_key`). |
| Webhook `FAILED` HTTP 4xx | Permanent rejection by receiver; check URL/signature; 5xx/408/429 retry up to 3 attempts. |
| Web build works locally but Docker web cannot reach API | Set `DATASENTINEL_API_INTERNAL_URL=http://api:8000` at **runtime** on the web container (the `/api/backend` proxy reads it per request). |

## Kubernetes deployment

Manifests and operating instructions live in [`deployments/kubernetes/README.md`](../../deployments/kubernetes/README.md). They include the application deployments, migration Job, ingress, probes, resource limits, non-root security contexts and single-node PostgreSQL/Valkey defaults (replace with managed services for HA). The manifests were validated with `kubeconform -strict` and `kustomize build`.

## Benchmarks & capacity notes

See [`docs/operations/benchmarks.md`](benchmarks.md) for profiler benchmarks and [`docs/operations/load-test.md`](load-test.md) for the multi-worker run throughput test. Profiles and checks execute at the source, so worker CPU/RAM stays low (Python process ~200–400 MB peak with DuckDB scanning 1M-row files); source databases bear the aggregation cost. PostgreSQL pushdown profiling 1M rows with 6 columns (including 5 quantiles + histogram + distinct count) took ~3.4 s on the benchmark sandbox. In the 120-run load test (12-check CSV contract, burst concurrency 20), one worker process (2 task slots) sustained 6.5 runs/s and two worker processes (4 slots) sustained 9.8 runs/s; API submit p95 stayed ~160–170 ms. Increase worker replicas/concurrency for parallel sources; each worker process has its own DuckDB/Polars memory footprint.

## Security & release operations

See [`docs/operations/security.md`](security.md) for dependency audits (`pip-audit`, `pnpm audit`), secret scanning, license audit, CycloneDX SBOM generation and Trivy image scans, and [`docs/operations/release.md`](release.md) for versioning, tag/release workflow, post-release verification and rollback. CI runs all checks on every change; tag releases run version/tag validation, build/scan/push versioned images to GHCR and attach a fresh SBOM to the GitHub Release.
