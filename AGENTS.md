# AGENTS.md — Working agreement for coding agents

DataSentinel is built as a modular monolith with strict package boundaries. Read this file and `docs/architecture/overview.md` before changing code. The product/architecture source of truth is the DataSentinel build specification; `docs/adr/` records every material deviation or decision.

## Non-negotiable rules

1. **Inspect before changing.** Understand the package you are editing and run the relevant tests before and after.
2. **Keep dependency direction inward.** `domain` and `anomaly` are pure Python (stdlib only). `contracts`, `engine`, `profiler`, `connectors-base` must not import FastAPI, SQLAlchemy, Celery, Redis, Next.js or vendor connector drivers. `application` depends on domain + declared ports, never on FastAPI/SQLAlchemy/Celery. Adapters (`persistence`, `connectors-*`, `api`, `worker`, `web`) implement or call inward.
3. **No fake functionality.** No dead buttons, mocked success states, hard-coded dashboard numbers, placeholder handlers or TODO-only implementations. UI must reflect persisted API data.
4. **No unsafe shortcuts.** No `eval`/`exec`, no arbitrary user code execution, no string-interpolated SQL values or identifiers. Use bound parameters and dialect-quoted identifiers from the allowlisted rule compiler. `sql_predicate` only accepts the restricted grammar in `packages/contracts/datasentinel_contracts/sqlpredicate.py`.
5. **Keep data safe.** Never persist raw rows or sample values by default. Profiles store aggregates only; top values are opt-in. Secrets are encrypted with Fernet (`DATASENTINEL_ENCRYPTION_KEY`) and never appear in API responses, logs, errors, audit events or metric labels.
6. **Tenant scope + RBAC on the server.** Every repository read/write is scoped by `organization_id`; every use case calls `require_permission`; API-key scopes further restrict the key's role.
7. **Async work is durable.** API handlers only validate + persist + enqueue outbox events. Worker results, metric observations, incidents, delivery outbox rows and asset health are committed atomically. Tasks must be idempotent (`claim_run`, unique delivery keys).
8. **Finish what you start.** Run `make check` (or the equivalent commands) and `pnpm --filter web lint typecheck test build`; report real failures honestly. Do not mark a task complete with failing checks.

## Commands

| Purpose | Command |
| --- | --- |
| Install | `uv sync --all-packages` · `pnpm install --frozen-lockfile` |
| Infra | `docker compose up -d postgres valkey` |
| Migrate | `uv run alembic upgrade head` |
| Backend checks | `uv run ruff format --check . && uv run ruff check . && uv run pyright && uv run pytest -q` |
| Frontend checks | `pnpm --filter web lint && pnpm --filter web typecheck && pnpm --filter web test && pnpm --filter web build` |
| E2E (needs services + seeded demo) | `pnpm --filter web e2e` |
| Regenerate API client | `uv run python scripts/export_openapi.py && pnpm --filter web generate:api` |
| Local services | `scripts/dev-services.sh restart all` · `scripts/web-services.sh restart --build` |
| Seed demo | `uv run python scripts/load_demo_postgres.py && uv run python scripts/seed_demo.py --with-postgres` |

## Changing shared contracts

- **Contract rules**: add the rule in `packages/contracts/.../models.py` (enum, `RULE_FIELDS`, validation), implement SQL compilation/evaluation in `packages/connectors/base/.../rule_sql.py` (or schema evaluation), add docs in `docs/contracts/rules.md`, and tests in `tests/unit/test_contracts.py`, `tests/unit/test_rule_sql.py` and `tests/contract/test_connectors.py`. Regenerate OpenAPI + TS client if API schemas change.
- **Database schema**: edit `packages/persistence/datasentinel_persistence/models.py`, generate a migration (`uv run alembic revision --autogenerate -m "..."`), review upgrade/downgrade, apply and test from an empty database. Keep migrations forward-only in production runbooks.
- **API changes**: update Pydantic schemas in `apps/api/datasentinel_api/schemas.py`, regenerate the OpenAPI snapshot and TypeScript client, commit both; the drift test in `tests/contract/test_openapi_snapshot.py` enforces this.
- **Ports**: `packages/application/datasentinel_application/ports.py` is owned by the application layer. Publish interface changes before parallel work; update `SqlAlchemyRepository` and any fakes/tests together.

## Where things live

- Domain logic & state machines: `packages/domain/datasentinel_domain/`
- Contract syntax & validation: `packages/contracts/datasentinel_contracts/`
- SQL dialects & rule compiler: `packages/connectors/base/datasentinel_connectors_base/`
- Profiling SQL & assembly: `packages/profiler/datasentinel_profiler/`
- Anomaly statistics: `packages/anomaly/datasentinel_anomaly/`
- Use cases & worker executor: `packages/application/datasentinel_application/`
- Persistence: `packages/persistence/datasentinel_persistence/`
- API routes/deps: `apps/api/datasentinel_api/`
- Celery tasks & schedule: `apps/worker/datasentinel_worker/`
- Dashboard: `apps/web/` (server components fetch via `lib/api/server.ts`; client components use the generated OpenAPI client `lib/api/client.ts`)
- Tests mirror packages under `tests/` and `apps/web/tests|e2e`.

## Reporting format for agent tasks

Return: changed files, design decisions, commands run, actual test results, known limitations and follow-up work. Never claim a test passed unless it was executed.
