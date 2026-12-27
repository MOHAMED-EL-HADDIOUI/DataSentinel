# ADR-0019: INCREMENTAL profiling strategy with per-column watermarks

- Status: Accepted
- Date: 2026-12-21
- Owners: Data Platform Engineer, Backend/API Engineer

## Context

FULL profiling re-aggregates the whole table on every run; SAMPLE is approximate. Append-mostly tables (events, orders) mostly need profiles of *new* rows. v0.1.x declared `INCREMENTAL` unsupported (API rejected it) rather than pretending. This ADR replaces that gap with an honest watermark design.

## Decision

- `ProfileOptions.strategy` gains `INCREMENTAL` (FULL/SAMPLE unchanged), plus `incremental_column` (required for INCREMENTAL) and worker-injected `incremental_since`. `TableProfile` records `incremental_column` and `incremental_watermark`.
- Semantics (identical on every connector, since all run through `run_profile_pipeline`):
  - The **worker** looks up the most recent prior INCREMENTAL profile for the same asset + column (within the last 20 profiles) and injects its watermark as `incremental_since`. No prior watermark → the run covers all rows and initializes the watermark.
  - The pipeline wraps the source as `SELECT * FROM <src> WHERE <typed predicate>` with a **typed** comparison (`CAST(col AS TIMESTAMP/DATE) > CAST(? AS …)` on PostgreSQL/DuckDB, `datetime()/date()` on SQLite, `CAST(col AS DOUBLE)` for numerics) using a strictly validated literal (finite number, or ISO-8601 date/timestamp normalized to UTC). Text comparison is never used, so `T` vs space separators cannot skew membership.
  - Aggregates therefore cover **only the new window** (`row_count` is window-scoped) with `is_exact=true` for that window, and a note in `profile_json.notes` states this explicitly.
  - After aggregating, the watermark advances to `MAX(incremental_column)` over the full source. Rows arriving later with older values are deliberately excluded from future windows (documented in the note) — INCREMENTAL assumes a monotonic append-mostly column.
- API validation (`AssetService.start_profile_run`): INCREMENTAL requires `incremental_column`, which must exist in the asset's latest schema snapshot and be numeric/date/timestamp, else `422`. The route converts options-validation errors to `422` instead of `500`.
- UI: the profile-run dialog gains the INCREMENTAL strategy with a required column field.

## Alternatives considered

- Bound-parameter watermarks: rejected — the shared pipeline's aggregate queries take no source-level parameters; validated typed literals (finite floats / re-serialized ISO timestamps with `''` escaping) achieve the same safety.
- Tracking watermarks in a dedicated table: rejected — the latest profile's `profile_json` already stores column + watermark durably; a table can be added later if query patterns need it.
- Hash/content-based change detection: rejected — opaque, expensive, and not monotonic.

## Consequences

- INCREMENTAL profiles are window-scoped and must not be compared to FULL row counts without reading `incremental_watermark`/notes; the UI labels the strategy and notes carry the explanation.
- Changing `incremental_column` starts a fresh watermark history for that column (all rows on first run for the new column).
- Baselines/anomaly checks are unaffected (they use their own metric observations).

## Validation

Contract test (`tests/contract/test_connectors.py::test_files_incremental_profiling_window_and_watermark`: initial full window, appended-rows window excluding a late older row, empty window, invalid-column rejection, options validation) and `tests/integration/test_incremental_profiling.py` (422s for missing/bogus/text columns, worker watermark injection across runs, FULL still covers all rows).
