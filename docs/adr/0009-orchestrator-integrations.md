# ADR-0009: Orchestrator integrations as thin SDK wrappers

- Status: Accepted
- Date: 2026-12-20
- Owners: Data Platform Engineer

## Context

Airflow, Dagster and Prefect are the most common pipeline orchestrators around warehouses and files. Teams need a reliable "run these contract checks and fail the task if they fail" primitive without DataSentinel taking on orchestration framework dependencies in its core packages, and without duplicating run/poll/error logic per framework.

## Decision

- Add a framework-agnostic helper to the SDK (`datasentinel.contracts_helpers`):
  - `resolve_contract(client, contract_id | contract_name + asset_name)` resolves a unique active contract by id/name.
  - `execute_contract_checks` starts a run, waits with timeout/polling, fetches check results and computes `ok = run.status == "SUCCEEDED" and failed == 0 and errors == 0`.
  - `run_contract_checks(...)` returns an outcome dict and raises `ContractCheckFailedError` (with `.outcome`) when `fail_on_check_failure=True`. Both are exported from `datasentinel` (`ContractCheckFailedError`, `run_contract_checks`).
- Add three workspace packages under `packages/integrations/`:
  - `datasentinel-integrations-airflow`: `airflow_connection_config(connection_id)` reads URL/API key from an Airflow Connection (API key stored as password or `extra.api_key`); `run_contract_checks`/`run_contract_checks_from_connection` wrap the SDK helper. Use from `PythonOperator`/`@task`.
  - `datasentinel-integrations-dagster`: `run_asset_check` returns the outcome without raising on failed checks; `to_dagster_asset_check_result` (lazy `dagster` import) converts it to `AssetCheckResult(passed=..., metadata=...)`.
  - `datasentinel-integrations-prefect`: `run_contract_check` and `datasentinel_check_task` (lazy `prefect` import) wrap the helper as a `@task`.
- Framework imports are **lazy** and each package declares the framework under an optional extra (`[airflow]`, `[dagster]`, `[prefect]`). The default workspace install pulls only `datasentinel-sdk`, so unit tests, CI and DAG/flow syntax checks run without Airflow/Dagster/Prefect installed. Calling framework-dependent helpers without the extra raises a clear `DataSentinelError`.
- Examples live in `examples/integrations/` (`airflow_datasentinel_dag.py`, `dagster_definitions.py`, `prefect_flow.py`) and documentation in `docs/integrations/README.md`.

## Alternatives considered

- Official provider plugins registered on PyPI with framework dependencies: deferred until publication/versioning policy exists; the workspace packages can be published as-is later.
- Webhook/push from DataSentinel back into orchestrators: adds inbound endpoints and credentials; pull-from-orchestrator matches existing API-key and RBAC controls.
- Putting framework code into the core SDK: rejected — violates dependency boundaries and bloats installs.

## Consequences

- Root `pyproject.toml` workspace members include the three packages and `uv.lock` resolves them (with no framework runtime dependencies).
- Failing checks raise in Airflow/Prefect (task fails) and return `passed=False` in Dagster asset checks; both paths surface the DataSentinel `run_id` for deep-linking.
- All API-key permission checks remain server-side; the helpers only require `contracts:read`, `runs:create`, `runs:read`.

## Validation

`tests/unit/test_integrations_frameworks.py`: resolution by id/name/asset, ambiguity/missing/disabled errors, success/failure/timeout outcome construction, exception payload, Airflow/Dagster/Prefect wrapper behavior and graceful missing-extra errors. Examples are syntax-checked by Ruff. Additionally, the Dagster example was executed against Dagster 1.13.35 via `materialize()` against a live API on 2026-12-21: the asset check evaluated as failed with `failed_checks=4` and correctly typed metadata. The Prefect example and `datasentinel_check_task` wrapper were additionally executed against Prefect 3.9.8 on 2026-12-21 (failing orders flow → `ContractCheckFailedError`; passing customers task → success outcome). The Airflow wrapper remains unit-verified only (its wheel + dependency tree do not fit the constrained build sandbox); it is a thin pass-through over the same SDK helper.
