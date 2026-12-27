# Developer guide

## Prerequisites & bootstrap

- Python 3.13.x, `uv` (lockfile `uv.lock`), Node 22 LTS, `pnpm` 12.15 (`pnpm-lock.yaml`), Docker Compose.
- `uv sync --all-packages` installs every workspace member in editable mode into `.venv`.
- `pnpm install --frozen-lockfile` installs the dashboard workspace.
- `cp .env.example .env`; generate secret values for anything beyond local demo use.

## Daily workflow

```bash
docker compose up -d postgres valkey
uv run alembic upgrade head
uv run uvicorn datasentinel_api.main:create_app --factory --reload --host 127.0.0.1 --port 8000   # terminal 1
uv run celery -A datasentinel_worker.celery_app:celery_app worker -Q datasentinel --loglevel=INFO   # terminal 2
uv run celery -A datasentinel_worker.celery_app:celery_app beat --loglevel=INFO                     # terminal 3
pnpm --filter web dev                                                                                # terminal 4
```

Or manage background processes with `scripts/dev-services.sh {start|stop|restart} [api|worker|beat|all]` and `scripts/web-services.sh {start|stop|restart} [--build]` (standalone server; rebuild first when frontend changes).

## Project conventions

- **Package boundaries** — see `AGENTS.md` and `docs/architecture/overview.md`. Before adding an import, check it points inward.
- **Async durability** — API routes never execute connector queries or long work; they persist state + outbox event and return `202`. Worker tasks call the application `RunExecutor`; all validation finalization happens in one transaction.
- **Errors** — raise domain errors (`NotFoundError`, `ConflictError`, `PermissionDeniedError`, `RuleError`, `ContractValidationError`) or `ConnectorError`; the API maps them to the consistent error envelope. Never include secrets or raw values in messages.
- **Privacy** — aggregates only. New profile metrics must not store row values unless explicitly opt-in and documented.
- **Configuration** — add settings to `packages/application/datasentinel_application/settings.py` (use `AliasChoices` when an env var is prefixed with `DATASENTINEL_`), document them in `.env.example` and the runbook.

## Testing locally

```bash
# Backend (needs PostgreSQL at localhost:5432; integration fixtures create and migrate `datasentinel_test`)
uv run pytest -q                       # all suites
uv run pytest tests/unit -q            # fast, no infrastructure
uv run pytest tests/contract -q        # connectors incl. live PostgreSQL demo_source + OpenAPI snapshot
uv run pytest tests/integration -q     # API + worker executor with real PostgreSQL
uv run pytest tests/security -q
uv run pytest tests/e2e -q             # API critical path + CLI offline tests

# Frontend
pnpm --filter web lint
pnpm --filter web typecheck
pnpm --filter web test                 # Vitest + Testing Library (41 tests)
pnpm --filter web build
pnpm --filter web e2e                  # Playwright (28 tests) against seeded demo at :3000
```

Integration tests use `TEST_DATABASE_URL` (default `postgresql+psycopg://datasentinel:datasentinel@localhost:5432/datasentinel_test`), create/migrate the database once per session and truncate all tables between tests. The PostgreSQL connector test and the full-flow E2E test use the `demo_source` database created by `scripts/load_demo_postgres.py` and skip gracefully if it is absent. The in-process `WorkerHarness` drives the real outbox, executor, incident and notification code paths; the Playwright suite exercises real Celery worker/beat processes.

## Refreshing README screenshots

With the local stack running and the demo seeded, regenerate `docs/assets/screenshots/*.png`:

```bash
pnpm --filter web screenshots
```

The script (`apps/web/scripts/capture-screenshots.mjs`) logs in as the demo user (reusing the E2E storage state when present) and captures the 18 documented pages at a 1440px viewport.

## Regenerating the API client

```bash
uv run python scripts/export_openapi.py     # writes apps/web/lib/api/openapi.json
pnpm --filter web generate:api              # writes apps/web/lib/api/schema.d.ts
uv run pytest tests/contract/test_openapi_snapshot.py -q
```

## Database migrations

```bash
# after editing packages/persistence/datasentinel_persistence/models.py
uv run alembic revision --autogenerate -m "describe change"
uv run alembic upgrade head
uv run alembic downgrade -1 && uv run alembic upgrade head   # review reversibility locally
```

Always commit the generated migration under `migrations/versions/`. Test from an empty database (`DROP SCHEMA public CASCADE; CREATE SCHEMA public; alembic upgrade head`).

## Adding a profile metric

1. Add SQL expression in `packages/profiler/datasentinel_profiler/sql.py` using dialect methods (no raw string identifiers).
2. Map the raw row in `packages/profiler/datasentinel_profiler/stats.py` (`build_column_profile`) and extend `ColumnProfile` in `connectors/base/models.py` if needed.
3. Surface in the API schema `AssetProfileOut.profile_json` is already free-form; update the UI `ProfileExplorer`/types (`apps/web/lib/api/types.ts`) to display it.
4. Add connector contract tests for the new metric.

## Adding an API endpoint

1. Application use case + permission check (and repository port method if new data access is needed).
2. Pydantic request/response schema in `apps/api/datasentinel_api/schemas.py`; route module in `apps/api/datasentinel_api/routes/v1/`; register in `main.py`.
3. Integration test with real PostgreSQL covering success, permission failure and tenant isolation where relevant.
4. Regenerate OpenAPI + TS client; add UI usage if user-facing.

## Benchmarks & load tests

`scripts/benchmark_profile.py` regenerates `docs/operations/benchmarks-results.json` and `.md`; update `docs/operations/benchmarks.md` narrative if numbers materially change. Record hardware/versions with any published claim. The benchmark also runs the optional Polars profiling engine on the generated Parquet file and `tests/contract/test_connectors.py` cross-checks Polars and DuckDB profile aggregates for parity.

`scripts/load_test.py` drives concurrent contract runs through the API and waits for worker completion; results are summarised in `docs/operations/load-test.md`. Run it against a seeded demo workspace, then reset/reseed if you need the canonical demo state.

`scripts/check_versions.py` validates that all workspace package manifests, `apps/web/package.json`, the OpenAPI snapshot and `CHANGELOG.md` agree on the root version, and checks a supplied `--tag vX.Y.Z` (used by the release workflow and tested by `tests/unit/test_release_metadata.py`).

## Security & release tooling

- `uv run python scripts/check_secrets.py` scans tracked files for private keys, cloud tokens, DataSentinel API keys and committed `.env` files (use `# pragma: allowlist secret` on a line only for an intentional fixture).
- `uv run python scripts/license_audit.py` flags GPL/AGPL dependencies.
- `uv run python scripts/generate_sbom.py --output docs/operations/sbom-python.json` writes a CycloneDX 1.5 SBOM for installed Python distributions.
- CI runs all three alongside `pip-audit` and `pnpm audit`; `.github/workflows/release.yml` builds/pushes images, scans them with Trivy, regenerates the SBOM and attaches it to the GitHub release on version tags. See [`docs/operations/release.md`](../operations/release.md).

## Release checklist

See [`docs/operations/release.md`](../operations/release.md) for the full release process and CI validation details.

- [ ] `CHANGELOG.md` updated with a `## [X.Y.Z] — YYYY-MM-DD` section; version bumped consistently in root `pyproject.toml`, workspace `apps/*/pyproject.toml` + `packages/**/pyproject.toml`, and `apps/web/package.json`; `uv lock` refreshed.
- [ ] `python scripts/check_versions.py --tag vX.Y.Z` passes.
- [ ] Full backend + frontend checks green (`format:check`, lint, typecheck, tests, build, Playwright E2E, security scans).
- [ ] OpenAPI snapshot + TS client regenerated (`uv run python scripts/export_openapi.py && pnpm --filter web generate:api`) and byte-stable.
- [ ] Alembic migrations reviewed; upgrade/downgrade round-trip tested on a fresh database and backup/restore verified.
- [ ] Docs updated (rule catalog, connectors, API, runbook, release notes).
- [ ] Commit, tag `vX.Y.Z` and push tag; confirm `CI` and `Release` workflows pass (images pushed to GHCR, Trivy scans green, SBOM attached to the GitHub Release).
