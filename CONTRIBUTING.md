# Contributing to DataSentinel

Thanks for helping build an open, reliable data-quality control plane.

## Development setup

```bash
uv sync --all-packages
pnpm install --frozen-lockfile
cp .env.example .env   # set a Fernet key + session secret for anything beyond local demo use
docker compose up -d postgres valkey
uv run alembic upgrade head
uv run python examples/generate_sample_data.py
uv run python scripts/load_demo_postgres.py
```

Run API, worker, beat and web with `make api`, `make worker`, `make beat`, `make web` (or `scripts/dev-services.sh start all` and `scripts/web-services.sh restart --build`).

## Pull request checklist

- [ ] Focused change with tests covering normal and failure paths.
- [ ] `uv run ruff format . && uv run ruff check .` passes.
- [ ] `uv run pyright` passes.
- [ ] `uv run pytest -q` passes (PostgreSQL running locally).
- [ ] For frontend changes: `pnpm --filter web lint`, `typecheck`, `test`, `build` pass; E2E updated when critical flows change.
- [ ] OpenAPI snapshot + generated TypeScript client regenerated if API schemas changed (`make generate-api`).
- [ ] New Alembic migration reviewed for upgrade + downgrade and applied from an empty database.
- [ ] Docs updated (rule catalog, connector guide, ADR for architectural decisions).
- [ ] No secrets, customer data, generated build artefacts or `.env` files committed.

## Design principles

- Keep domain logic pure; adapters implement ports.
- Fail safely and explicitly: prefer a validation error with line/field details over silently ignoring configuration.
- Store aggregates, not raw data. Never log credentials or raw rows.
- Make asynchronous work idempotent and durable.
- Explain every check result and incident with observed and expected evidence.

## Adding a contract rule

1. Describe the rule in `packages/contracts/datasentinel_contracts/models.py` (`RuleType`, `RULE_FIELDS`, `REQUIRED_FIELDS`, validators).
2. Implement SQL compilation/evaluation in `packages/connectors/base/datasentinel_connectors_base/rule_sql.py` (or schema evaluation).
3. Document it in `docs/contracts/rules.md` and add example usage if it belongs to the demo set.
4. Add unit tests (parser, SQL evaluation) and connector conformance tests; update `tests/unit/test_engine.py` if parameters change.

## Adding a connector

Implement `DataConnector` from `packages/connectors/base/datasentinel_connectors_base/protocol.py`, declare honest capabilities (`profile_strategies`, `check_rules`), add it to `packages/connectors/factory`, and add conformance tests mirroring `tests/contract/test_connectors.py`. Capabilities you do not implement must not be advertised.

## Commit & PR style

Use small, reviewable commits. Describe behaviour changes, risks and test evidence in the PR body. By contributing you agree your work is licensed under Apache-2.0 and you follow the Code of Conduct.
