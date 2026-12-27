# API reference

Base URL: `http://localhost:8000` (dev). Versioned REST API under `/api/v1`; interactive OpenAPI docs at `/api/docs` and schema at `/api/openapi.json` (both disabled when `APP_ENV=production`). The canonical schema snapshot lives at [`apps/web/lib/api/openapi.json`](../../apps/web/lib/api/openapi.json) and the generated TypeScript types at [`apps/web/lib/api/schema.d.ts`](../../apps/web/lib/api/schema.d.ts).

## Conventions

- **Content type**: `application/json` (metrics endpoint returns Prometheus text).
- **Caching**: API and metrics responses carry `Cache-Control: no-store`, `Vary` (CORS) and `X-Request-ID`; no API response is shared-cacheable. Static dashboard assets are content-hashed and served with long-lived immutable caching by Next.js; dashboard HTML is `private, no-store`.
- **IDs**: UUID strings (`run_id`, `asset_id`, …). Contract check keys (`check_key`) are lowercase slugs unique within a contract version.
- **Timestamps**: ISO-8601 UTC (`2026-12-20T18:33:00Z`).
- **Pagination**: list endpoints accept `limit` (1–200, default 50) and opaque `cursor`; responses return `{ "items": [...], "next_cursor": "…" | null }`. Pagination is keyset-based on the endpoint’s sort key.
- **Request IDs & tracing**: every response carries `X-Request-ID`; include your own `X-Request-ID` (8–64 chars `[A-Za-z0-9_-]`) and W3C `traceparent` to correlate logs, errors and OpenTelemetry spans. API/worker logs include `request_id`/`run_id` and `trace_id`/`span_id` when tracing is configured; outbox events carry trace context into Celery tasks and outbound notification requests.
- **Idempotency**: `POST /contracts/{id}/runs` accepts an `Idempotency-Key` header (1–100 chars). A replay returns the original run with `idempotent_replay: true` and header `Idempotent-Replayed: true`.
- **Async work**: run-creating endpoints return `202 Accepted` with `{run_id, status, status_url, idempotent_replay}`. Poll `GET /api/v1/runs/{run_id}` (or stream via UI) until `SUCCEEDED | FAILED | CANCELLED | TIMED_OUT`.

## Authentication

| Method | How |
| --- | --- |
| Browser session | `POST /api/v1/auth/login` (or `/auth/bootstrap`) sets `ds_session` (HttpOnly, SameSite=Lax) and `ds_csrf` cookies. Mutating requests authenticated by cookie **must** send `X-CSRF-Token: <value of ds_csrf>` or receive `403 csrf_failed`. |
| API key | `Authorization: Bearer ds_…`. Keys carry a role (≤ creator role) and scopes (`*` or permission strings); no CSRF header needed. |
| Public endpoints | `/health/live`, `/health/ready`, `/api/v1/auth/bootstrap-status`, `/api/v1/auth/bootstrap`, `/api/v1/auth/login` (rate-limited), `/system/metrics` (token/internal). |

Rate limits (sliding window per client IP or organization; in-memory by default or shared Valkey backend with `RATE_LIMIT_BACKEND=valkey`): login/bootstrap 10/min per IP; password change 10/min per user; source connection tests 30/min per org; profile starts 30/min per org; webhook/channel test 20/min per org; OpenLineage ingest 600/min per org; dbt ingest 60/min per org. Exceeding returns `429` with `Retry-After`.

## Error envelope

```json
{
  "error": {
    "code": "invalid_contract",
    "message": "Contract validation failed",
    "field_errors": [
      { "path": "checks[0].severity", "message": "Input should be 'INFO', 'WARNING', 'ERROR' or 'CRITICAL'", "line": 7, "column": 5 }
    ],
    "request_id": "a1b2c3d4…"
  }
}
```

| HTTP | Code(s) | Meaning |
| --- | --- | --- |
| 401 | `unauthenticated`, `invalid_credentials`, `invalid_api_key` | Missing/invalid credentials |
| 403 | `csrf_failed`, `permission_denied` | CSRF header missing/mismatch or role/scope lacks permission |
| 404 | `not_found` | Resource missing or not visible in the caller’s workspace |
| 409 | `conflict`, `invalid_state_transition` | Duplicate name, optimistic concurrency mismatch, illegal run/incident transition |
| 422 | `validation_error`, `request_validation_failed`, `invalid_contract` | Invalid input or contract (field/line errors included) |
| 429 | `rate_limited` | Rate limit exceeded (`Retry-After` header) |
| 502 | `connector_error` | Unexpected connector failure during a synchronous call |
| 500 | `internal_error` | Unhandled error (details only in server logs with request id) |

## Endpoints

### System

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/health/live` | Process liveness |
| GET | `/health/ready` | Checks database (`200` ready / `503` not ready) |
| GET | `/system/metrics` | Prometheus metrics; requires `X-Metrics-Token` if configured; hidden without token in production |

### Auth, organizations, members, API keys, audit

| Method | Path | Permission / notes |
| --- | --- | --- |
| GET | `/api/v1/auth/bootstrap-status` | Public: `{bootstrapped, version}` |
| POST | `/api/v1/auth/bootstrap` | Public (only while no users exist): creates org + OWNER, sets cookies |
| POST | `/api/v1/auth/login` | Public: `{email, password, organization_slug?}`, sets cookies |
| POST | `/api/v1/auth/logout` | Revokes session, clears cookies |
| POST | `/api/v1/auth/change-password` | Session-only (`204`): `{current_password, new_password}`; verifies current password, rejects unchanged/short new passwords, revokes other active sessions for the user while keeping the current one; audit `auth.password_changed` (no password material); API keys receive `403 permission_denied` |
| PATCH | `/api/v1/auth/me` | Session-only: `{display_name}` (trimmed, 1–120 chars); returns updated `MeResponse`; identical value is a no-op; audit `auth.profile_updated`; API keys receive `403 permission_denied` |
| POST | `/api/v1/auth/switch-organization` | Switch the active session's workspace (`{organization_slug}`); session/CSRF cookies and membership are required, API keys rejected |
| GET | `/api/v1/auth/me` | Principal, role, granted permissions, workspaces |
| GET | `/api/v1/workspace` | Current workspace + effective retention (`organization:read`) |
| PATCH | `/api/v1/workspace` | Rename the current workspace (`organization:write`; OWNER only; `{name}` trimmed 1–120 chars; slug immutable; audit `workspace.renamed`; identical name is a no-op) |
| PATCH | `/api/v1/workspace/retention` | Update retention windows in days (`organization:write`; OWNER only; empty/null = keep forever; audit minimum 30 days) |
| GET | `/api/v1/workspace/export?limit=500` | Secret-free JSON export download (`audit:read`); strips secret ciphertexts/hashes/routing keys |
| GET / POST | `/api/v1/organizations` | List memberships / create workspace (session auth only) |
| GET / POST | `/api/v1/members` | `members:read` / `members:write` |
| PATCH | `/api/v1/members/{user_id}` | Change role (`members:write`; role ≤ own; last OWNER protected) |
| POST | `/api/v1/invitations` | Create email invitation (`members:write`); returns one-time `token` + `email_sent` |
| GET | `/api/v1/invitations` | List invitation metadata (`members:read`); tokens never returned |
| DELETE | `/api/v1/invitations/{invitation_id}` | Revoke a pending invitation (`members:write`) |
| POST | `/api/v1/invitations/accept` | Accept by token: joins the signed-in session or creates a new account; returns `AuthResponse` |
| GET / POST | `/api/v1/api-keys` | `apikeys:read` / `apikeys:write`; creation returns `secret` once |
| DELETE | `/api/v1/api-keys/{key_id}` | Revoke (`apikeys:write`) |
| GET | `/api/v1/audit-events` | `audit:read`; paginated |

### Data sources

| Method | Path | Notes |
| --- | --- | --- |
| GET / POST | `/api/v1/data-sources` | `sources:read` / `sources:write`. Body: `{name, type: postgres|mysql|s3|sqlite|csv|parquet|jsonl|duckdb, config_safe, secret?}`. Secret-looking keys in `config_safe` are rejected; secrets are encrypted at rest and omitted from responses. MySQL config: `host`, `port`, `database`, `user`, `sslmode`, optional `ssl_ca`, secret `{password}`. |
| GET / PATCH | `/api/v1/data-sources/{source_id}` | PATCH requires `expected_version` (optimistic concurrency); config change resets status to `UNTESTED` |
| POST | `/api/v1/data-sources/{source_id}/test` | Opens connector, returns `{ok, message, latency_ms, server_version?, capabilities?}` and records status |
| POST | `/api/v1/data-sources/{source_id}/discover` | `202` + run id; worker discovers assets |

### Assets & profiles

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/api/v1/assets` | Filters: `q`, `health`, `source_id`, `asset_type`, `sort=name|health|last_discovered|last_checked`, `limit`, `cursor` |
| GET | `/api/v1/assets/{asset_id}` | Asset detail & health |
| PATCH | `/api/v1/assets/{asset_id}` | Curate `{owner?, tags?, description?}` (`assets:write`; trimmed, `null`/blank clears, tags deduped ≤32 × 1–64 chars, description ≤2000, owner ≤128; audit `asset.metadata_updated`; identical values no-op) |
| GET | `/api/v1/assets/{asset_id}/profile` | `{latest: AssetProfileOut | null}` |
| GET | `/api/v1/assets/{asset_id}/profiles` | Profile history (newest first) |
| GET | `/api/v1/assets/{asset_id}/schema-history` | Schema snapshots (newest first) |
| GET | `/api/v1/assets/{asset_id}/baselines` | Baseline models per metric |
| POST | `/api/v1/assets/{asset_id}/profile-runs` | Body `ProfileRunCreate`: `strategy` (`FULL`/`SAMPLE`), `sample_percent` (0–100, default 10), `timeout_seconds`, `include_top_values` (default false), `top_values_limit` (1–20, default 5), `excluded_columns[]`; `202` |

### Contracts

| Method | Path | Notes |
| --- | --- | --- |
| POST | `/api/v1/contracts/validate` | `contracts:read`. Body `{yaml}` or `{spec}` (exactly one). Returns `{valid, errors[], spec?}`; never persists |
| GET / POST | `/api/v1/contracts` | List (`asset_id`, `status`, pagination) / create (`asset_id`, `name`, `yaml|spec`). Validates asset.source + asset.name against the selected asset; duplicate name → 409 |
| GET / PUT | `/api/v1/contracts/{contract_id}` | Read with current version + checks / publish new immutable version (`yaml|spec`, optional `name`) |
| GET | `/api/v1/contracts/{contract_id}/versions` | Version history (specs included, no checks arrays) |
| POST | `/api/v1/contracts/{contract_id}/validate` | Validate draft against the contract’s asset |
| POST | `/api/v1/contracts/{contract_id}/status` | `{status: ACTIVE|DISABLED}` |
| POST | `/api/v1/contracts/{contract_id}/runs` | `202` (supports `Idempotency-Key`); disabled contracts → 409 |

### Runs

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/api/v1/runs` | Filters: `kind`, `status`, `asset_id`, `contract_version_id`, pagination |
| GET | `/api/v1/runs/{run_id}` | Durable state, attempts, timings, summary, safe error fields |
| GET | `/api/v1/runs/{run_id}/results` | `{items: CheckResultOut[]}` — observed aggregates, expected, message, duration, error code |
| POST | `/api/v1/runs/{run_id}/cancel` | Queued → `CANCELLED`; running → `cancel_requested=true`; terminal → 409 |

Run states: `QUEUED → RUNNING → SUCCEEDED | FAILED | CANCELLED | TIMED_OUT`; transient failures return `RUNNING → QUEUED` (attempt_count++).

### Incidents

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/api/v1/incidents` | Filters: `state`, `severity`, `asset_id`, `q`, pagination; sorted by `last_seen_at` desc |
| GET | `/api/v1/incidents/{incident_id}` | `{incident, events[], asset, current_run}` |
| POST | `/api/v1/incidents/{incident_id}/acknowledge` | Body `{note?}`; OPEN → ACKNOWLEDGED; otherwise 409 |
| POST | `/api/v1/incidents/{incident_id}/resolve` | Body `{note}` (required, 1–1000 chars); RESOLVED → 409; recomputes asset health |

Incident states: `OPEN → ACKNOWLEDGED → RESOLVED`; a passing run of the same check auto-resolves an unresolved incident. Unresolved incidents are unique per `(asset_id, check_key)` via fingerprint.

### Lineage & integrations

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/api/v1/lineage` | Full org graph `{nodes[], edges[]}` |
| GET | `/api/v1/lineage/{asset_id}` | Focus graph `{target_node_id, nodes[], edges[], table[]}` (nodes carry `direction`: target/upstream/downstream/both and `depth`) |
| POST | `/api/v1/integrations/openlineage/events` | Body: OpenLineage-shaped RunEvent (`eventType`, timezone-aware `eventTime`, `run.runId`, `job{namespace,name}`, `inputs[]`, `outputs[]`). Validated strictly; idempotent upserts |
| POST | `/api/v1/integrations/dbt/artifacts` | Body `{manifest, run_results?}`; lineage from models/seeds/snapshots/sources; dbt test results become a completed validation run (`run_id`, `test_results`) with check results and incident open/recurrence/auto-resolve |

### Notifications

| Method | Path | Notes |
| --- | --- | --- |
| GET / POST | `/api/v1/notification-channels` | List channels (`notifications:read`, cursor-paginated) / create (`notifications:write`). `WEBHOOK` `{config:{url}, secret?:{signing_secret}}`, `EMAIL` `{config:{recipients:[…]}}`, `SLACK` `{config:{url}, secret?:{signing_secret}}` (enables Ack/Resolve buttons), `TEAMS` `{config:{url}, secret?:{action_token}}` (enables Send-button Ack/Resolve via Power Automate bridge), or `PAGERDUTY` `{config:{events_url?}, secret:{routing_key}}` |
| GET / PATCH / DELETE | `/api/v1/notification-channels/{channel_id}` | Read one / partial update / delete (`notifications:read` / `notifications:write`). Responses include `version` and `circuit_open_until`. `PATCH` accepts any subset of `expected_version`, `name`, `enabled`, `config` (validated + SSRF-checked replacement) and `secret` (rotate, or `null` to clear an optional WEBHOOK/SLACK signing secret or TEAMS action token; PAGERDUTY requires a routing key). Stale `expected_version`/concurrent changes return `409 conflict`; channel `type` is immutable, unknown fields are rejected (`extra=forbid`), and no-op updates emit no audit event. `notification_channel.updated` audit records only changed field names/safe keys, never URLs or secret values |
| POST | `/api/v1/integrations/teams/actions` | Teams card action bridged by Power Automate; `Authorization: Bearer <action_token>` JSON `{incident_id, action, user_name}` |
| POST | `/api/v1/integrations/slack/interactions` | Slack Block Kit callback; verified by Slack request signature against the channel signing secret (no session auth) |
| POST | `/api/v1/notification-channels/{channel_id}/test` | Send a sample notification using the stored channel config/secrets (`notifications:write`, 20/min per org) |
| POST | `/api/v1/webhooks/test` | `{url, signing_secret?}` → `{ok, status_code, message}` |
| GET | `/api/v1/notification-deliveries` | Recent delivery attempts for the workspace |
| POST | `/api/v1/notification-deliveries/{delivery_id}/retry` | Requeue a `FAILED` delivery (`notifications:write`); resets attempts/error, adds a durable outbox event and audit `notification_delivery.retried`; non-failed returns `409` |

### Outbox operations

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/api/v1/outbox/dead-letters` | List dead-lettered outbox events for the workspace (`audit:read`, cursor-paginated); returns safe metadata only |
| POST | `/api/v1/outbox/dead-letters/{event_id}/replay` | Clear dead-letter state, reset attempts/error and requeue for publication (`audit:read`); audit `outbox_event.replayed` |

Outbox events are dead-lettered after `OUTBOX_MAX_ATTEMPTS` (default 10) dispatch failures. Dead letters are skipped by normal publication (no head-of-line poisoning) and are included in Prometheus metric `datasentinel_outbox_dead_letters`.

### Notifications retry and circuit breaker

Delivery attempts use exponential backoff with jitter (3 attempts) and fail fast while a channel's breaker is open. Per-channel state is closed/open/half-open based on `consecutive_failures` and `circuit_open_until` (threshold `NOTIFICATION_CIRCUIT_BREAKER_THRESHOLD`, default 5; cooldown `NOTIFICATION_CIRCUIT_BREAKER_COOLDOWN_SECONDS`, default 60s). Successful delivery closes the breaker; after cooldown the next delivery is the half-open probe. Webhook requests carry `X-DataSentinel-Delivery: <delivery_id>` and W3C `traceparent` when tracing is active for receiver dedupe/correlation. Outbound destinations are validated/resolved once and connected via the pinned IP while preserving the original Host/SNI.

### Overview

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/api/v1/overview` | Asset health counts, active incidents by severity/state, 14-day check outcomes timeline, stale assets, recent runs, source/contract counts — all computed from persisted data |

## SDK & CLI

The generated TypeScript client covers all endpoints (`openapi-fetch`). The Python SDK (`from datasentinel import DataSentinelClient`) wraps the main resources with typed Pydantic models, timeouts and safe-request retries; it includes `auth.update_profile`, `auth.change_password`, `assets.update_metadata` (omitted fields unchanged, `None`/`[]` clears), `notifications` (`list`, `get`, `create`, `update` with `expected_version`/partial fields and `secret=None` clearing optional secrets, `test`, `delete`, `deliveries`, `retry_delivery`) and `operations` (`dead_letters`, `replay_dead_letter`). CLI: `datasentinel assets update` (`--owner/--clear-owner`, `--tags/--clear-tags`, `--description/--clear-description`), `datasentinel notifications list/show/add/update/test/delete/deliveries/retry-delivery` (secrets only via `--secret-env`, optimistic version sent automatically, `--enable/--disable`, `--url/--recipients/--events-url/--clear-events-url`, `--secret-env/--clear-secret`), and `datasentinel operations dead-letters/replay-dead-letter`. See the SDK docstrings in `packages/sdk/datasentinel/client.py` and the CLI commands in `packages/sdk/datasentinel/cli.py`.
