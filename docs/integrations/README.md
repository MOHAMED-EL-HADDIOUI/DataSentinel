# Orchestrator & lineage integrations

DataSentinel is designed to be triggered by the orchestrator that already runs your pipelines. The public SDK ships a small helper layer (`run_contract_checks`) that starts a validation run, waits for it to finish, and raises `ContractCheckFailedError` when checks fail — so a task fails and your orchestrator's retries/alerts take over.

| Integration | Package (workspace path) | Optional extra | Helper |
| --- | --- | --- | --- |
| Apache Airflow | `packages/integrations/airflow` (`datasentinel-integrations-airflow`) | `datasentinel-integrations-airflow[airflow]` | `run_contract_checks`, `run_contract_checks_from_connection`, `airflow_connection_config` |
| Dagster | `packages/integrations/dagster` (`datasentinel-integrations-dagster`) | `datasentinel-integrations-dagster[dagster]` | `run_asset_check`, `to_dagster_asset_check_result` |
| Prefect | `packages/integrations/prefect` (`datasentinel-integrations-prefect`) | `datasentinel-integrations-prefect[prefect]` | `run_contract_check`, `datasentinel_check_task` |
| dbt | `packages/integrations/dbt` (`datasentinel-integrations-dbt`) | — | `parse_manifest_lineage`, `parse_run_results`, `parse_test_results` |
| OpenLineage | `packages/integrations/openlineage` (`datasentinel-integrations-openlineage`) | — | OpenLineage `RunEvent` validation/normalization |

All framework packages import Airflow/Dagster/Prefect **lazily**, so they can be installed and tested without pulling heavy orchestration dependencies. The framework extra is only needed when the decorator/Hook wrappers are actually used.

## Common helper contract

`run_contract_checks(...)` accepts either:

- `base_url` + `api_key` (API key auth; recommended for CI/orchestrators), or
- `client=DataSentinelClient(...)` (reuse an existing client, cookies/CSRF also supported by the SDK), or
- for Airflow: `connection_id="datasentinel_default"`.

Select the contract by `contract_id`, or by `contract_name` (optionally scoped with `asset_name` to resolve ambiguity). It returns:

```json
{
  "ok": true,
  "passed": true,
  "contract_id": "…",
  "contract_name": "orders",
  "run_id": "…",
  "status": "SUCCEEDED",
  "summary": {"total": 12, "passed": 8, "failed": 4, "errors": 0, "skipped": 0},
  "error_code": null,
  "error_message": null,
  "results": ["…per-check results with observed/expected evidence…"]
}
```

- `ok` is `true` only when the run succeeded and `failed == 0` and `errors == 0`. A disabled contract or unknown asset raises `DataSentinelError` before a run is created.
- If `fail_on_check_failure=True` (default for Airflow/Prefect/generic) and checks failed, `ContractCheckFailedError` is raised with the same outcome in `exc.outcome`.
- `timeout_seconds` bounds the wait (default 300 s).
- Failed runs are durably recorded in DataSentinel, incidents are opened/updated and notifications sent by the worker regardless of the orchestrator outcome.

## Apache Airflow

```bash
pip install 'datasentinel-integrations-airflow[airflow]'
```

Create an Airflow Connection named `datasentinel_default`:

- Connection type: HTTP (or Generic), Schema `http`, Host `localhost`, Port `8000`.
- Password: a DataSentinel API key with `contracts:read` + `runs:create` + `runs:read` (for example an Engineer/Admin API key or a scoped key).
- Store the API key as the connection password (or `extra.api_key`) — never hard-code keys in DAG files.

```python
from airflow.providers.standard.operators.python import PythonOperator
from datasentinel_integrations_airflow import run_contract_checks_from_connection

orders_checks = PythonOperator(
    task_id="datasentinel_orders_checks",
    python_callable=run_contract_checks_from_connection,
    op_kwargs={
        "connection_id": "datasentinel_default",
        "contract_name": "orders",
        "asset_name": "orders.csv",
    },
    retries=1,
)
```

Full example: [`examples/integrations/airflow_datasentinel_dag.py`](../../examples/integrations/airflow_datasentinel_dag.py). A failing check raises `ContractCheckFailedError`, so the Airflow task fails and its normal retry/alerting behaviour applies.

## Dagster

```bash
pip install 'datasentinel-integrations-dagster[dagster]'
```

`run_asset_check` never raises on failing checks; it returns the outcome dict with `ok: false`, and `to_dagster_asset_check_result` converts it into a failed `AssetCheckResult` with metadata (`contract`, `run_id`, `status`, `failed_checks`, `errors`). Infrastructure errors (unknown contract, unreachable API) still raise.

```python
from dagster import AssetCheckResult, Definitions, asset, asset_check
from datasentinel_integrations_dagster import run_asset_check, to_dagster_asset_check_result


@asset
def orders() -> None: ...


@asset_check(asset=orders)
def orders_contract_check() -> AssetCheckResult:
    outcome = run_asset_check(
        contract_name="orders",
        asset_name="orders.csv",
        base_url=os.environ["DATASENTINEL_URL"],
        api_key=os.environ["DATASENTINEL_API_KEY"],
    )
    return to_dagster_asset_check_result(outcome)


defs = Definitions(assets=[orders], asset_checks=[orders_contract_check])
```

Full example: [`examples/integrations/dagster_definitions.py`](../../examples/integrations/dagster_definitions.py).

Verified against Dagster 1.13.35 on 2026-12-21: `materialize([orders, orders_contract_check])` executed the check against a live DataSentinel API and recorded a failed evaluation with `failed_checks=4` and typed metadata (`run_id`, `status`, `errors`).

## Prefect

```bash
pip install 'datasentinel-integrations-prefect[prefect]'
```

```python
from prefect import flow
from datasentinel_integrations_prefect import datasentinel_check_task

check_orders = datasentinel_check_task(name="orders-contract", retries=1)


@flow(name="nightly-warehouse")
def nightly() -> None:
    outcome = check_orders(
        base_url=os.environ["DATASENTINEL_URL"],
        api_key=os.environ["DATASENTINEL_API_KEY"],
        contract_name="orders",
        asset_name="orders.csv",
    )
    print(outcome["run_id"], outcome["summary"])
```

`run_contract_check(...)` raises `ContractCheckFailedError` on failed checks — fail the flow or use `fail_on_check_failure=False` to branch on `outcome["ok"]`. Full example: [`examples/integrations/prefect_flow.py`](../../examples/integrations/prefect_flow.py).

Verified against Prefect 3.9.8 on 2026-12-21: the example flow executed against a live API and finished Failed with `ContractCheckFailedError` for the intentionally failing demo orders contract, while a `datasentinel_check_task` wrapping the passing customers contract completed successfully.

## dbt test-result ingestion

`POST /api/v1/integrations/dbt/artifacts` (or the Integrations → dbt tab, or `datasentinel_integrations_dbt.parse_test_results(manifest, run_results)`) accepts `manifest.json` and optional `run_results.json`:

- Models, seeds, snapshots, sources and their `depends_on` edges become dataset nodes/edges under `dbt://<database>` (schema `dbt`).
- Every dbt **test** in `run_results` becomes a `CheckResult` with `rule_type="dbt_test"`, `check_key` = the dbt `unique_id` (hashed to ≤64 chars when longer), name from `test_metadata.name` (e.g. `not_null`), and `observed_json` containing `failures`, `attached_node`, `attached_dataset`, `column`, `raw_status` and execution time.
- Status mapping: `pass`/`success` → `PASSED`, `warn` → `PASSED` with severity `WARNING`, `fail`/`failure` → `FAILED`, `error` → `ERROR`, `skipped` → `SKIPPED`. The dbt test config `severity` (or `meta.severity`) maps to `INFO`/`WARNING`/`ERROR`/`CRITICAL`.
- Tests are stored on a completed `VALIDATION` run (`trigger_type=API`, `summary_json.source=dbt`, `params_json.artifact=run_results`). The run links to the first catalogued asset matched by `dbt`'s attached dataset name (`<schema>.<alias|name>`; for files the qualified name is the file name) if any; unmatched tests still produce results on the run but no incident.
- Failing tests on a matched asset open or update (deduplicated by fingerprint `asset + check_key`) an incident with `title="dbt test <name> failed on <asset>"`, attach an `OPENED`/`RECURRED` event, enqueue notification deliveries for enabled channels, and update asset health. Passing tests auto-resolve open incidents with an `AUTO_RESOLVED` event. Error tests set asset health to `WARNING` when no incident is open.
- Ingestion is idempotent in effect: repeated runs do not duplicate open incidents (they add recurrence events); the run history is append-only. Requires `lineage:write` (and `runs:create` when test results are present).

Example artifacts: [`examples/dbt/manifest.json`](../../examples/dbt/manifest.json) and [`examples/dbt/run_results.json`](../../examples/dbt/run_results.json). In the seeded demo workspace the sample's `model.demo.raw_orders` (`database=analytics, schema=analytics, name=orders`) resolves to the `analytics.orders` PostgreSQL asset; its failing `accepted_values` test opens a dbt incident there and the passing `not_null` test is stored as a check result on the ingested run. `scripts/seed_demo.py` ingests these sample artifacts (alongside a FULL profile for `orders.csv` and a SAMPLE profile for `events.parquet`).

## OpenLineage

`POST /api/v1/integrations/openlineage/events` accepts OpenLineage-shaped `RunEvent` JSON (`eventType: START|RUNNING|COMPLETE|FAIL|ABORT`, timezone-aware `eventTime`, `run.runId`, `job`, `inputs`, `outputs`) and upserts dataset nodes + edges under the producer namespace (e.g. `csv://files`, `duckdb://analytics`). Events require `lineage:write` and are rate-limited to 600/min per organization.
