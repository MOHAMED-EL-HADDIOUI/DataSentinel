# ADR-0008: Ingest dbt test results as first-class validation runs

- Status: Accepted
- Date: 2026-12-20
- Owners: Data Platform Engineer, Data Quality Engineer

## Context

v0.1.0 ingested dbt `manifest.json` for lineage and summarized `run_results.json` counts, but dbt test failures never appeared in DataSentinel evidence, incidents, notifications or asset health. Teams running dbt want a single quality timeline without duplicating checks in both dbt and DataSentinel contracts.

## Decision

- `packages/integrations/dbt/parser.py` adds `parse_manifest_tests(manifest)` and `parse_test_results(manifest, run_results)`:
  - Test nodes are detected by `resource_type == "test"` or `unique_id` prefix `test.`. Metadata comes from `test_metadata.name/kwargs` (column), `depends_on.nodes` (attached model/source) and `config.severity` / `meta.severity` (`warn` → `WARNING`; unknown → `ERROR`). The attached dataset is resolved from the upstream node identity to `<schema>.<alias|name>` (empty schema omitted), matching the qualified names used by the file and Postgres connectors (e.g. `analytics.orders`, `customers.csv`).
  - Run results map `pass`/`success` → `PASSED`, `warn` → `PASSED` (severity `WARNING`), `fail`/`failure` → `FAILED`, `error` → `ERROR`, `skipped` → `SKIPPED`. Results for model/seed executions are ignored; duplicate `unique_id`s are de-duplicated; `failures`, `execution_time` (ms) and sanitized `message` (truncated to 1000/2000 chars) are preserved.
- `LineageService.ingest_dbt` continues to upsert lineage nodes/edges, then — when run_results contain tests and the caller has `runs:create` (in addition to `lineage:write`) — calls `ingest_dbt_test_results`:
  - Creates a completed `VALIDATION` run (`status=SUCCEEDED`, `trigger_type=API`, `params_json.source=dbt`) linked to the first matched asset (preferring one with a failing test), with one `CheckResult` per dbt test (`rule_type="dbt_test"`, `check_key` = `unique_id` or a stable `dbt-<sha1[:24]>` when longer than 64 chars).
  - Resolves the attached dataset through `find_asset_by_qualified_name` (org-scoped). Matched **FAILED** tests open a new incident or add a `RECURRED` event to the unresolved incident with the same `incident_fingerprint(asset.id, check_key)`; enabled notification channels get `OPENED` delivery outbox rows. Matched **PASSED** tests auto-resolve the unresolved incident with an `AUTO_RESOLVED` event. Matched **ERROR** tests set asset health to `WARNING` when no incident is open. Asset health is recomputed from unresolved incident severities.
  - Tests whose parent model is not catalogued still persist as check results on the run (no incidents). `summary_json` records `source: "dbt"`, status counts, severity counts and failing check summaries.
  - The response adds `run_id` and `test_results` counts alongside the existing lineage counts.
- Persistence adds `Repository.save_ingested_validation_run(run, results)` which writes run + results without emitting a worker outbox event (results are already final).
- `examples/dbt/manifest.json` and `run_results.json` now include two tests on a model mapped to the catalogue asset `analytics.orders` (the demo PostgreSQL table), and the Integrations → dbt UI shows the ingested run link and counts instead of saying tests are skipped.

## Alternatives considered

- Creating DataSentinel rules per dbt test: rejected — dbt tests execute inside dbt/warehouse; orchestrating them from DataSentinel would duplicate execution and credentials.
- A separate `dbt_test_results` table: rejected — reusing `runs` + `check_results` gives the existing UI, incident, notification and metrics paths for free.
- Raising incidents for unmatched models: rejected — there is no asset to attach them to; results remain visible on the run and lineage nodes are still created.

## Consequences

- Each dbt artifact ingestion with tests creates one validation run row; repeated ingestion is append-only for runs while incidents are deduplicated/recurred and auto-resolved.
- dbt test names use dbt's `test_metadata.name` (e.g. `not_null`) with the column in observed evidence; the unique_id is retained in `observed_json.unique_id`.
- Rate limit: dbt ingest remains 60/min per organization.

## Validation

`tests/unit/test_integrations.py` (manifest test parsing, status/severity mapping, dataset resolution, long-id check key) and `tests/integration/test_lineage_api.py` (ingesting unmatched and matched tests, incident open/recur/explicit auto-resolve with health transitions and lineage nodes).
