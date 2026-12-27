<div align="center">
  <img src="docs/assets/logo.svg" alt="DataSentinel Logo" width="500"/>
  
  <h3>Open Data Quality & Observability Platform</h3>
  <p><em>Detect data problems before they become business problems.</em></p>
  
  [![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
  [![Python](https://img.shields.io/badge/python-3.13-blue.svg)](https://www.python.org/)
  [![Node](https://img.shields.io/badge/node-22.x-green.svg)](https://nodejs.org/)
  [![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTING.md)
  
</div>

---

DataSentinel is a local-first, open-source control plane for **data profiling, data quality validation, data observability, anomaly detection and incident diagnosis**. It connects to databases and local files, catalogues assets, runs deterministic checks and statistical baselines, keeps a durable history of evidence, and explains every failure.

- **Local-first & source-conscious** — profiles and checks run at the source (SQL pushdown / DuckDB lazy scans). Only aggregate metrics and metadata are stored; raw rows and values never leave your systems.
- **Deterministic by default** — contracts, checks and incidents work with **no LLM credentials and no network access**. AI is not required for any core feature.
- **Explainable** — every incident shows the rule, observed aggregate, expected threshold, baseline window, affected column and related run.
- **Developer-first** — strict YAML contracts, Python SDK, CLI, REST API, OpenAPI-generated TypeScript client and CI integration.
- **Production-shaped** — PostgreSQL metadata store, transactional outbox, Celery + Valkey workers, idempotent runs, retries, stuck-run recovery, RBAC, audit trail, encrypted secrets and webhook delivery.

---

## Screenshots

| Overview | Asset profile |
| --- | --- |
| ![Overview](docs/assets/screenshots/02-overview.png) | ![Asset profile](docs/assets/screenshots/05-asset-profile.png) |

| Contract detail | Run evidence |
| --- | --- |
| ![Contract detail](docs/assets/screenshots/08-contract-detail.png) | ![Run detail](docs/assets/screenshots/11-run-detail.png) |

| Incident | Lineage |
| --- | --- |
| ![Incident detail](docs/assets/screenshots/13-incident-detail.png) | ![Lineage](docs/assets/screenshots/15-lineage-focus.png) |

More screenshots (assets, sources, contracts, runs, integrations, settings, login) live in [`docs/assets/screenshots`](docs/assets/screenshots). All screenshots are of the running product backed by persisted demo data.

---

## What is implemented

| Area | Status | Highlights |
| --- | --- | --- |
| Workspace, auth & RBAC | ✅ | Local-first bootstrap, scrypt password hashes, opaque HttpOnly sessions + double-submit CSRF, scoped & revocable SHA-256 API keys, self-service password change with sibling-session revocation, display-name updates, OWNER workspace rename with immutable slug, 5 roles enforced server-side, audit events |
| Data sources | ✅ | PostgreSQL (read-only session, statement timeout, SSRF protection), local CSV, Parquet, JSON Lines (DuckDB lazy scans, optional Polars profiling), DuckDB database files, read-only SQLite files (stdlib connector), S3-compatible buckets (presigned-URL DuckDB scans, bucket/prefix confinement); connection tests, optimistic concurrency, encrypted secrets |
| Asset catalogue | ✅ | Idempotent discovery, schema snapshots & fingerprints, ownership/tags, direct metadata curation (`PATCH /api/v1/assets/{id}` + asset overview dialog, `assets:write`, audit), health status, search/filter/sort with cursor pagination, lineage nodes per asset |
| Profiler | ✅ | Table & column metrics via SQL pushdown: row/column counts, size, nulls, distinct counts, min/max, mean/stddev, quantiles, string lengths, numeric histograms, opt-in top values; `FULL` and `SAMPLE` (clearly labelled exact vs approximate) |
| Contracts & checks | ✅ | Strict versioned YAML/JSON contracts with line/field-level errors; 22 rule types across schema, completeness, uniqueness, validity (including date parseability), referential integrity, volume, freshness, distribution drift, anomaly and restricted SQL predicate checks; immutable versions |
| Execution engine | ✅ | Async runs (discovery, profile, validation) via transactional outbox → Celery worker; per-check timeouts, idempotent claim, retries with backoff+jitter, cancellation, heartbeat, stuck-run recovery, bounded deadlock/serialization transaction retries, outbox dead-letter/replay, PostgreSQL advisory scheduler locks, atomic result persistence |
| Anomaly detection | ✅ | Rolling median + MAD with IQR fallback, constant-baseline handling, warm-up, seasonality buckets, explicit boundaries; `distribution_drift` contract rule using PSI or Jensen–Shannon against persisted histograms; baselines persisted per asset/metric |
| Incidents & notifications | ✅ | Deduplicated incidents per asset+check, recurrence tracking, auto-resolve on passing runs, acknowledge/resolve with notes and audit, webhook notifications (HMAC-SHA256 signing, SSRF validation, DNS-pinned outbound connections, retries, dedupe, delivery-id/trace headers), SMTP email, Slack incoming webhooks with interactive Acknowledge/Resolve buttons (Slack signature-verified callbacks), Microsoft Teams incoming webhooks with Power Automate-bridged Ack/Resolve actions, PagerDuty Events API v2 (encrypted routing key, incident dedup_key), per-channel test dispatch, persisted per-channel circuit breaker (closed/open/half-open), partial channel editing with optimistic `version`/`expected_version` (409 on stale updates), failed-delivery retry, rename/destination/recipients/enable/secret rotation/clearing via Settings dialog with safe audit diffs, and outbox dead-letter list/replay + metrics |
| Lineage & integrations | ✅ | OpenLineage-shaped RunEvent ingestion (validated, idempotent), dbt `manifest.json` + `run_results.json` ingestion with test results as validation runs/incidents, Airflow/Dagster/Prefect helpers, interactive SVG graph with pan/zoom, table fallback, per-asset lineage context |
| Scheduling | ✅ | Optional in-process cron scheduling (`schedule.mode: datasentinel`, timezone aware) driven by Celery Beat with minute-level idempotency; orchestrator mode for external triggers |
| Dashboard | ✅ | Next.js 16 App Router, React 19, strict TypeScript, Tailwind v4, shadcn-style Radix components, TanStack Table & Query, Recharts, lazy CodeMirror YAML editor, generated OpenAPI client, in-session workspace switcher |
| CLI & Python SDK | ✅ | `datasentinel` CLI (`init`, `login`, `doctor`, `source add/test` for PostgreSQL, S3, SQLite, files and DuckDB, `discover`, `assets list/update`, `notifications list/show/add/update/test/delete/deliveries/retry-delivery`, `operations dead-letters/replay-dead-letter`, `profile` with FULL/SAMPLE/INCREMENTAL and column options, `contract validate`, `check`, `run show`, `incidents list/ack/resolve`), JSON output, documented exit codes, env-only secrets, offline checks for CSV/Parquet/JSONL/DuckDB/SQLite, typed SDK (auth, sources, assets, contracts, runs, incidents, notifications, operations, lineage) with retries and PEP 561 markers on every package |
| Observability | ✅ | Structured JSON logs with secret redaction, request/run/trace/span IDs and request-completion logs, Prometheus metrics at `/system/metrics` (including outbox dead letters, DB-pool/process saturation), OpenTelemetry tracing (OTLP) with API/worker/SQL spans and outbox/outbound traceparent propagation, SLO alert rules, optional Compose telemetry stack with a provisioned Grafana dashboard |
| Quality gates | ✅ | Ruff, Pyright, Pytest (unit/contract/integration/security/e2e), ESLint, Prettier, TypeScript, Vitest, Playwright, production builds, CI workflows, deterministic OpenAPI/TS drift checks, Docker build + Trivy scans, dependency/license/secret scans, SBOM generation |

### Documented scope boundaries (v1)

- **Connectors**: PostgreSQL, local CSV/Parquet/JSON Lines, DuckDB files, SQLite files and S3-compatible object storage are first-class. MySQL, BigQuery, Snowflake and SQLAlchemy-generic connectors are future waves; the connector protocol is documented and conformance-tested.
- **Contract rules**: all 22 rules are wired. `distribution_drift` evaluates against server-persisted histograms (warm-up on first run; drift observations do not become new baselines until data recovers); `referential_integrity` requires the referenced asset in the same data source. `INCREMENTAL` profiling covers only rows newer than the previous watermark on a monotonic numeric/date/timestamp column (window-scoped counts; late-arriving older rows are excluded by design).
- **dbt ingestion** maps lineage and ingests each dbt test result as a check on a completed validation run; incidents only open for tests whose attached model matches a catalogued asset (`<schema>.<alias|name>`).
- **Framework integrations** (Airflow/Dagster/Prefect) ship as workspace packages with lazy framework imports and optional extras; framework-specific runtime dependencies are not installed in the default environment.
- **Notifications**: webhook, SMTP email, Slack incoming webhooks (signature-verified interactive Acknowledge/Resolve), Microsoft Teams incoming webhooks (Power Automate-bridged interactive actions) and PagerDuty Events API v2 are supported.
- **Rate limiting** defaults to an in-process sliding window for single-process deployments; set `RATE_LIMIT_BACKEND=valkey` to share sliding-window state across multiple API replicas via Valkey/Redis (falls back to a local window with a warning if the backend is unreachable).
- **Retention & export**: per-workspace retention windows (OWNER-configured, hourly worker purge of terminal runs/profiles/observations/resolved incidents/audit/outbox plus stale sessions and terminal invitations >30 days) and secret-free JSON workspace export (`GET /api/v1/workspace/export`, audit:read; includes invitation metadata and strips secret hashes/ciphertexts).
- **Delivery semantics** are at-least-once; deliveries are deduplicated by `(incident, channel, event)` and delivery tasks skip already-sent rows. A crash between the remote 2xx and the database commit can re-deliver once.
- **Kubernetes** manifests + Kustomize are provided under `deployments/kubernetes/` (raw manifests, non-root security contexts, probes, resources, migration Job, ingress; PostgreSQL/Valkey single-node defaults with managed-service guidance). Docker Compose remains the supported local/demo deployment.

---

## Architecture at a glance

```
 Next.js dashboard ──► FastAPI control plane ──► PostgreSQL 18 (metadata)
 CLI / SDK / CI   ──►   │  auth, RBAC, API      ▲
 OpenLineage / dbt ──►   │  use cases & ports    │
                         ▼                       │
                   Transactional outbox ──► Valkey 9 ──► Celery worker / beat
                                                          │
                                                          ├─► Quality execution engine
                                                          ├─► Connector adapters ──► sources
                                                          ├─► Profiler / rule SQL
                                                          ├─► Baseline & anomaly engine
                                                          └─► Incidents & notification outbox
```

- **Modular monolith + isolated worker processes** with DDD / hexagonal boundaries: `domain` and `anomaly` are pure Python; `contracts`, `engine`, `profiler`, `connectors-base` are framework-free; `application` owns use cases and ports; `persistence`, `connectors-*`, `api` and `worker` are adapters.
- See [`docs/architecture/overview.md`](docs/architecture/overview.md) and the ADRs in [`docs/adr/`](docs/adr/).

### Repository layout

```
apps/api/                 FastAPI control plane (routes, middleware, rate limit)
apps/worker/              Celery app, tasks, beat schedule, outbox dispatcher
apps/web/                 Next.js 16 dashboard, generated API client, unit & Playwright tests
packages/domain/          Pure enums, RBAC, state machines, incident fingerprints, credentials
packages/anomaly/         Rolling median/MAD, IQR fallback, seasonality, PSI, JS divergence
packages/contracts/       Strict YAML/JSON contract models, parser with line errors, SQL predicate validator
packages/connectors/      base (protocol, SQL dialects, rule compiler), postgres, mysql, duckdb, sqlite, s3, files, factory
packages/profiler/        Profile metric SQL builders & assembly
packages/engine/          Contract execution plans, anomaly-aware evaluation, summaries
packages/application/     Use cases, DTOs, repository/connector/queue ports, settings, security helpers
packages/persistence/     SQLAlchemy 2.1 models & repository adapter
packages/observability/   structlog config, Prometheus metrics, OpenTelemetry setup
packages/integrations/    openlineage (validation), dbt (artifact + test-result parser), airflow, dagster, prefect
packages/sdk/             Public Python SDK (`datasentinel`) and CLI
migrations/               Alembic migrations
examples/                 Synthetic sample data, contracts, OpenLineage & dbt artifacts
scripts/                  Seed demo, load demo Postgres, benchmarks, OpenAPI export, dev helpers
tests/                    unit, contract, integration, security, e2e, performance
docs/                     Architecture, ADRs, rule catalog, connector guide, API, security, operations
deployments/              Dockerfiles & optional observability configs
```

---

## Quick start (local development)

### Prerequisites

- Python **3.13.x** + [`uv`](https://docs.astral.sh/uv/)
- Node.js **22 LTS** + `pnpm` **12.15** (pinned in `package.json`)
- Docker + Docker Compose (for PostgreSQL 18 and Valkey 9)

### 1. Install & configure

```bash
git clone <repo-url> data-sentinel && cd data-sentinel
uv sync --all-packages          # installs the Python workspace into .venv and writes uv.lock
pnpm install --frozen-lockfile   # dashboard dependencies
cp .env.example .env
# Generate real secrets for anything beyond local demo use:
#   SESSION_SECRET:              python -c "import secrets; print(secrets.token_urlsafe(48))"
#   DATASENTINEL_ENCRYPTION_KEY: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### 2. Start infrastructure & migrate

```bash
docker compose up -d postgres valkey
uv run alembic upgrade head
```

### 3. Run the services

In separate terminals (or `make api`, `make worker`, `make beat`, `make web`):

```bash
uv run uvicorn datasentinel_api.main:create_app --factory --reload --host 127.0.0.1 --port 8000
uv run celery -A datasentinel_worker.celery_app:celery_app worker -Q datasentinel --loglevel=INFO --concurrency=2
uv run celery -A datasentinel_worker.celery_app:celery_app beat --loglevel=INFO --schedule=/tmp/datasentinel-celerybeat-schedule
pnpm --filter web dev
```

> Run **exactly one** Celery Beat process (or `celery beat` with a single replica). Scheduler, outbox and recovery tasks additionally take short Valkey locks and are idempotent.

Convenience scripts used during development:

```bash
scripts/dev-services.sh start all     # API + worker + beat (logs & PIDs in /data/tmp/opencode by default)
scripts/web-services.sh restart --build
```

### 4. Seed the demo workspace

```bash
uv run python examples/generate_sample_data.py     # synthetic CSV / Parquet / JSONL / DuckDB / SQLite data
uv run python scripts/load_demo_postgres.py        # separate `demo_source` database (never the metadata DB)
uv run python scripts/seed_demo.py --with-postgres
```

Open <http://localhost:3000> and sign in with the demo owner created by the seed script:

- **Email:** `demo@datasentinel.local`
- **Password:** `datasentinel-demo`

The demo workspace contains six sources (`files`, `parquet_files`, `clickstream`, `analytics`, `support`, `warehouse`), seven contracts (orders, customers, events, clicks, daily revenue, support tickets, warehouse orders), a handful of intentional defects in `orders.csv` / `analytics.orders` producing real failing checks and incidents, exact and sampled profiles, sample OpenLineage lineage and dbt artifacts (including ingested dbt test results).

### Full stack with Docker Compose

```bash
cp .env.example .env    # set SESSION_SECRET / DATASENTINEL_ENCRYPTION_KEY
docker compose --profile full up -d --build
# web http://localhost:3000 · api http://localhost:8000/api/docs
```

### Kubernetes

Production-shaped manifests + Kustomize are in [`deployments/kubernetes/`](deployments/kubernetes/README.md): API/worker/scheduler/web deployments, migration Job, Postgres/Valkey defaults, ingress, probes, resource limits and non-root security contexts. Use managed PostgreSQL/Valkey for HA production, create `datasentinel-secrets`, update hosts/images, then `kubectl apply -f <(kustomize build deployments/kubernetes)`.

Then run the seed script inside the API container (or against `http://localhost:8000` from your host):

```bash
uv run python scripts/load_demo_postgres.py   # uses host localhost:5432 from the compose Postgres
uv run python scripts/seed_demo.py --with-postgres
```

Optional telemetry stack (OpenTelemetry collector, Prometheus, Grafana):

```bash
docker compose -f docker-compose.yml -f docker-compose.observability.yml --profile observability up -d
```

---

## First 10 minutes tutorial

See [`docs/user-guide/quickstart.md`](docs/user-guide/quickstart.md) for a guided walkthrough. In short:

```bash
# 1. Register a CSV folder and discover assets
datasentinel init --server http://127.0.0.1:8000
datasentinel login --email demo@datasentinel.local --password datasentinel-demo
datasentinel source add my-files --type csv --path examples/sample-data
datasentinel source test my-files
datasentinel discover my-files --wait
datasentinel assets list
datasentinel assets update orders.csv --owner data-platform --tags finance,critical
datasentinel notifications deliveries
datasentinel operations dead-letters

# 2. Profile an asset
datasentinel profile orders.csv --strategy FULL --wait

# 3. Validate and run a contract (server-backed, exit code 1 when checks fail)
datasentinel contract validate examples/contracts/orders.yml
datasentinel check examples/contracts/orders.yml --name orders --wait

# 4. Or execute deterministic checks fully offline (no server, no credentials)
datasentinel check examples/contracts/customers.yml --offline \
  --source-type csv --source-path examples/sample-data/customers.csv
```

CLI exit codes: `0` success · `1` validation/check failure · `2` configuration or usage error · `3` infrastructure/connection error.

Python SDK:

```python
from datasentinel import DataSentinelClient

with DataSentinelClient("http://127.0.0.1:8000", api_key="ds_…") as client:
    for asset in client.assets.list(health="CRITICAL").items:
        print(asset.qualified_name, asset.health_status)
    accepted = client.contracts.start_run("<contract-id>")
    run = client.runs.wait(accepted.run_id, timeout=60)
    print(run.status, run.summary_json)
    channel = client.notifications.update(
        "<channel-id>", name="oncall-webhook", secret={"signing_secret": "rotated"}
    )
    print(channel.name, channel.enabled)
```

---

## Contracts & checks

Contracts are strict, versioned YAML documents. Unknown rule types, unsupported options, duplicate check ids, invalid severities, bad cron expressions and unsafe predicates are rejected with **line and field errors**. Editing a contract creates a new immutable version; runs always record the exact version they executed.

```yaml
version: 1
asset:
  source: warehouse
  name: analytics.orders
  owner: data-platform
  tags: [finance, critical]
schedule:
  mode: orchestrator        # or: datasentinel (cron below is then used by Celery Beat)
  cron: "0 * * * *"
  timezone: UTC
checks:
  - id: orders-id-not-null
    type: not_null
    column: order_id
    severity: critical
  - id: orders-volume-drift
    type: row_count_anomaly
    baseline:
      strategy: rolling_median_mad
      lookback_runs: 28
      min_history: 12
      sensitivity: 3.5
    severity: warning
```

Supported rules (full reference with semantics, options and examples: [`docs/contracts/rules.md`](docs/contracts/rules.md)):

- **Schema**: `column_exists`, `column_type`, `column_set` (allowlist/denylist), `column_nullability`
- **Completeness**: `not_null`, `null_percentage`
- **Uniqueness**: `unique`, `duplicate_rows`
- **Validity**: `min_value`, `max_value`, `range`, `accepted_values`, `regex`, `string_length`, `date_parseable` (PostgreSQL `pg_input_is_valid` / DuckDB `TRY_CAST`), `sql_predicate` (restricted single boolean expression; validated tokens, no subqueries/comments/statements)
- **Referential integrity**: `referential_integrity` (aggregate `LEFT JOIN` against a referenced asset in the same data source)
- **Volume & freshness**: `row_count`, `freshness`
- **Anomaly & drift**: `row_count_anomaly`, `null_rate_anomaly`, `distribution_drift` (PSI or Jensen–Shannon against persisted histograms with warm-up and stable-baseline recovery)

All values are bound as parameters; identifiers are quoted through dialect-aware compilers. Locally validate any contract file with `datasentinel contract validate <file>`.

---

## Connectors & privacy model

- **PostgreSQL** — read-only session (`default_transaction_read_only=on`), statement timeouts, SSRF checks (loopback/private/link-local blocked unless `DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS=true`; cloud metadata endpoints always blocked), TLS modes, password encrypted at rest with Fernet.
- **Local files (CSV, Parquet, JSON Lines)** & **DuckDB files** — confined to `DATASENTINEL_ALLOWED_FILE_ROOTS`; symlinks escaping allowed roots are ignored; files are scanned lazily by DuckDB (or optionally by Polars for CSV/Parquet profiling via `engine: polars`) and never copied into the metadata database.
- **Profiles** store aggregate metrics only: row counts, null counts/percentages, distinct counts, min/max, mean/stddev, quantiles, length stats, equal-width histograms. Top values are opt-in and off by default. Raw rows and example values are never stored.
- **Sampling** is Bernoulli `random() < p`; sampled profiles are flagged `is_exact=false`, carry an explanatory note and are labelled **APPROXIMATE** across API and UI.

Details and the connector protocol: [`docs/connectors/README.md`](docs/connectors/README.md).

---

## API, authentication & security

- REST API under `/api/v1` with OpenAPI docs at `/api/docs` (disabled in production) and schema at `apps/web/lib/api/openapi.json`. The TypeScript client in `apps/web/lib/api/schema.d.ts` is generated from that snapshot and checked in CI.
- Authenticate with the HttpOnly `ds_session` cookie (plus `X-CSRF-Token` from the readable `ds_csrf` cookie on mutations) or with `Authorization: Bearer ds_…` API keys. Signed-in users can rotate their password via `POST /api/v1/auth/change-password` (verifies the current password and signs out other active sessions) and update their display name via `PATCH /api/v1/auth/me`, both from Settings → Workspace; workspace OWNERs can rename the current workspace via `PATCH /api/v1/workspace` (the slug stays immutable). API keys cannot change passwords or user profiles.
- Error envelope: `{"error": {"code", "message", "field_errors?", "request_id"}}` with `X-Request-ID` on every response.
- Health: `/health/live`, `/health/ready`; Prometheus metrics: `/system/metrics` (protected by `DATASENTINEL_METRICS_TOKEN` when set; hidden in production without a token).
- Threat model & abuse cases: [`docs/security/threat-model.md`](docs/security/threat-model.md). API reference: [`docs/api/README.md`](docs/api/README.md).

---

## Testing & quality

```bash
uv run ruff format --check . && uv run ruff check .
uv run pyright
uv run pytest -q                          # unit + contract + integration + security + e2e (needs local Postgres)
pnpm --filter web lint && pnpm --filter web typecheck && pnpm --filter web test
pnpm --filter web build
pnpm --filter web e2e                     # Playwright against running API + web + seeded demo
```

Test suites:

- **Backend unit** — domain invariants, RBAC, state machines, contract parser line errors, SQL rule compilation/evaluation (including date parsing, referential integrity and drift), anomaly algorithms, planner, dbt/framework integrations, security helpers.
- **Contract tests** — connector conformance (CSV/Parquet/JSONL/DuckDB + live PostgreSQL) including extended rules, Polars cross-checks, OpenAPI snapshot + TS client drift check.
- **Integration** — real PostgreSQL metadata DB: auth/CSRF/API keys/RBAC/rate limits, sources/secrets/catalogue/tenant isolation, contract versioning & runs, extended rules (referential/date/drift warm-up→detection→recovery), anomaly warm-up/detection/auto-resolve, incident lifecycle, webhook signing/retries/permanent failures/email fallback, lineage & dbt test-result ingestion, scheduler, outbox retry, transient backoff, timeout/permanent/exhausted errors, stuck-run recovery.
- **Security** — SQL injection via values & predicates, quoted identifiers, secret leakage, SSRF, CORS/security headers, metrics protection, unauthenticated access matrix.
- **E2E** — full API critical path (bootstrap → PostgreSQL source → discover → profile → contract → checks → incident → acknowledge/resolve → lineage → overview) plus CLI offline/exit-code tests.
- **Architecture** — Python AST/import/DI/worker/route/migration guardrails in `tests/architecture/test_layer_boundaries.py` and frontend package/import/client-boundary guardrails in `apps/web/tests/architecture.test.ts`; see [`docs/architecture/architecture-audit.md`](docs/architecture/architecture-audit.md) and [`architecture-compliance-matrix.md`](docs/architecture/architecture-compliance-matrix.md).
- **Frontend** — Vitest component/unit tests (including notification channel edit and failed-delivery retry); Playwright critical flows (auth, password change, display-name update, workspace rename, source testing plus SQLite source registration/discovery/edit, asset metadata editing, scoped API key create/use/revoke, starter contract authoring plus edit/validate/versioning/status toggle, contract run & evidence, incident ack/resolve, profile explorer, lineage, direct member addition/role change, invitation creation/acceptance, notifications create/edit/delete and retry, workspace switching, navigation, mobile drawer).

CI (`.github/workflows/ci.yml`) runs backend lint/types/tests, frontend format/lint/types/tests/build, a full API+worker+web E2E job, deterministic OpenAPI/TS drift checks, Docker image builds with Trivy scans and a security job (`pip-audit`, `pnpm audit`, secret scan, license audit, version consistency). `.github/workflows/release.yml` validates the tag/version, publishes scanned tagged images to GHCR, attaches an SBOM and creates a GitHub release (see [`docs/operations/release.md`](docs/operations/release.md)).

---

## Performance

Reproducible benchmark script: `scripts/benchmark_profile.py` (hardware, versions, row counts, elapsed time and peak RSS are recorded in [`docs/operations/benchmarks.md`](docs/operations/benchmarks.md) and `benchmarks-results.json`). On the 4 vCPU / 7.8 GB sandbox with PostgreSQL 18.7 and DuckDB 2.0.1:

| Profile workload (FULL, 6 columns) | 10K rows | 100K rows | 1M rows |
| --- | ---: | ---: | ---: |
| DuckDB database file | 0.028 s | 0.043 s | 0.119 s |
| Parquet via DuckDB scan | 0.025 s | 0.047 s | 0.135 s |
| CSV via DuckDB scan | 0.141 s | 0.279 s | 0.553 s |
| Parquet via Polars engine (`engine: polars`) | 0.032 s | 0.039 s | 0.111 s |
| PostgreSQL SQL pushdown | 0.037 s | 0.203 s | 3.473 s |

API metadata latency (warm single process): p95 4.5 ms for `GET /api/v1/assets`, 4.2 ms for runs, 5.1 ms for incidents, 9.4 ms for overview, 8.5 ms for contract validation — well inside the v1 targets (<300 ms reads, <700 ms writes). Multi-worker run throughput and latency are recorded in [`docs/operations/load-test.md`](docs/operations/load-test.md).

---

## Documentation index

- [`docs/user-guide/quickstart.md`](docs/user-guide/quickstart.md) — first 10-minute tutorial
- [`docs/contracts/rules.md`](docs/contracts/rules.md) — contract reference & rule catalog
- [`docs/connectors/README.md`](docs/connectors/README.md) — connector protocol, security & capability matrix
- [`docs/architecture/overview.md`](docs/architecture/overview.md) — C4-style diagrams, dependency rules, execution flow
- [`docs/architecture/architecture-audit.md`](docs/architecture/architecture-audit.md) — five-layer dependency audit, traced request flows, fixes, exceptions and residual risks
- [`docs/architecture/architecture-compliance-matrix.md`](docs/architecture/architecture-compliance-matrix.md) — evidence-backed PASS/FAIL/UNKNOWN compliance matrix
- [`docs/api/README.md`](docs/api/README.md) — API conventions, endpoint table, auth, pagination, error codes
- [`docs/security/threat-model.md`](docs/security/threat-model.md) — assets, trust boundaries, threats & mitigations, privacy model
- [`docs/operations/runbook.md`](docs/operations/runbook.md) — deployment profiles, backups/restore, worker failure, upgrades
- [`docs/operations/benchmarks.md`](docs/operations/benchmarks.md) — methodology, hardware, measured results
- [`docs/operations/load-test.md`](docs/operations/load-test.md) — multi-worker run throughput & latency test
- [`docs/operations/restore-drill.md`](docs/operations/restore-drill.md) — recorded PostgreSQL backup/restore drill
- [`docs/operations/security.md`](docs/operations/security.md) — CI security scans, license audit and SBOM
- [`docs/operations/release.md`](docs/operations/release.md) — versioning, tag/release workflow, post-release verification and rollback
- [`docs/integrations/README.md`](docs/integrations/README.md) — Airflow, Dagster, Prefect, dbt test ingestion and OpenLineage
- [`docs/developer-guide/README.md`](docs/developer-guide/README.md) — local workflow, adding rules/connectors, release steps
- [`docs/adr/`](docs/adr/) — architecture decision records
- [`AGENTS.md`](AGENTS.md) — working agreement for coding agents

---

## Roadmap

- Next connector wave: MySQL, BigQuery, Snowflake, Databricks SQL.
- Integrations: first-party Airflow provider package publication, dbt Cloud run hooks.
- Operations: optional AI-assisted incident summaries (disabled by default, sanitized metadata only).

## License

Apache License 2.0 — see [`LICENSE`](LICENSE). DataSentinel is an independent project; it is not affiliated with the PostgreSQL performance-monitoring product that uses a similar name. Check package registry, domain and trademark availability before any public launch.

## Contributing

Contributions are welcome — read [`CONTRIBUTING.md`](CONTRIBUTING.md), [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) and [`SECURITY.md`](SECURITY.md) first.
