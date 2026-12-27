# Data contract reference & rule catalog

Contracts are strict, versioned YAML (preferred) or JSON documents. The API stores a canonical JSON representation; the CLI and editor present clean YAML. Editing a contract creates a new immutable version (v1 → v2 …); every run records the exact version it executed.

## Document structure

| Field | Required | Notes |
| --- | --- | --- |
| `version` | yes | Must be `1`. |
| `asset.source` | yes | Registered source name (e.g. `files`, `warehouse`). Must match the selected asset’s source. |
| `asset.name` | yes | Qualified asset name (`orders.csv`, `analytics.orders`, `main.daily_revenue`). Must match the selected asset. |
| `asset.owner`, `asset.tags`, `asset.description` | no | Copied onto the asset metadata when the contract is created/updated. Assets can also be curated directly via `PATCH /api/v1/assets/{asset_id}` (ADR-0022); contract saves overwrite only fields they specify. |
| `schedule.mode` | no | `orchestrator` (default; triggered externally via API/CLI/CI) or `datasentinel` (in-process cron via Celery Beat). |
| `schedule.cron` | when mode=`datasentinel` | Standard 5-field cron expression. Validated at parse time. |
| `schedule.timezone` | no | IANA timezone, default `UTC`. |
| `checks[]` | yes | 1–500 checks. |

### Common check fields

| Field | Default | Notes |
| --- | --- | --- |
| `id` | required | `^[a-z0-9][a-z0-9_-]{1,63}$`, unique across the contract. Used as the stable check key in results, incidents and fingerprints. |
| `type` | required | One of the rule types below. |
| `name` | `id` | Human-readable display name. |
| `description`, `remediation` | — | Shown in UI/incident context. |
| `severity` | `error` | `info`, `warning`, `error` or `critical` (case-insensitive). Drives incident severity and asset health (info/warning → WARNING; error/critical → CRITICAL). |
| `enabled` | `true` | Disabled checks stay in the version but are skipped at runtime. |
| `owner` | — | Free-form ownership hint. |
| `timeout_seconds` | `30` | Per-check timeout (0 < t ≤ 300). Applied as query timeout at the source. |

Validation is strict: unknown top-level fields, unsupported fields for a rule type, duplicate YAML keys, unknown rule types, duplicate check ids and invalid severities are rejected with `path` + `message` + YAML `line`/`column`. Unknown enum values or missing required fields never fall back silently.

### Example

```yaml
version: 1
asset:
  source: files
  name: orders.csv
  owner: data-platform
  tags: [finance, critical]
schedule:
  mode: orchestrator
checks:
  - id: orders-id-not-null
    type: not_null
    column: order_id
    severity: critical
    remediation: Reject rows without an order_id at ingestion.
  - id: orders-id-unique
    type: unique
    columns: [order_id]
    severity: critical
  - id: orders-status-valid
    type: accepted_values
    column: status
    values: [pending, paid, shipped, delivered, cancelled]
    severity: error
  - id: orders-volume-anomaly
    type: row_count_anomaly
    baseline:
      strategy: rolling_median_mad
      lookback_runs: 14
      min_history: 4
      sensitivity: 3.5
    severity: warning
```

## Result semantics

- `PASSED`: rule satisfied. `FAILED`: rule violated. `ERROR`: check could not be evaluated (e.g. missing column, invalid comparison, timeout at source) and is reported with a sanitized `error_code` + message; it never retries the whole run but sets asset health to WARNING if no incidents are open. `SKIPPED`: used by offline CLI execution for anomaly checks without server history.
- Every result stores `observed_json` (aggregates only), `expected_json`, `message`, `duration_ms` and optional `error_code`.
- A failed check opens an incident (or updates an existing unresolved incident for the same asset + check). A passing run auto-resolves an unresolved incident with an `AUTO_RESOLVED` event.
- `NULL` handling is explicit per rule:
  - `not_null`, `unique`, `duplicate_rows`, `min_value`, `max_value`, `range`, `row_count`, `freshness`, `sql_predicate`: operate on SQL semantics documented below.
  - `accepted_values`, `regex`, `string_length`, `date_parseable`, `referential_integrity`: NULL is **invalid** unless `allow_null: true` (default `false`).
  - `min_value` / `max_value` / `range` with zero non-null values fail with “no non-null values to validate”.
  - `distribution_drift` ignores NULLs when building the histogram (it reports `null_count` in `observed`); if a column loses all non-null values compared with the baseline it is flagged as drift.

## Schema rules

### `column_exists`
- Fields: `column` (required).
- Passes when the live schema contains the column. `observed`: `{column, exists, column_count}`.

### `column_type`
- Fields: `column`, `types` (required, non-empty list of categories: `string`, `integer`, `float`, `decimal`, `boolean`, `date`, `timestamp`, `json`, `other`).
- Passes when the column’s portable type category is in `types`. Raw `data_type` and `type_category` are recorded as evidence. Category mapping: `categorize_type` in `connectors/base/models.py` (e.g. `numeric(10,2)` → `decimal`, `character varying` → `string`, `timestamp with time zone` → `timestamp`).

### `column_set`
- Fields: `mode: allowlist | denylist`, `columns` (non-empty list).
- Allowlist: any observed column not listed fails; `observed.unexpected_columns` lists them. Denylist: any listed column present in the schema fails.

### `column_nullability`
- Fields: `column`, `nullable` (boolean).
- Compares the schema’s `is_nullable` flag with the expectation.

## Completeness rules

### `not_null`
- Fields: `column`.
- SQL: `COUNT(*)` and `COUNT(column)`; fails when `COUNT(*) - COUNT(column) > 0`. `observed`: row count, non-null count, null count.

### `null_percentage`
- Fields: `column`, `max_percentage` (0–100).
- Fails when `null_count / row_count * 100 > max_percentage`. Empty table → 0% (passes).

## Uniqueness rules

### `unique`
- Fields: `columns` (1+ columns).
- SQL groups by the listed columns and counts groups with `COUNT(*) > 1`. Fails when any duplicate group exists. NULLs group together (SQL `GROUP BY` semantics); combine with `not_null` when NULLs must be rejected.
- Equality follows the source column collation: MySQL's default case-insensitive collation treats `A` and `a` as equal (matching its unique-index semantics), while PostgreSQL/DuckDB/SQLite are case-sensitive. Use a binary/case-sensitive column collation in MySQL when case matters.
- `observed`: row_count, duplicate_groups, duplicate_rows (excess rows: `SUM(group_count - 1)`), rows_in_duplicate_groups, duplicate_percentage.

### `duplicate_rows`
- Fields: `columns`, optional `max_count` (default `0`), optional `max_percentage`.
- Same query as `unique`; fails when `duplicate_rows > max_count` or duplicate percentage exceeds `max_percentage`.

## Validity rules

### `min_value`
- Fields: `column`, `min` (number). Fails when the column minimum is below `min` or when there are no non-null values.

### `max_value`
- Fields: `column`, `max` (number). Fails when the column maximum exceeds `max` or when there are no non-null values.

### `range`
- Fields: `column`, optional `min`, optional `max` (at least one), `min_inclusive` (default `true`), `max_inclusive` (default `true`).

### `accepted_values`
- Fields: `column`, `values` (non-empty list of strings/numbers/booleans), `allow_null` (default `false`).
- Out-of-set and (unless allowed) NULL values are counted as invalid. Values are bound parameters. Comparisons follow the source column collation (MySQL default collations compare `A`/`a` or `PAID`/`paid` as equal).

### `regex`
- Fields: `column`, `pattern` (validated at parse time, max 512 chars), `allow_null` (default `false`).
- PostgreSQL: `CAST(col AS TEXT) ~ pattern`; DuckDB: `regexp_matches(CAST(col AS TEXT), pattern)`; MySQL: `REGEXP_LIKE(CAST(col AS CHAR), pattern, 'c')` (case-sensitive, so `^[A-Z]+$` rejects lowercase values even under a case-insensitive column collation). Note the regex engine otherwise follows the database (POSIX-style in PostgreSQL). Non-null values that do not match (plus NULLs unless allowed) are invalid.

### `string_length`
- Fields: `column`, optional `min_length`, optional `max_length` (at least one), `allow_null` (default `false`).
- Length is computed on `CAST(col AS TEXT)`. Reports observed min/max length, below-min and above-max counts.

### `date_parseable`
- Fields: `column`, `target` (`date` or `timestamp`, default `timestamp`), `allow_null` (default `false`).
- Checks that every non-null value casts cleanly to the target type.
  - PostgreSQL: `pg_input_is_valid(col::text, 'date' | 'timestamp')` (invalid text returns false instead of raising).
  - DuckDB / files: `TRY_CAST(CAST(col AS TEXT) AS DATE | TIMESTAMP) IS NOT NULL`.
  - MySQL: strict anchored ISO `REGEXP_LIKE(..., 'c')` plus `CAST(... AS DATE | DATETIME) IS NOT NULL`, rejecting trailing characters (`2024-01-01abc`), nonexistent dates (`2024-02-31`) and zero dates (`0000-00-00`).
- `observed`: `column`, `target`, `row_count`, `non_null_count`, `null_count`, `parseable_count`, `non_parseable_count`, `invalid_count`. `invalid_count = non_parseable_count + (allow_null ? 0 : null_count)`.
- PostgreSQL `timestamp` accepts date-only strings, and `date` rejects values with a time component; choose `target` to match the source format (e.g. ISO strings written to a text column). Use `allow_null: true` for nullable columns.

### `sql_predicate`
- Fields: `predicate` (restricted boolean SQL expression, max 2000 chars).
- Allowed grammar: identifiers (unquoted or `"quoted"`), numbers, single-quoted strings, comparisons, arithmetic, `||`, parentheses, `AND OR NOT`, `IS [NOT] NULL`, `IN (...)`, `BETWEEN … AND …`, `LIKE`/`ILIKE`, `CASE WHEN … THEN … ELSE … END`, `CAST(... AS <type>)`, `TRUE/FALSE/NULL`, date/timestamp/interval literals.
- Rejected: statements, `;`, comments (`--`, `/* */`), subqueries/SELECT, DML/DDL keywords, function calls, unbalanced parentheses, empty `()`. Identifiers use the database’s native case rules (quote mixed-case names).
- Evaluation counts rows where the predicate is true; every non-true row (false or NULL) is invalid. Remediation should accompany non-trivial predicates.

## Referential integrity

### `referential_integrity`
- Fields: `column` (child column), `references_asset` (qualified name of the parent asset), `references_column` (parent key column), `allow_null` (default `false`).
- Evaluated at the source with a single aggregate query — only counts leave the source:

  ```sql
  SELECT COUNT(*), COUNT(child.col), COUNT(*) - COUNT(child.col),
         SUM(CASE WHEN child.col IS NOT NULL AND ref.col IS NULL THEN 1 ELSE 0 END)
  FROM <asset> AS child
  LEFT JOIN (SELECT DISTINCT ref_col FROM <referenced asset> WHERE ref_col IS NOT NULL) AS ref
    ON ref.ref_col = child.col
  ```

- The worker resolves `references_asset` **inside the same data source** as the asset being checked. It requires `runs:create` + the normal validation permissions and reads the referenced asset's latest catalogue record.
- Missing referenced asset → result `ERROR` with `error_code: reference_not_found`. Referenced asset exists in a different data source → result `ERROR` with `error_code: reference_cross_source` (cross-source joins are intentionally not executed in the worker).
- Both identifiers are quoted; `references_asset` is looked up from the catalogue (never interpolated as raw SQL). Local file connectors resolve it relative to the source's allowed roots and reject path escapes.
- `observed`: `column`, `references_asset`, `references_column`, `row_count`, `non_null_count`, `null_count`, `orphan_count`, `invalid_count` where `invalid_count = orphan_count + (allow_null ? 0 : null_count)`.

## Volume & freshness

### `row_count`
- Fields: optional `min_rows`, optional `max_rows` (at least one).

### `freshness`
- Fields: `column`, `max_delay` (duration: positive integer + `s|m|h|d|w`, e.g. `30m`, `2h`, `7d`), `allow_future` (default `true`).
- Fails if the column has no non-null timestamps or `now_utc - max(column) > max_delay`. Naive timestamps are treated as UTC; `date` columns are compared at 00:00 UTC. With `allow_future: false`, timestamps ahead of the server clock fail.
- Observed: max_value ISO timestamp, delay_seconds, is_future.

## Anomaly rules

Anomaly checks run their metric query, store a `metric_observations` row, then compare the value with prior **valid** observations for the same asset + metric (invalid/error runs excluded). See ADR-0004 for the full math.

### Baseline object (shared)

| Field | Default | Description |
| --- | --- | --- |
| `strategy` | `rolling_median_mad` | `rolling_median_mad` or `iqr`. |
| `lookback_runs` | `28` | Window size (2–365) of prior valid observations. |
| `min_history` | `12` | Warm-up threshold (2–365). While fewer valid observations exist the check passes with `warmup: true` and `warmup_remaining`. |
| `sensitivity` | `3.5` | Score threshold (0 < s ≤ 50). |
| `seasonality` | `none` | `hour_of_day`, `day_of_week` or `hour_of_week`; compares against matching buckets when at least `min_history` bucket observations exist, otherwise falls back to the full window. |
| `absolute_min`, `absolute_max` | — | Optional hard bounds that fail the check regardless of statistical score. |

### `row_count_anomaly`
- Fields: `baseline` (required). Metric key: `row_count`.
- Warm-up → PASSED with `warmup: true`; anomaly → FAILED (`is_anomaly: true`, `direction`, `score`, `baseline`, `bounds_lower/upper`, `method`, `baseline_version`, `window_size`, explanation).
- Constant history → `method: constant_baseline`; any change from the constant median is an anomaly (`score_infinite: true`).

### `null_rate_anomaly`
- Fields: `column`, `baseline` (required). Metric key: `null_rate:<column>`; value is NULL percentage 0–100 (0 for empty tables).

## Distribution drift

### `distribution_drift`
- Fields: `column` (numeric), `method` (`psi` or `js`, default `psi`), `threshold` (default `0.2` for PSI, `0.1` for JS; allowed 0 < t ≤ 10), `bins` (2–50, default `10`), optional `min` and `max` (both or neither) to lock the histogram range.
- How it works:
  1. The **connector** collects a histogram: first an aggregate stats row (`row_count`, `non_null_count`, `min_value`, `max_value`), then a bucketed `COUNT(*)` query using `FLOOR((value - lo) / width)` clamped to the first/last bucket. Bin bounds are chosen in this order: explicit contract `min`/`max` → the previous baseline's stored `lo`/`hi` (injected by the worker) → the current data range on the very first run. No raw values leave the source.
  2. The **worker** evaluates drift against the most recent valid, non-drifting histogram observation (`metric_observations` key `histogram:<column>`, strategy `distribution_drift` in `baseline_models`). It computes **PSI** (population stability index) and **Jensen–Shannon divergence**; both are stored in `observed`, and `divergence` is the value compared with `threshold` for the selected `method`.
  3. Every observation is stored. Observations flagged as drift are not used as future baselines, so a persistent shift keeps failing until the data recovers (or the contract changes); a recovered distribution is compared with the last stable baseline and auto-resolves incidents.
- First run on a column with no baseline history is a **warm-up**: result `PASSED` with `observed.warmup: true`, `is_drift: false`, `psi: null`, and the histogram is stored as the baseline. Warm-up passes even if the histogram would look unusual — it is the reference.
- Subsequent runs: `observed.warmup: false`, `is_drift`, `psi`, `jensen_shannon`, `divergence`, `baseline_counts`, `baseline_lo`, `baseline_hi`, `baseline_bins`, `baseline_observed_at`, `explanation` and current histogram fields (`lo`, `hi`, `bins`, `counts`, `non_null_count`, `null_count`). `FAILED` when `divergence > threshold` (or no non-null values remain).
- If the column is non-numeric or the contract `min`/`max` cannot be converted to numbers, the result is `ERROR` (`invalid_comparison`).
- Note: the `histogram:<column>` baseline key is shared per asset/column; changing contract parameters (bins, method, threshold, explicit bounds) keeps comparing against the existing stored histogram until a new stable baseline is established. Use a new column/asset when you intentionally want to reset the baseline.

## Offline CLI execution

`datasentinel check <file> --offline --source-type csv|parquet|jsonl|duckdb|sqlite --source-path <path>` executes deterministic rules locally without a server (for SQLite the contract asset name must match the table or view in the database file). Anomaly checks and `distribution_drift` are reported `SKIPPED` with an explanation because they require the server's persisted metric/baseline history. `referential_integrity` executes locally against the referenced file when it is reachable from the local source path/roots (same constraints as the server connector).

## Limits

- `distribution_drift` compares histograms with equal bin layout; it locks subsequent bins to the baseline bounds so shifts at the edges are visible rather than re-binned away.
- Cross-source referential integrity is rejected (`reference_cross_source`) rather than executed across connections.
