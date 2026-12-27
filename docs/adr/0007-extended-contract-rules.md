# ADR-0007: Extended contract rules — date parseability, referential integrity and distribution drift

- Status: Accepted
- Date: 2026-12-20
- Owners: Data Platform Engineer, Data Quality Engineer, Security Engineer

## Context

The v0.1.0 engine covered schema, completeness, uniqueness, validity, range, volume, freshness, anomaly and restricted predicate rules, but three rules named in the product specification were still gaps: date/datetime parseability, cross-asset referential integrity and distribution drift. PSI and Jensen–Shannon divergence existed only as library functions. Adding them must preserve the safety and privacy guarantees of ADR-0003 and ADR-0004: allowlisted SQL, bound values, quoted identifiers, aggregates only leaving the source, explainable results and stable baselines.

## Decision

- **`date_parseable`** is an aggregate rule compiled in `connectors/base/rule_sql.py` via new `SqlDialect.date_parse_expr`:
  - PostgreSQL: `pg_input_is_valid(col::text, %s)` with a bound `'date'` or `'timestamp'` type literal — invalid text returns false rather than raising a cast error.
  - DuckDB/files: `TRY_CAST(CAST(col AS TEXT) AS DATE|TIMESTAMP) IS NOT NULL`.
  - Fields: `column`, `target` (`date`|`timestamp`, default `timestamp`), `allow_null` (default `false`, consistent with validity rules). Observed includes `non_parseable_count`, `null_count` and `invalid_count`.
- **`referential_integrity`** compiles to a single aggregate `LEFT JOIN` against `(SELECT DISTINCT ref_col FROM <referenced asset> WHERE ref_col IS NOT NULL)` and counts orphan + NULL values; no keys leave the source. The contract stores the referenced asset's qualified name; the **worker** resolves it through a new repository port method `find_asset_by_qualified_name(organization_id, qualified_name, data_source_id=...)` so SQL concatenation only ever uses catalogue-resolved assets in the same data source. Missing asset → `ERROR reference_not_found`; asset only in another source → `ERROR reference_cross_source`. Connectors expose `from_clause_for(qualified_name)` for the referenced table/file (file connectors confine it to allowed roots and reject traversal).
- **`distribution_drift`** splits collection from judgement:
  1. The connector runs an aggregate stats query, chooses bin bounds (contract `min`/`max` → worker-injected `baseline_bounds` from the last stable histogram → current data range) and a bucketed `COUNT(*)` query with bound `lo`/`width`. It returns an intermediate PASSED outcome carrying the histogram.
  2. The worker (`RunExecutor._evaluate_drift` + pure `engine/drift.py`) compares the histogram with the most recent valid histogram observation for `histogram:<column>` using PSI (`method: psi`, default threshold 0.2) or base-2 Jensen–Shannon (`method: js`, default threshold 0.1), stores every observation, and persists a `distribution_drift` baseline snapshot.
  - The first observation is a warm-up: PASSED with `warmup: true` and no incident. Drift-flagged observations are **excluded from future baselines** so a persistent shift keeps failing until data recovers; a recovered observation compares against the last stable baseline and auto-resolves the incident. Baseline bounds lock bin edges after the first observation so an edge shift cannot hide by re-binning.
  - Non-numeric columns / invalid bounds return `ERROR invalid_comparison`.
- **Offline CLI**: drift rules are `SKIPPED` like anomaly rules (they require persisted baseline history); referential integrity runs locally when the referenced file is reachable under the local roots.
- Validation remains strict: `CheckSpec` gains `target`, `method`, `threshold`, `bins`, `references_asset`, `references_column` with per-rule allowed/required fields and validators (`min < max` when both bounds are set, thresholds 0 < t ≤ 10, bins 2–50).

## Alternatives considered

- Parse dates in Python by fetching values: rejected — raw values would leave the source and break the privacy model.
- Cross-source referential joins in the worker: rejected for v1 — requires credentials/network for two sources in one query and blurs the source boundary; result is an explicit ERROR instead.
- Comparing arbitrary quantile sketches: rejected — explicit histogram buckets are simpler to explain, persist and compute consistently across PostgreSQL and DuckDB.
- Letting drift update its baseline on every run (including drifting runs): rejected — a gradual shift would be normalized away and never alert.

## Consequences

- Three new rule types complete the specification (22 total). Connector capabilities include them via `SUPPORTED_RULES`.
- Changing `method`/`threshold`/`bins` on an existing drift check keeps comparing against the stored histogram until a stable baseline is re-established; documented in the rule catalog.
- `baseline_models` gains a `strategy: distribution_drift` snapshot alongside anomaly baselines; `metric_observations` stores histograms under `histogram:<column>`.
- Worker referential checks require the referenced asset to be discovered in the same source; cross-source references fail clearly.

## Validation

`tests/unit/test_extended_rules.py` (contract parsing, SQL compilation, drift evaluation/warm-up/thresholds), `tests/unit/test_rule_sql.py`, `tests/contract/test_connectors.py::test_extended_rules_files_connector` + live PostgreSQL assertions, and `tests/integration/test_extended_rules.py` (date/referential pass/fail/cross-source/not-found and drift warm-up → no drift → shift → incident → recovery/auto-resolve).
