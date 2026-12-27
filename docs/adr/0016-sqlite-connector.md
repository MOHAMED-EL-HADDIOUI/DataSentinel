# ADR-0016: SQLite connector using the standard library

- Status: Accepted
- Date: 2026-12-21
- Owners: Data Platform Engineer, Security Engineer

## Context

Local SQLite files are common for embedded apps, test fixtures and small departmental data. The connector wave after v0.1.0 needs a new source type that can be implemented and verified offline without extra services or heavy drivers, while preserving the read-only, allowed-roots and aggregate-only guarantees of the other connectors.

## Decision

- Add `SourceType.SQLITE` (`sqlite`) and a workspace package `datasentinel-connectors-sqlite` depending only on `connectors-base`, `domain` and `profiler` (stdlib `sqlite3` at runtime).
- Open files with URI `mode=ro` plus `PRAGMA query_only=ON`; resolve paths strictly inside `DATASENTINEL_ALLOWED_FILE_ROOTS` (same policy as DuckDB/files connectors). No secret is required.
- Discovery reads `sqlite_master` tables/views (excluding `sqlite_%`); schema reads `PRAGMA table_info` and categorizes declared types with the shared mapping.
- Add `SQLiteDialect` to connectors-base (`?` placeholders, `CAST AS DOUBLE`, `quantile_cont(value, q)`, `regexp(pattern, cast)`, `datetime()`/`date()`-based date parsing) and register aggregates/functions on each connection:
  - `stddev_samp` sample standard deviation (null below 2 values),
  - `quantile_cont` linear-interpolation quantiles (null when empty),
  - `regexp` using Python `re` (documented divergence from POSIX regex engines).
- Execution adapts shared SQL: `LEAST`/`GREATEST` → scalar `min`/`max`; profiler sampling `random() < p` → `(abs(random()) % 1000000) < p*1000000`. Disable SQLite's double-quoted-string fallback (`SQLITE_DBCONFIG_DQS_DML/DDL` via `setconfig` when available) so unknown identifiers error as `query_failed` instead of silently comparing string literals — verified by contract test.
- Query timeouts use a progress-handler deadline that interrupts execution (`check_timeout`); all statements are serialized on one locked connection.
- Factory wiring (`DefaultConnectorProvider`), workspace membership, Dockerfile pyproject cache copies and the web source form (SQLite type/label/path field) are updated.

## Alternatives considered

- SQLAlchemy-generic connector: rejected for now — dialect quirks (quantiles, sampling, DQS) are easier to control explicitly, and stdlib keeps installs light.
- DuckDB reading SQLite files: rejected — DuckDB's SQLite extension is not bundled and would add downloads/native surface; direct `sqlite3` matches the file's own semantics.

## Consequences

- SQLite sources support the full allowlisted rule set (including drift/referential/date rules) and FULL/SAMPLE profiling.
- Regex semantics follow Python `re`, documented in connector notes/docs (same caveat class as DuckDB's regex engine).
- `date_parseable` timestamp accepts date-only strings (midnight), consistent with PostgreSQL `timestamp` input validation.

## Validation

`tests/contract/test_connectors.py::test_sqlite_connector_discovery_profile_and_checks` (discovery/types, FULL+SAMPLE profiles with stddev/quantiles/histogram, not-null/unique/date/referential/drift/regex checks, missing-column `query_failed`, missing-reference handling, path confinement) and `tests/integration/test_sqlite_connector.py` (API source creation/test, discovery, profile run, contract run with incidents).
