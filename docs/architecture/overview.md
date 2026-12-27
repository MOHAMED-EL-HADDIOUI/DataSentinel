# Architecture overview

## System context

```mermaid
flowchart LR
    User[Data engineer / analyst] --> Web[Next.js dashboard]
    Dev[Developer / CI] --> CLI[datasentinel CLI & SDK]
    OL[Airflow / dbt / OpenLineage producers] --> API
    Web --> API[FastAPI control plane]
    CLI --> API
    API --> PG[(PostgreSQL 18 metadata)]
    API --> OUTBOX[outbox_events]
    OUTBOX --> BEAT[Celery Beat publisher]
    BEAT --> VALKEY[(Valkey 9)]
    VALKEY --> WORKER[Celery worker]
    WORKER --> ENGINE[Run executor]
    ENGINE --> CONN[Connectors: Postgres / S3 / SQLite / DuckDB / files]
    CONN --> SRC[(Sources)]
    ENGINE --> PG
    API --> OTEL[OpenTelemetry / Prometheus]
    WORKER --> OTEL
```

## Containers

| Unit | Responsibility | Process |
| --- | --- | --- |
| `web` | Dashboard UI, server-rendered reads, runtime `/api/backend` proxy | Next.js 16 standalone server |
| `api` | Auth, RBAC, validation, CRUD, outbox writes, lineage ingest, synchronous connection tests | Uvicorn / FastAPI |
| `worker` | Discovery, profiling, validation, incident & baseline updates, notification delivery | Celery worker (`datasentinel` queue) |
| `scheduler` / `beat` | Publishes outbox, enqueues due cron contracts, recovers stuck runs | Celery Beat (single instance) |
| `postgres` | Metadata, contracts, runs, results, incidents, audit, outbox | PostgreSQL 18 |
| `valkey` | Celery broker/result backend and short-lived scheduler locks | Valkey 9 |

## Bounded contexts and dependency rule

```
                ┌──────────────────────────────────────────────┐
Adapters  ───►  │ apps/api · apps/worker · persistence ·        │
                │ connectors/* · observability · sdk · web      │
                └──────────────────────┬───────────────────────┘
                                       │ depends on
                ┌──────────────────────▼───────────────────────┐
Ports/Use ───►  │ datasentinel-application                      │
cases           │  services, ports (Repository, ConnectorProvider,│
                │  OutboxDispatcher), DTOs, settings            │
                └──────────────────────┬───────────────────────┘
                                       │ depends on
Pure core ───►  ┌──────────────────────▼───────────────────────┐
                │ domain · contracts · engine · profiler ·      │
                │ connectors-base · anomaly · integrations      │
                └──────────────────────────────────────────────┘
```

- **Domain** (`datasentinel-domain`): enums, RBAC matrix, run/incident state machines, incident fingerprinting, scrypt password hashing, API key/session token helpers. Standard library only.
- **Contracts** (`datasentinel-contracts`): strict Pydantic models, per-rule allowed/required fields, cron/timezone validation, duration parsing, YAML parser with line/field error mapping, duplicate-key rejection, restricted `sql_predicate` tokenizer.
- **Engine** (`datasentinel-engine`): compiles a contract version into an `ExecutionPlan` of `CompiledCheck`s, evaluates anomaly checks against metric history, summarizes outcomes.
- **Connectors base**: `DataConnector` protocol, capability declaration, JSON-safe models, `SqlDialect` implementations, allowlisted `rule_sql` compiler/evaluators, schema rule evaluators.
- **Profiler**: profile metric SQL builders (column queries, histograms, opt-in top values) and assembly into privacy-safe `ColumnProfile`/`TableProfile` models.
- **Anomaly**: rolling median/MAD, IQR fallback, constant baseline handling, seasonality buckets, PSI, Jensen–Shannon divergence.
- **Integrations**: OpenLineage-shaped event validation/normalization; dbt manifest/run_results + test-result parsing; Airflow/Dagster/Prefect helpers that reuse the SDK's `run_contract_checks` and import framework APIs lazily (no orchestration dependency at import time).

## Execution sequence (validation run)

```mermaid
sequenceDiagram
    participant UI as Dashboard/CLI
    participant API
    participant DB as PostgreSQL
    participant Beat as Celery Beat
    participant Q as Valkey
    participant W as Worker
    participant S as Source
    UI->>API: POST /contracts/{id}/runs (optional Idempotency-Key)
    API->>DB: INSERT run (QUEUED) + outbox(run.requested) in one tx
    API-->>UI: 202 {run_id, status_url}
    Beat->>DB: SELECT unpublished outbox events
    Beat->>Q: execute_run(run_id) (deterministic task id)
    Beat->>DB: mark outbox published
    W->>DB: UPDATE runs SET RUNNING WHERE status=QUEUED (atomic claim)
    W->>DB: load immutable contract version + asset + source
    loop each enabled check (with heartbeat + cancel checks)
        W->>S: parameterized aggregate SQL / schema inspect
        S-->>W: aggregate row(s) only
        alt anomaly check
            W->>DB: load valid metric history
            W->>W: evaluate baseline (warm-up / normal / anomaly)
        end
    end
    W->>DB: single transaction: results, metric observations, baselines, incidents, events, delivery+outbox rows, asset health, run SUCCEEDED
    Beat->>Q: deliver_notification(delivery_id) from new outbox rows
    W->>W: deliver webhook (HMAC) / SMTP email, record delivery attempt
```

## Package map

| Package | Depends on | Notes |
| --- | --- | --- |
| `datasentinel-domain` | stdlib | pure |
| `datasentinel-anomaly` | stdlib | pure |
| `datasentinel-contracts` | domain, pydantic, pyyaml, croniter | framework-free |
| `datasentinel-connectors-base` | domain, contracts, pydantic | framework-free |
| `datasentinel-profiler` | connectors-base, polars | pure SQL builders/assembly + optional Polars profile engine |
| `datasentinel-connectors-postgres` | base, profiler, psycopg | adapter |
| `datasentinel-connectors-mysql` | base, profiler, domain, PyMySQL | read-only MySQL 8 sessions (pinned-IP TLS, window-function quantiles) |
| `datasentinel-connectors-duckdb` | base, profiler, duckdb | adapter |
| `datasentinel-connectors-files` | base, duckdb connector, profiler | adapter |
| `datasentinel-connectors-sqlite` | base, profiler, stdlib `sqlite3` | read-only SQLite files; connection-local aggregates/dialect adapters |
| `datasentinel-connectors-s3` | base, duckdb, profiler, boto3 | presigned-URL lazy scans of S3-compatible buckets with credential/signature scrubbing |
| `datasentinel-connectors-factory` | application, connector adapters | implements `ConnectorProvider` |
| `datasentinel-engine` | domain, contracts, base, anomaly, pydantic | framework-free |
| `datasentinel-application` | domain, contracts, base, engine, anomaly, pydantic, pydantic-settings, croniter, cryptography | use cases + ports; no FastAPI/SQLAlchemy/psycopg/Redis/Celery/HTTP/SMTP transports |
| `datasentinel-persistence` | application, domain, SQLAlchemy 2.1, Alembic, psycopg, opentelemetry-api | adapter + SQLAlchemy OTel cursor instrumentation |
| `datasentinel-observability` | structlog, prometheus-client, OpenTelemetry | adapter |
| `datasentinel-outbound` | application, httpcore | pinned-IP HTTP + SMTP outbound adapters implementing application ports |
| `datasentinel-integrations-openlineage` / `-dbt` | pydantic | framework-free |
| `datasentinel-integrations-airflow` / `-dagster` / `-prefect` | `datasentinel-sdk` (+ optional framework extra) | adapters; framework imports are lazy |
| `datasentinel-api` | fastapi, uvicorn, application, persistence, observability, outbound, factory, integrations | adapter |
| `datasentinel-worker` | celery, redis, application, persistence, observability, outbound, factory | adapter |
| `datasentinel-sdk` (import `datasentinel`) | httpx, pydantic, typer, contracts, engine, connectors | public SDK + CLI |

## Database model (25 tables + Alembic version)

`organizations`, `users`, `organization_members`, `invitations`, `sessions`, `api_keys`, `data_sources`, `data_assets`, `asset_schema_snapshots`, `contracts`, `contract_versions`, `checks`, `runs`, `check_results`, `asset_profiles`, `metric_observations`, `baseline_models`, `incidents`, `incident_events`, `notification_channels`, `notification_deliveries`, `lineage_nodes`, `lineage_edges`, `audit_events`, `outbox_events`. Per-workspace retention windows are columns on `organizations`.

Key integrity rules:

- Partial unique index `uq_incidents_unresolved(asset_id, fingerprint) WHERE state IN ('OPEN','ACKNOWLEDGED')` — one active incident per asset+check.
- Unique `(incident_id, channel_id, event_type)` on deliveries — dedupe.
- Unique `(asset_id, metric_key)` on `baseline_models`, unique `(organization_id, namespace, name)` on lineage nodes, unique `(upstream_node_id, downstream_node_id)` on edges.
- Unique `runs.idempotency_key` (nullable) for API Idempotency-Keys and minute-level schedule keys.
- All tenant-owned tables are reachable via `organization_id` or an organization-owned parent.

## Public API surface

60 versioned paths (74 operations) under `/api/v1` plus `/health/live`, `/health/ready`, `/system/metrics` (63 paths and 83 schemas in the OpenAPI snapshot). Notification channels carry `version`/`circuit_open_until`; deliveries are tenant-scoped with a failed-delivery retry endpoint; outbox dead letters have admin list/replay endpoints. See [docs/api/README.md](../api/README.md).

## Frontend architecture

- `apps/web/app/(app)/*` server components fetch with the caller's cookies; `apps/web/app/(auth)/*` handles login and first-run setup.
- Client views (`features/*`) use React Query + the generated `openapi-fetch` client; mutations send `X-CSRF-Token`.
- `/api/backend/[...path]` runtime proxy forwards to `DATASENTINEL_API_INTERNAL_URL`.
- Design system: Tailwind v4 tokens (`app/globals.css`), Radix-based primitives (`components/ui`), consistent `StatusBadge`, `PageHeader`, `EmptyState`, `JsonBlock`, `Toast`, `LinkTabs`, `AutoRefresh`.

## Layer compliance audit

- Five-layer audit, traced request flows, fixed violations, approved exceptions and residual risks: [`architecture-audit.md`](architecture-audit.md).
- Requirement-by-requirement evidence matrix with `PASS`/`FAIL`/`UNKNOWN` statuses: [`architecture-compliance-matrix.md`](architecture-compliance-matrix.md).
- Guardrails: `tests/architecture/test_layer_boundaries.py` and `apps/web/tests/architecture.test.ts`.
