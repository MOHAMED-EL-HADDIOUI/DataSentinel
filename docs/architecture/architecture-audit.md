# DataSentinel five-layer architecture audit

- **Scope:** DataSentinel v0.1, all runtime adapters, Python packages, dashboard, migrations, deployment manifests, scripts and tests.
- **Audit date:** 2026-12-23.
- **Audit baseline:** commit `ed6ce2c` plus the architecture hardening changes recorded in this audit.
- **Method:** actual import and call-graph inspection (AST/source search), DI/runtime wiring trace, request/response trace through the running stack, migration/model/constraint inspection, security and operational configuration review, automated architecture guardrails, and live verification commands. Folder names alone were not treated as evidence.

## Executive verdict

DataSentinel is a modular monolith with isolated API, worker, persistence and connector adapters. After the fixes in this pass and the follow-up hardening pass, **all confirmed code-level five-layer dependency violations have been removed** and all repository-level `FAIL` items in the compliance matrix are closed. The remaining matrix status is only `UNKNOWN` for managed HA/PITR/failover, which requires external infrastructure:

- Frontend code uses the generated API client or the server-only API helper; no database, ORM, server-only module, `process.env` access or direct `fetch()` exists in `'use client'` code.
- API routes validate transport input, authentication and RBAC, and delegate to application services. Only the documented composition roots and health/metrics/rate-limit infrastructure modules import persistence/driver clients; routes no longer import contract parsers or profile-options DTOs.
- Application services use repository/connector/queue ports and have no FastAPI, Starlette, SQLAlchemy, psycopg, Redis, Celery or persistence imports.
- SQLAlchemy models, session/engine wiring and psycopg usage for metadata storage are confined to `packages/persistence` (plus the documented API health route and migration/composition tooling). Source connectors use source drivers as adapters, not metadata persistence.
- PostgreSQL metadata schema is managed by five linear Alembic migrations (single head `d9a1e6c4f2b7`) with foreign keys, unique constraints, partial unique indexes and 22 enum `CHECK` constraints; backup/restore and migration round-trip checks are reproducible.
- Compose `full` and Kubernetes deployment configs separate the migration owner role from the least-privilege `datasentinel_app` runtime role; a role provisioning script and manual scratch-DB validation verify DML access and DDL denial.

The compliance matrix is now **23 PASS, 0 FAIL, 1 UNKNOWN** in [`architecture-compliance-matrix.md`](architecture-compliance-matrix.md). The remaining `UNKNOWN` is managed PostgreSQL/Valkey HA, PITR/RPO/RTO and failover; all repository-level technical debt items from the earlier pass—outbound transport placement, `server-only` package guard, unused dependency, unbounded repository/lineage reads—are closed. Only the operational note for existing volumes/managed DB role provisioning and environment-blocked verification remain (see below).

## Audited layers and allowed dependencies

| Layer | Actual components | Responsibility and boundary |
| --- | --- | --- |
| **1. Frontend** | `apps/web` (Next.js 16 App Router, React 19, Tailwind, React Query, generated `openapi-fetch` client) | Browser components use `apps/web/lib/api/client.ts` against `/api/backend`; server components use `apps/web/lib/api/server.ts` against `DATASENTINEL_API_INTERNAL_URL`; `app/api/backend/[...path]/route.ts` is a runtime proxy to the FastAPI control plane. No database client, ORM or server secret belongs in the browser bundle. |
| **2. API** | `apps/api/datasentinel_api` (FastAPI, Pydantic schemas, middleware, rate limiter, tracing) | Transport validation, session/API-key authentication, CSRF, RBAC error mapping, response schemas and outbox-producing requests. Routes call application services injected by `dependencies.py`; they do not query repositories or SQL. |
| **3. Business services** | `packages/application/datasentinel_application` plus pure core packages (`domain`, `contracts`, `engine`, `profiler`, `anomaly`, `connectors-base`) | Use cases, authorization checks (`require_permission`), transaction orchestration, ports (`Repository`, `ConnectorProvider`, `OutboxDispatcher`), DTOs and settings. Must not import web frameworks, database drivers/ORM, broker clients or persistence adapters. |
| **4. Data access / adapters** | `packages/persistence/datasentinel_persistence`; source connectors and `connectors-factory`; `packages/outbound`; `apps/worker`; `packages/observability` | SQLAlchemy models/repository/unit-of-work and Alembic wiring for metadata; source connector adapters for PostgreSQL/DuckDB/SQLite/files/S3; outbound pinned-IP HTTP/SMTP adapters implementing application ports; Celery worker/beat orchestration and outbox/queue adapter; logging/metrics/tracing setup. Persistence has no HTTP/API/worker imports; observability has no database or application imports. |
| **5. Databases and external systems** | PostgreSQL 18 metadata DB; Valkey 9 broker/rate limiter/locks; customer source databases/files/S3; webhook/SMTP/Slack/Teams/PagerDuty destinations | Metadata is relational and tenant-scoped; raw source rows are not persisted (profiles are aggregates only, top values opt-in). Source credentials and channel secrets are encrypted with Fernet; migrations/constraints own schema integrity; backups/restore are documented and drilled. |

### Five-layer dependency and runtime map

```mermaid
flowchart TB
    subgraph L1["1. Frontend — apps/web"]
        Browser["Client components / features<br/>lib/api/client.ts (openapi-fetch)"]
        ServerUI["Server components<br/>lib/api/server.ts"]
        Proxy["/api/backend/[...path]<br/>runtime proxy"]
    end

    subgraph L2["2. API — apps/api"]
        Routes["FastAPI routes + Pydantic schemas<br/>validation, auth, RBAC, error envelope"]
        DI["Composition roots<br/>main.py + dependencies.py"]
        Sys["Approved infrastructure exceptions<br/>health/ready, metrics, rate limit"]
    end

    subgraph L3["3. Business services — packages/application"]
        Services["Use-case services<br/>Auth, Assets, Contracts, Runs,<br/>Notifications, Scheduler, Workspace"]
        Ports["Ports<br/>Repository, ConnectorProvider,<br/>OutboxDispatcher"]
    end

    subgraph L4["4. Data access / adapters"]
        Repo["packages/persistence<br/>SqlAlchemyRepository + ORM models"]
        SourceAdapters["Source connectors + factory<br/>Postgres, DuckDB, SQLite, S3, files"]
        Outbound["packages/outbound<br/>pinned HTTP + SMTP adapters"]
        Worker["Worker / Beat adapter<br/>Celery tasks + outbox dispatcher"]
        Obs["Observability adapter<br/>logs, metrics, tracing"]
    end

    subgraph L5["5. Databases and external systems"]
        PG[("PostgreSQL 18<br/>metadata")]
        Valkey[("Valkey 9<br/>broker / rate limits / locks")]
        Sources[("Source DBs / files / S3")]
        Destinations["Webhook / SMTP /<br/>Slack / Teams / PagerDuty"]
    end

    Browser -->|"approved client + CSRF"| Proxy
    ServerUI -->|"internal HTTP + cookies"| Routes
    Proxy -->|"internal HTTP"| Routes
    Routes --> Services
    DI -.->|"wires services with ports"| Routes
    Sys -->|"SELECT 1 readiness; pool metrics"| PG
    Sys --> Valkey
    Services --> Ports
    Ports -.->|"implemented by"| Repo
    Ports -.->|"implemented by"| SourceAdapters
    Ports -.->|"implemented by"| Outbound
    Ports -.->|"implemented by"| Worker
    Repo --> PG
    SourceAdapters --> Sources
    Outbound --> Destinations
    Worker --> Services
    Worker --> Valkey
    APIWorker["API / worker processes"] --> Obs
```

## Traced request and execution flows

These traces were followed through the actual files, DI factories, imports and repository/connector calls—not inferred from directory layout.

### 1. Browser asset list (`GET /api/v1/assets`)

1. `apps/web/features/assets/assets-table.tsx:112-114` calls `api.GET('/api/v1/assets', …)`.
2. `apps/web/lib/api/client.ts:13-28` creates the typed `openapi-fetch` client with `credentials: 'include'`, base URL `/api/backend` (or `NEXT_PUBLIC_API_BASE_URL`), and adds the `X-CSRF-Token` header from `ds_csrf` for mutating methods.
3. Browser request reaches `apps/web/app/api/backend/[...path]/route.ts:23-68`, which strips hop-by-hop headers, forwards cookies and the request body to `DATASENTINEL_API_INTERNAL_URL`, and preserves `Set-Cookie` responses. Server components instead use `apps/web/lib/api/server.ts:24-66` to forward the user's cookies to the internal API.
4. `apps/api/datasentinel_api/routes/v1/assets.py:28-52` validates/clamps query parameters and calls `AssetService.list`; the service comes from `dependencies.py:84-90`, which creates `SqlAlchemyRepository` in the API composition root.
5. `packages/application/datasentinel_application/assets.py:41-65` calls `require_permission(principal, Permission.ASSETS_READ)` and delegates to `Repository.list_assets`.
6. `packages/persistence/datasentinel_persistence/repository.py:969-1055` builds a SQLAlchemy `select(DataAssetRow).where(DataAssetRow.organization_id == organization_id)` query with bound filters/cursor predicates, applies sorting/limit, and maps rows to application DTOs through `_dto`. PostgreSQL returns only the tenant-scoped page; the route maps DTOs to `PageOut[AssetOut]`.

### 2. Channel edit (`PATCH /api/v1/notification-channels/{channel_id}`)

1. `apps/web/features/settings/channel-edit-dialog.tsx:64-109` builds a partial update with `expected_version: channel.version` and calls `api.PATCH`; only changed fields and optional secret rotation/clear are sent.
2. `apps/api/datasentinel_api/routes/v1/notifications.py:63-73` validates the request schema and delegates to `NotificationService.update_channel`.
3. `packages/application/datasentinel_application/notifications.py:415-506` enforces `NOTIFICATIONS_WRITE`, validates `expected_version`, rejects stale versions with `ConflictError` (mapped to HTTP 409 in `apps/api/datasentinel_api/main.py:54-65`), validates destination URLs (SSRF policy), encrypts secrets with Fernet before persistence, builds secret-free audit diffs, writes through the repository and commits.
4. `packages/persistence/datasentinel_persistence/repository.py:1972-2025` performs a tenant-scoped conditional `UPDATE … WHERE organization_id = :org AND id = :id AND version = :expected_version`; a zero row count distinguishes concurrent modification from not found. The service and audit row are committed atomically; the route returns the updated `ChannelOut`.

### 3. Login, session and CSRF boundary

1. `apps/web/features/auth/login-form.tsx:18-31` submits `POST /api/v1/auth/login` through the approved client.
2. `apps/api/datasentinel_api/routes/v1/auth.py:109-122` applies the login rate limit and delegates credential verification/session issuance to `AuthService.login`.
3. `packages/application/datasentinel_application/auth.py:140-187` verifies the scrypt password hash (constant-time dummy hash path for unknown users), resolves organization membership, hashes the opaque session token before storage, and commits through `Repository.create_session` (`repository.py:574-618`).
4. `apps/api/datasentinel_api/routes/v1/auth.py:49-69` sets `ds_session` as HttpOnly/SameSite=Lax (Secure when `PUBLIC_BASE_URL` is HTTPS) and `ds_csrf` as a readable double-submit cookie. For cookie-authenticated mutations, `apps/api/datasentinel_api/dependencies.py:175-215` resolves the principal through the injected `AuthService` and compares `X-CSRF-Token` against `ds_csrf` with `hmac.compare_digest`; Bearer `ds_` API keys use `AuthService.authenticate_api_key` and scope-limited authorization.
5. Auth profile/members/audit responses use application methods `AuthService.profile_context`, `update_member_role` and `list_audit_events` (`auth.py:313-331,433-468`) rather than route access to `service.repo`.

### 4. Validation run → outbox → worker → notification

```mermaid
sequenceDiagram
    participant UI as Browser / CLI
    participant API as API route
    participant App as Application service
    participant DB as PostgreSQL
    participant Beat as Beat / outbox publisher
    participant Q as Valkey / Celery
    participant W as Worker task
    participant S as Source connector
    participant N as Notification channel

    UI->>API: POST /api/v1/contracts/{id}/runs (optional Idempotency-Key)
    API->>App: RunService.create_validation_run()
    App->>DB: INSERT run (QUEUED) + outbox(run.requested) in one tx
    API-->>UI: 202 {run_id, status_url}
    Beat->>DB: read pending outbox rows
    Beat->>Q: dispatch deterministic Celery task
    Beat->>DB: mark outbox published
    Q->>W: execute_run(run_id)
    W->>App: RunExecutor.execute()
    App->>DB: atomic claim_run
    App->>S: parameterized aggregate / schema query
    S-->>App: aggregates only (no raw rows)
    App->>DB: atomic results, incidents, deliveries, outbox, run state
    Q->>W: deliver_notification(delivery_id)
    W->>App: NotificationService.deliver()
    App->>N: signed webhook / SMTP / Slack / Teams / PagerDuty
```

File-level evidence: `apps/api/datasentinel_api/routes/v1/contracts.py:133-154` creates runs through `RunService`; `packages/application/datasentinel_application/runs.py:41-90` checks `RUNS_CREATE` and creates the queued run; `packages/persistence/datasentinel_persistence/repository.py::create_run` persists run + outbox atomically. Worker/Beat tasks in `apps/worker/datasentinel_worker/tasks.py:65-239` now orchestrate `RunExecutor`, `NotificationService`, `OutboxPublisher`, `SchedulerService` and `WorkspaceService`; they release scheduler locks through `advisory_locked` in `apps/worker/datasentinel_worker/context.py:48-58` and make no direct `repo.<method>` calls. `packages/application/datasentinel_application/execution.py:92-146,345+` opens the source connector via `ConnectorProvider` and persists check results/incidents/deliveries transactionally; `notifications.py:719+` delivers notifications with SSRF validation, DNS-pinned outbound HTTP, circuit breaker and encrypted secrets.

### 5. CLI/SDK, server-rendered pages and inbound webhooks

- `packages/sdk/datasentinel/cli.py` builds `DataSentinelClient` (`client.py` uses `httpx` only against the HTTP API); metadata commands never import persistence drivers. Offline `packages/sdk/datasentinel/offline.py` uses pure `contracts`, `engine`, `connectors-base` and source connectors for local files/DuckDB/SQLite checks.
- `apps/web/app/(app)/assets/page.tsx` and `apps/web/app/(app)/overview/page.tsx` use `@/lib/api/server` (`getMe`, `serverGet`), which issues server-side HTTP requests with the caller's cookies; client files use `@/lib/api/client`.
- Slack/Teams callback routes `apps/api/datasentinel_api/routes/v1/notifications.py:110-150` validate signatures/tokens in `NotificationService.handle_slack_interaction` / `handle_teams_action`; handlers call application services rather than repositories.

## Confirmed violations found and fixed

| ID | Severity | Confirmed finding (before fix) | Impact | Fix and guardrail |
| --- | --- | --- | --- | --- |
| **F-01** | High (architectural) | API routes bypassed services: `routes/v1/auth.py` accessed `svc.repo.get_organization`, `svc.repo.get_user` and `svc.repo.list_audit_events`, computed permissions with `has_permission`, and called `svc.authorize`; `routes/v1/notifications.py::list_deliveries` called `svc.repo.list_deliveries` directly. | HTTP layer was coupled to repository/domain internals; business rules and transaction boundaries could be duplicated or skipped as endpoints evolve. | Added `AuthService.profile_context`, `list_audit_events`, tuple-returning `update_member_role`; added `NotificationService.list_deliveries`; routes now delegate only. Guarded by `tests/architecture/test_layer_boundaries.py::test_api_routes_do_not_query_repositories_or_databases`, `tests/integration/test_auth_api.py`, `tests/integration/test_incidents_notifications.py`. |
| **F-02** | Medium | Celery tasks called repository methods directly: `get_run_for_worker`, `finish_run`, `list_check_results`, `get_delivery_context`, `list_unpublished_outbox`, `count_dead_lettered_outbox`, and advisory-lock methods in `tasks.py`; delivery channel context was resolved in the task. | Worker adapter contained persistence/business logic, making the application boundary porous and duplicating service behavior. | Added application-facing helpers `RunExecutor.get_run_snapshot/list_check_results/fail_retry_exhausted`, `NotificationService.delivery_channel_type`, `OutboxPublisher.queue_depth/dead_letter_count`; moved advisory lock context to `worker/context.py::advisory_locked`; `tasks.py` now only orchestrates. Guarded by `test_worker_tasks_delegate_to_application_services_without_direct_repository_calls`; worker/scheduler integration tests pass. |
| **F-03** | Medium | `datasentinel_observability.telemetry` imported SQLAlchemy `Engine` and emitted SQLAlchemy cursor instrumentation; observability package was coupled to the ORM/persistence layer. | Violated “only persistence imports SQLAlchemy/psycopg for metadata persistence” and made observability unusable without SQLAlchemy. | Moved `instrument_sqlalchemy_engine` into `packages/persistence/datasentinel_persistence/db.py` (exported by persistence, imported by API/worker composition roots); removed it from observability `__init__`/telemetry; added `opentelemetry-api` to persistence dependencies. Verified SQL span emission (`sql SELECT`) and guardrail `test_observability_has_no_database_or_application_layer_imports` / ORM confinement test. |
| **F-04** | Low | `dependencies.get_principal` constructed `SqlAlchemyRepository`/`AuthService` directly instead of using a shared composition-root helper; `accept_invitation` manually parsed session/Bearer credentials; dead `get_repo` remained. | Duplicate composition wiring and auth resolution paths made route/DI boundaries inconsistent and increased cleanup risk. | Added a shared `_auth_service_scope` in `dependencies.py`; `get_principal`/new `get_optional_principal` resolve credentials through `AuthService` with a short-lived repository session that closes **before** route services run; `accept_invitation` uses `get_optional_principal`; removed dead `get_repo`. An intermediate attempt to keep the long-lived `Depends(auth_service)` generator in `get_principal` was rejected during verification because concurrent page API calls then held two pooled connections per request and deadlocked the pool; regression test `tests/integration/test_auth_api.py::test_authentication_session_closes_before_route_service_uses_pool` guards the final design. |
| **F-05** | Medium (operational) | `scripts/load_demo_postgres.py` could truncate/drop source tables on any host supplied with `--host` without confirmation. | Accidental destructive operation against a non-local/source database when running local demo tooling. | Added localhost-only default and explicit `--allow-remote` opt-in (`Refusing to modify a non-local PostgreSQL host…`). Guarded by `tests/architecture/test_layer_boundaries.py::test_destructive_demo_source_loader_requires_explicit_remote_opt_in`. |
| **F-06** | Medium (runtime, not a layer violation) | Verification of browser asset-metadata refresh exposed `TypeError: Response constructor: Invalid response status code 204` in `apps/web/app/api/backend/[...path]/route.ts` because the proxy passed an array-buffer body when forwarding 204/205/304 responses from API deletes/logout. | API operations returning no-content statuses failed through the browser proxy, causing errors and broken client refresh flows. | Proxy now passes `null` body for 204/205/304 statuses. Verified by the full Playwright suite (logout/delete/channel lifecycle flows) passing 28/28. |

No other confirmed violations of the required five-layer dependency rules remained in the final scans: API routes expose no `.repo`/SQL access, application packages have no forbidden framework/driver imports, persistence has no HTTP/API/worker imports, observability has no DB/application imports, SDK/CLI have no metadata-persistence imports, and the package import graph is acyclic/inward.

## Follow-up hardening pass (2026-12-23)

After the initial audit, the four `FAIL` rows in the compliance matrix were closed and verified:

| ID | Fixed gap | Implementation and evidence | Verification |
| --- | --- | --- | --- |
| **H-01** | API route conversion purity (`ARCH-008`) | `ContractService.create/update` now accept contract text + format and parse through `parse_contract_text`; `AssetService.start_profile_run` accepts a dict/`ProfileOptions`, validates it in the application layer and preserves HTTP 422 validation errors. Routes no longer import `datasentinel_contracts` or `datasentinel_connectors_base`; `test_api_routes_do_not_query_repositories_or_databases` now rejects those route imports. | Full backend suite passes; contract/profile integration and security tests pass; OpenAPI/TS client regenerated with identical path/schema counts. |
| **H-02** | Database enum `CHECK` constraints (`ARCH-016`) | Added 22 named `CheckConstraint`s to `packages/persistence/datasentinel_persistence/models.py` covering roles, statuses, types, severities, run kinds/triggers, incident states/events, notification channel/delivery types and lineage node types. Forward migration `d9a1e6c4f2b7_enum_check_constraints.py` creates them; downgrade drops them. Architecture test `test_enum_columns_have_database_check_constraints` checks model/migration parity. | Fresh migration round-trip: `26 → 1 → 26` tables, `check_constraints=22`, head `d9a1e6c4f2b7`; `alembic check` reports no new operations; integration test `test_database_check_constraints_reject_invalid_enum_values` verifies PostgreSQL rejects invalid `users.status` and `organization_members.role`; manual invalid-role insert rejected by `ck_organization_members_role`. |
| **H-03** | Least-privilege runtime DB role (`ARCH-018`) | Added `deployments/postgres/init-app-role.sh` and matching Kubernetes ConfigMap `postgres-initdb.yaml`; script creates `datasentinel_app` with `NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT`, `CONNECT`, `USAGE` on `public`, DML on tables, sequence usage and default privileges for migration-created objects. Compose API/worker/scheduler use `datasentinel_app` via `DATABASE_URL`; API migration command uses owner `MIGRATION_DATABASE_URL`; Kubernetes migration Job uses owner `DATABASE_URL` and runtime pods use `DATABASE_URL_APP`. `migrations/env.py` prefers `MIGRATION_DATABASE_URL`. `SECRET` example, Compose config, K8s README and runbook updated; architecture test `test_deployment_runtime_roles_are_least_privilege_and_separate_from_migration_owner` guards config/script parity. | `docker compose --profile full config` resolved runtime/migration DSNs correctly; `sh -n` + YAML parse passed; scratch DB and fresh real `postgres:18-alpine` initdb container verification: role attributes `false,false,false,false,true`, app DML `INSERT`/`SELECT` succeeded, `CREATE TABLE`/`CREATE ROLE` denied, bad enum rejected, Alembic upgrade succeeded using `MIGRATION_DATABASE_URL` owner while `DATABASE_URL` was the app role. Existing volumes need the script run once; managed production DBs need equivalent operator-provisioned roles. |
| **H-04** | Unbounded repository reads (`ARCH-021`) and lineage graph sizing | `list_all_organizations` is now paginated `list_organizations(limit, cursor)`; `list_members` is bounded (≤500, API `GET /members?limit=` default 200/max 500) and last-owner protection uses `count_members_with_role`; `list_scheduled_contracts`, `list_enabled_channels` and `list_enabled_channels_by_type` use cursor pages; application `channels.py` iterators stream enabled-channel pages for execution/dbt/Slack/Teams; scheduler/retention loops process page-by-page without collecting all contracts. Lineage graph reads now accept `node_limit`/`edge_limit` caps and return `truncated`; `/api/v1/lineage` and `/api/v1/lineage/{asset_id}` accept `limit` (default 1000, max 5000). | New unit test `tests/unit/test_channel_pagination.py::test_channel_iterators_follow_cursor_pages`; new integration test `test_lineage_endpoints_are_bounded_and_mark_truncation`; existing scheduler, notification, auth/RBAC, workspace retention/export and source/asset tests pass; OpenAPI/TS client regenerated for `/members?limit` and lineage `limit` params. |
| **H-05** | Outbound HTTP/SMTP transport placement (low debt) | Extracted `httpcore` and `smtplib` transport code from `packages/application` into new workspace package `packages/outbound/datasentinel_outbound` (`HttpOutboundClient`, `SmtpEmailSender`) implementing application ports in `datasentinel_application/outbound.py`; `NotificationService`/`AuthService` now receive injected ports; API/worker composition roots wire adapters; removed `httpx`/`httpcore` from application dependencies and old `outbound_http.py`. Architecture test `test_outbound_adapter_confines_http_and_smtp_transports` enforces confinement and package graph edges. | Full backend suite passes; outbound webhook/Slack/Teams/PagerDuty/SMTP invitation/delivery tests pass; application layer imports no `httpcore`/`httpx`/`smtplib`/`datasentinel_outbound`; `uv.lock` updated with new workspace package; targeted/full tests pass. |
| **H-06** | Frontend server-only guard + dependency/SBOM cleanup (low debt) | Added `server-only` npm package to `apps/web` and imported it in `lib/api/server.ts`; frontend architecture test asserts the guard. Removed unused `opentelemetry-instrumentation-sqlalchemy` from API dependencies/lock/venv and regenerated `docs/operations/sbom-python.json` (130 components). | Frontend format/lint/typecheck/Vitest/build pass; server helper cannot be bundled into client code (Next.js guard + architecture test); lockfile/SBOM consistent; license audit 130 distributions. |

## Approved exceptions and tooling boundaries

These are deliberate, narrow exceptions—not silent passes:

| Exception | Location / evidence | Why approved | Constraints |
| --- | --- | --- | --- |
| API composition roots / DI wiring | `apps/api/datasentinel_api/main.py:68-118`; `apps/api/datasentinel_api/dependencies.py:62-162` | Process startup must construct engine/session factory/cipher/rate limiter/provider and inject repository-backed services. | Only these two modules import `datasentinel_persistence`; route modules never do (`test_api_infrastructure_exceptions_are_explicit_and_narrow`). |
| API health/readiness and metrics route | `apps/api/datasentinel_api/routes/system.py:21-76` | `/health/ready` must verify DB connectivity with `SELECT 1`; metrics reads the engine pool/token-protected Prometheus payload. | Only SQL in API routes is exactly `SELECT 1`; metrics hidden in production without `DATASENTINEL_METRICS_TOKEN`; architecture test asserts SQL string list equals `["SELECT 1"]`. |
| API distributed rate limiter | `apps/api/datasentinel_api/rate_limit.py:47-121` | Valkey/Redis sorted-set limiter is an API-process infrastructure adapter; local memory fallback prevents fail-open. | Redis import is limited to this module; documented in runbook/threat model. |
| Worker adapter/context and Celery dispatcher | `apps/worker/datasentinel_worker/context.py:21-85`; `worker/outbox.py`; `worker/tasks.py:65-239` | Celery process must construct a long-lived engine/session factory and dispatch outbox events; tasks orchestrate application services and emit metrics/tracing. | Persistence imports are confined to `context.py`; tasks contain no direct repo method calls and are tested by the worker architecture guard. |
| Source connectors and connector factory | `packages/connectors/*` and `packages/connectors/factory` | Connectors implement the `ConnectorProvider` port for customer source databases/files/S3; they are not metadata persistence. | Source drivers stay out of application/core packages; SQL uses dialect-quoted identifiers/allowlisted rule compiler; read-only sessions where supported; secrets encrypted and errors/signatures scrubbed. |
| SDK/CLI | `packages/sdk/datasentinel` | Public client talks to the HTTP API; offline mode intentionally executes pure contracts/engine + source connectors for local data. | No SQLAlchemy/psycopg/SQLite/Redis/metadata persistence imports; architecture test enforces HTTP client usage for metadata CLI commands. |
| Migrations, backup and dev source tooling | `migrations/env.py`; `scripts/backup_restore_drill.sh`; `scripts/load_demo_postgres.py`; `scripts/seed_demo.py`; `scripts/benchmark_profile.py`; `examples/` | Alembic must import model metadata to generate/apply migrations; `MIGRATION_DATABASE_URL` lets migrations use an owner role while runtime uses the app role; backup tooling uses `pg_dump`/`pg_restore`; demo/benchmark tooling deliberately targets separate `demo_source`/sample sources. | Migrations are single-head linear and checked; demo Postgres loader is localhost-only unless `--allow-remote`; tooling never targets the live metadata DB as a source of raw data. |
| Next.js server API helper/proxy | `apps/web/lib/api/server.ts`; `apps/web/app/api/backend/[...path]/route.ts` | Server components need cookie-forwarded reads and the browser needs a same-origin runtime proxy to the internal API host. | No database clients in web dependencies; client code cannot import `lib/api/server` or use `fetch`/`process.env` (architecture tests); proxy strips hop-by-hop headers and preserves cookies. |

## Remaining operational notes and environmental limits

1. **Existing volumes / managed production DB roles (operational note):** the initdb role script runs automatically only on a fresh local/Kubernetes PostgreSQL data volume; existing volumes need `deployments/postgres/init-app-role.sh` (or equivalent SQL) run once, and managed production databases require an operator-provisioned runtime role and secret manager. The runbook and Kubernetes README document the procedure.
2. **Environment-unverified production operations (UNKNOWN):** managed PostgreSQL/Valkey HA failover, PITR/RPO/RTO, real Kubernetes ingress/PDB failover, full container image builds with Trivy, live Prometheus/Alertmanager routing, PostgreSQL RLS defense in depth, additional connectors, PyPI publication and real Airflow runtime remain external/environment-dependent and are not claimed as PASS. Local restore/migration drills, Compose config validation, fresh-container initdb role verification, kubeconform/kustomize/actionlint/shellcheck, Dockerfile build checks and architecture guardrails cover the reproducible local portions.
3. **No open repository-level technical debt remains from the audit:** outbound transports are extracted into an adapter package, frontend `server-only` guard is installed, unused SQLAlchemy instrumentation dependency is removed, and repository list/lineage reads are bounded/paginated.

## Automated architecture guardrails

### Python (`tests/architecture/test_layer_boundaries.py`, 17 tests)

Run with `uv run pytest -q tests/architecture/test_layer_boundaries.py` (also included in the default suite; marker `architecture` declared in `pyproject.toml`). The tests inspect AST imports, actual attribute access and configuration files rather than folder names:

1. `test_domain_and_anomaly_are_pure_stdlib_or_self` — pure stdlib/self imports.
2. `test_framework_free_shared_packages_have_no_framework_or_db_imports` — contracts/engine/profiler/connectors-base have no web/DB/driver/application/adapter imports.
3. `test_application_layer_has_no_web_db_driver_or_persistence_imports` — application avoids FastAPI/Starlette/SQLAlchemy/psycopg/sqlite/Redis/Celery/persistence/outbound/adapters/SDK and contains no `httpcore`/`httpx`/`smtplib` imports.
4. `test_outbound_adapter_confines_http_and_smtp_transports` — outbound package owns `httpcore`/`smtplib` transports, stays free of web/DB/broker/API/worker imports and implements application ports.
5. `test_observability_has_no_database_or_application_layer_imports` — observability remains logging/metrics/tracing only.
6. `test_data_access_layer_has_no_http_api_or_worker_imports` — persistence has no HTTP/API/worker/connector-driver imports.
7. `test_orm_and_postgres_driver_are_confined_to_persistence_and_approved_infrastructure` — SQLAlchemy/psycopg/PyMySQL imports only in persistence/approved surfaces; only `routes/system.py` health exception in API. `test_mysql_driver_is_confined_to_mysql_connector_adapter` — PyMySQL imports only in `packages/connectors/mysql`.
8. `test_api_routes_do_not_query_repositories_or_databases` — no route `.repo`/`.session`, `SqlAlchemyRepository`, SQL strings or direct persistence/driver/contract-parser/profile-DTO imports; every v1 route module imports an application service; health route SQL is exactly `SELECT 1`.
9. `test_api_infrastructure_exceptions_are_explicit_and_narrow` — infrastructure imports only in `main.py`, `dependencies.py`, `rate_limit.py`, `routes/system.py`; only `main.py`/`dependencies.py` wire persistence.
10. `test_worker_tasks_delegate_to_application_services_without_direct_repository_calls` — tasks have no repo method calls, use named application services, worker modules avoid API/FastAPI, and only `context.py` imports persistence.
11. `test_sdk_and_cli_use_http_api_and_do_not_import_metadata_persistence` — SDK/CLI avoid persistence/drivers; CLI metadata operations use `DataSentinelClient`.
12. `test_frontend_client_boundaries_and_approved_api_usage` — no DB client packages; client components avoid server-only modules/`process.env`/`fetch()`; server helper is never imported by client code.
13. `test_workspace_package_dependency_graph_is_acyclic_and_inward` — explicit allowed outgoing edges for core/application/persistence/outbound/observability/API/worker plus cycle detection.
14. `test_enum_columns_have_database_check_constraints` — 22 expected `CheckConstraint` names exist in both models and the forward migration.
15. `test_deployment_runtime_roles_are_least_privilege_and_separate_from_migration_owner` — Compose/Kubernetes runtime app role separation, owner migration role, initdb script privilege flags and host ConfigMap parity.
16. `test_destructive_demo_source_loader_requires_explicit_remote_opt_in` — destructive demo loader guard remains present.
17. `test_migrations_have_single_head_and_linear_ancestry` — single migration head and all revisions reachable in linear ancestry.

### Frontend (`apps/web/tests/architecture.test.ts`, 3 tests)

Run with `pnpm --filter web test -- --run tests/architecture.test.ts` (or full Vitest suite):

1. No database/ORM packages in `apps/web/package.json` dependencies.
2. Server-only modules and `process.env` are kept out of `'use client'` files; forbidden persistence/driver module imports are rejected.
3. Browser feature/component code does not bypass the approved API client with direct `fetch()`.

## Verification evidence (final pass)

Commands executed after the architecture changes and documentation updates:

| Check | Command | Result |
| --- | --- | --- |
| Backend format/lint/types/tests | `uv run ruff format --check . && uv run ruff check . && uv run pyright && uv run pytest -q` | `233 files already formatted`; `All checks passed!`; `0 errors, 0 warnings, 0 informations`; **274 passed**, 1 third-party Starlette/httpx deprecation warning |
| Architecture guardrails | `uv run pytest -q tests/architecture/test_layer_boundaries.py` | **17 passed** |
| Frontend format/lint/types/tests/build | `pnpm --filter web format:check && pnpm --filter web lint && pnpm --filter web typecheck && pnpm --filter web test && pnpm --filter web build` | Prettier clean; ESLint clean; `tsc --noEmit` clean; **51 Vitest tests passed** (including 3 architecture tests); production build completed |
| Frontend architecture only | `pnpm --filter web exec vitest run tests/architecture.test.ts` | **3 passed** |
| Deployment config / tooling checks | `docker compose --profile full config`; `kustomize v5.8.3 build`; `kubeconform v0.8.0 -strict` over manifests and rendered output; `actionlint 1.7.12 -shellcheck` over workflows; `shellcheck 0.12.0` over scripts + `init-app-role.sh`; `docker buildx build --check` for API/web Dockerfiles | Compose roles resolved; kustomize rendered 19 resources; kubeconform: **20 resources/14 files valid**, rendered **19/19 valid**; `actionlint=PASS`; `shellcheck_all=PASS`; both Dockerfile checks reported “Check complete, no warnings found.” |
| Least-privilege runtime role verification | Scratch DB `datasentinel_role_verify` and fresh real `postgres:18-alpine` initdb container (tmpfs data volume + init script mount): init script with app role, `alembic upgrade` via `MIGRATION_DATABASE_URL` owner while `DATABASE_URL` was app role, psql DML/DDL/check probes | Role attrs `false,false,false,false,true` (not superuser/createdb/createrole/no-inherit/login); app DML insert/select succeeded; `CREATE TABLE` and `CREATE ROLE` denied; invalid enum rejected by `ck_organization_members_role`; fresh container head `d9a1e6c4f2b7`; `container_role_verify=PASS` |
| Migration drift/head | `.venv/bin/alembic check && .venv/bin/alembic heads` | `No new upgrade operations detected.`; single head `d9a1e6c4f2b7 (head)` |
| Fresh migration round-trip | scratch DB `datasentinel_migtest`: `alembic upgrade head → downgrade base → upgrade head`; table/constraint/version checks; drop scratch DB | `tables_after_upgrade=26`, `check_constraints=22`, `tables_after_downgrade=1`, `tables_after_reupgrade=26`, `alembic_version=d9a1e6c4f2b7`, `migration_roundtrip=PASS` |
| Backup/restore drill | `scripts/backup_restore_drill.sh` against final clean seeded DB | `backup=104.0K source_counts=1,11,7,16,7,0,15 restored_counts=1,11,7,16,7,0,15 alembic=d9a1e6c4f2b7 public_tables=26`; `backup_restore_drill=PASS` |
| Security/version scans | `uv run python scripts/check_secrets.py && uv run python scripts/check_versions.py && uv run python scripts/license_audit.py`; `pnpm audit --audit-level high`; `uvx pip-audit -r /data/tmp/opencode/requirements-audit.txt` | Version `0.1.0` consistent; secret scan passed; license audit inspected 130 Python distributions with no GPL/AGPL; `pnpm audit` → `No known vulnerabilities found`; `pip-audit` → `No known vulnerabilities found`; SBOM regenerated with 130 components |
| SQL instrumentation regression | Live in-memory OTel provider check invoking `instrument_sqlalchemy_engine` and `SELECT 1` | `sql_spans ['sql SELECT']`; `sql_instrumentation=PASS` |
| Runtime smoke | `curl /health/ready` and web `/login`; Playwright suite against seeded demo after final rebuild/reset | API `{"status":"ready","checks":{"database":"ok"}}`; web HTTP 200; Playwright **28 passed** (final clean reset/reseed applied after E2E; clean counts `1,11,7,16,7,0,15`) |

Known environment limits are listed in the matrix and in the residual risks above; no unexecuted check is reported as passing.

## Implementation summary (changed files)

| File | Change |
| --- | --- |
| `apps/api/datasentinel_api/routes/v1/auth.py` | Removed direct repo access and route-side permission calculation; delegates profile, member-role and audit flows to `AuthService`; uses `Depends(get_optional_principal)` for invitation acceptance. |
| `apps/api/datasentinel_api/routes/v1/notifications.py` | Delivery listing delegates to `NotificationService.list_deliveries`. |
| `apps/api/datasentinel_api/dependencies.py` | Removed dead `get_repo`; added shared `_auth_service_scope`; `get_principal`/`get_optional_principal` resolve auth through a short-lived `AuthService` session that closes before route services run (prevents connection-pool deadlock). |
| `apps/web/app/api/backend/[...path]/route.ts` | Proxy now sends a `null` body for 204/205/304 upstream responses (undici rejects non-null bodies on no-content statuses). |
| `tests/integration/test_auth_api.py` | Added regression test asserting authentication session is closed before a route service checks out a pooled DB connection. |
| `packages/application/datasentinel_application/auth.py` | Added `profile_context`, `list_audit_events`; `update_member_role` returns `(Membership, User)`; service-level permission checks. |
| `packages/application/datasentinel_application/notifications.py` | Added `list_deliveries` and `delivery_channel_type` worker helper. |
| `packages/application/datasentinel_application/execution.py` | Added worker-facing run snapshot/check-results/retry-exhausted helpers around repository access. |
| `packages/application/datasentinel_application/scheduling.py` | Added `OutboxPublisher.queue_depth` and `dead_letter_count` helpers. |
| `apps/worker/datasentinel_worker/context.py` | Added `advisory_locked` context manager wrapping repository advisory lock lifecycle. |
| `apps/worker/datasentinel_worker/tasks.py` | Replaced direct repository calls with application-service helpers; tasks orchestrate services/metrics/tracing only. |
| `packages/persistence/datasentinel_persistence/db.py` + `__init__.py` | Moved `instrument_sqlalchemy_engine` into persistence; exported there. |
| `packages/observability/datasentinel_observability/telemetry.py` + `__init__.py` | Removed SQLAlchemy instrumentation dependency; observability retains tracing/logging/metrics only. |
| `apps/api/datasentinel_api/main.py`, `apps/worker/datasentinel_worker/context.py` | Import SQL instrumentation from persistence composition root. |
| `packages/persistence/pyproject.toml`, `uv.lock` | Added `opentelemetry-api` to persistence dependencies/lock. |
| `pyproject.toml` | Added `architecture` pytest marker. |
| `tests/architecture/test_layer_boundaries.py` | Added 16 Python AST/static architecture guardrail tests (including CHECK-constraint parity and least-privilege deployment role/parity guards). |
| `apps/web/tests/architecture.test.ts` | Added 3 frontend package/import/client-boundary guardrail tests. |
| `scripts/load_demo_postgres.py` | Added localhost guard and `--allow-remote` opt-in for destructive demo source reloads. |
| `apps/api/datasentinel_api/routes/v1/contracts.py`, `packages/application/datasentinel_application/contracts.py` | Moved contract text parsing into `ContractService`; routes pass text/format only and no longer import core parsers. |
| `apps/api/datasentinel_api/routes/v1/assets.py`, `packages/application/datasentinel_application/assets.py` | Moved `ProfileOptions` construction/validation into `AssetService`; routes pass request data and no longer import connector DTOs. |
| `packages/persistence/datasentinel_persistence/models.py`, `migrations/versions/d9a1e6c4f2b7_enum_check_constraints.py` | Added 22 named enum `CHECK` constraints with forward/downgrade migration; `migrations/env.py` supports `MIGRATION_DATABASE_URL`. |
| `packages/application/datasentinel_application/{channels.py,auth.py,workspace.py,scheduling.py,execution.py,dbt_ingest.py,notifications.py}`, `packages/persistence/.../repository.py`, `ports.py`, `apps/api/.../auth.py` | Added bounded/paginated organization, member, scheduled-contract and enabled-channel reads; streaming channel iterators; `/members?limit`; last-owner count query. |
| `deployments/postgres/init-app-role.sh`, `deployments/kubernetes/postgres-initdb.yaml`, `docker-compose.yml`, `deployments/kubernetes/{postgres,api,worker,scheduler,migration-job,secret.example,kustomization}.yaml`, `.env.example` | Added least-privilege runtime role provisioning and owner/runtime DB credential split for Compose and Kubernetes. |
| `apps/web/lib/api/openapi.json`, `apps/web/lib/api/schema.d.ts` | Regenerated OpenAPI snapshot and TypeScript client for `/members?limit` and lineage `limit` query parameters (still 63 paths/83 schemas). |
| `packages/application/datasentinel_application/outbound.py`, `packages/outbound/datasentinel_outbound/*`, `apps/api/datasentinel_api/dependencies.py`, `apps/worker/datasentinel_worker/{context,tasks}.py` | Extracted pinned-IP HTTP and SMTP transports into new `datasentinel-outbound` adapter package implementing application ports; removed old application `outbound_http.py` and `httpx`/`httpcore` dependencies; composition roots inject adapters. |
| `apps/web/lib/api/server.ts`, `apps/web/package.json`, `pnpm-lock.yaml` | Installed `server-only` npm guard and imported it in the server helper; frontend architecture test asserts the guard. |
| `apps/api/pyproject.toml`, `uv.lock`, `pyproject.toml`, `tests/unit/test_packaging.py`, `docs/operations/sbom-python.json` | Added outbound workspace package/member/source; removed unused `opentelemetry-instrumentation-sqlalchemy`; updated package count/PEP 561; regenerated SBOM (130 components). |
| `apps/api/datasentinel_api/routes/v1/lineage.py`, `packages/application/datasentinel_application/{lineage.py,ports.py}`, `packages/persistence/datasentinel_persistence/repository.py`, `tests/integration/test_lineage_api.py` | Bounded lineage node/edge reads with `limit` query params (default 1000/max 5000), `truncated` flag and integration coverage. |
| `tests/unit/test_channel_pagination.py`, `tests/integration/test_transactions_observability.py` | Added cursor-page iterator unit test and database `CHECK` constraint rejection integration test. |
| `docs/operations/runbook.md`, `docs/operations/restore-drill.md`, `deployments/kubernetes/README.md`, `.env.example` | Documented least-privilege role provisioning/migration DSN, updated drill/migration head and deployment notes. |
| `deployments/docker/api.Dockerfile`, `scripts/web-services.sh` | Added `packages/outbound/pyproject.toml` to API/worker Docker build context; fixed ShellCheck warnings in local web service helper. |
| `docs/architecture/architecture-audit.md`, `docs/architecture/architecture-compliance-matrix.md` | Added this evidence-backed audit and compliance matrix, including follow-up hardening results. |
| `README.md`, `docs/architecture/overview.md`, `CHANGELOG.md` | Linked the architecture audit/matrix, updated dependency notes and recorded the architecture hardening in the changelog. |
