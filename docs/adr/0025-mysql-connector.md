# ADR-0025: MySQL source connector via read-only PyMySQL sessions and server-side quantiles

- Status: Accepted
- Date: 2026-12-24
- Owners: Data Platform Engineer, Security Engineer

## Context

MySQL is the most requested operational database source after PostgreSQL. The connector wave needs a first-class `mysql` source with the same guarantees as PostgreSQL: SQL pushdown with aggregates-only egress, encrypted password secret, SSRF-safe connection pinning, forced read-only sessions, per-query timeouts, honest rule/profile capabilities and no raw-row persistence.

MySQL differs from PostgreSQL in several ways that affect the implementation: identifiers use backticks, there is no `PERCENTILE_CONT` aggregate, `CAST` targets are `CHAR`/`DOUBLE`/`DATETIME` rather than `TEXT`/`DOUBLE PRECISION`, sampling uses `RAND()`, reference assets belong to a configured database (schema), and a read-only transaction started with `START TRANSACTION READ ONLY` alone does not block DDL after a prior read in the transaction.

## Decision

- Add `SourceType.MYSQL` (`mysql`) and workspace package `datasentinel-connectors-mysql` depending on connectors-base, domain, profiler and pure-Python `pymysql[rsa]>=1.2,<2` (the `rsa` extra declares `cryptography` for `caching_sha2_password` authentication over non-TLS connections). No metadata persistence layer owns MySQL driver code.
- Configuration (`config_safe_json`): `host`, `port` (3306), `database`, `user`, `sslmode` (`disable|prefer|require|verify-ca|verify-full`, default `prefer`), optional `ssl_ca` certificate file path, `connect_timeout_seconds` (5). Secret: `{"password": "…"}` encrypted at rest and never included in errors.
- Host validation reuses the shared `datasentinel-connectors-base` SSRF policy (also used by PostgreSQL): cloud metadata endpoints are always blocked and loopback/private/link-local destinations require `DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS=true`. The connector opens the TCP socket to the validated IP, then passes that socket to PyMySQL with `defer_connect=True` while keeping the configured hostname for TLS SNI/hostname verification and DNS-rebinding resistance.
- TLS modes map to explicit Python SSL contexts for `require`/`verify-ca`/`verify-full` (using `ssl_ca` when supplied, otherwise system CAs). Because an explicit SSLContext makes PyMySQL require TLS, these modes fail closed before sending a login packet when the server does not advertise TLS; `disable` passes `ssl_disabled=True`; `prefer` uses PyMySQL's PREFERRED upgrade-with-plaintext-fallback. A fake non-TLS server test asserts no login bytes are sent in the required modes.
- Sessions use `autocommit=True` plus `SET SESSION TRANSACTION READ ONLY` on connect, `SET SESSION time_zone = '+00:00'` for deterministic UTC freshness comparisons, and per-query `SET SESSION max_execution_time` for server-side query cancellation/timeout. The read-only session is defense in depth, not a security boundary (session mode can be changed by SQL and temporary-table semantics vary); operators must use a SELECT-only MySQL account. Auth, missing-database and TLS failures are permanent; connection errors are transient; query/data errors are sanitized and mapped to `query_failed` check outcomes.
- Asset names are fully qualified `database.table` and confined to the configured database; discovery reads `information_schema.tables` for base tables/views, schemas read `information_schema.columns` (`COLUMN_TYPE` for display, `DATA_TYPE` for categorization; `tinyint(1)` remains `integer` because MySQL permits values outside 0/1), and storage size uses `DATA_LENGTH + INDEX_LENGTH`.
- Shared profiler/rule SQL is extended via `MySQLDialect`: backtick quoting, `CAST(... AS CHAR/DOUBLE)`, case-sensitive `REGEXP_LIKE(..., 'c')`, `CHAR_LENGTH`, `RAND()` sampling, strict anchored ISO `date_parseable` regexes plus `CAST(... AS DATE/DATETIME) IS NOT NULL` (rejecting trailing garbage, nonexistent dates and zero dates), and `INCREMENTAL` typed casts to `DATE`/`DATETIME`. Equality/grouping operations and `COUNT(DISTINCT)` follow the source column collation (case-insensitive under MySQL's default collation, matching its index semantics) and this is covered by mixed-case tests. Because MySQL lacks `PERCENTILE_CONT`, `supports_aggregate_quantiles=False` and the dialect builds one numeric profile query over a windowed derived table so min/max/mean/stddev and quantiles use the same sampled rows.
- Factory wiring, workspace membership, shared API/worker Docker image build context, migration check constraint update (`ck_data_sources_type`) with an explicit downgrade guard while MySQL sources exist, frontend source form (including optional CA path and SELECT-only guidance), CLI `source add --type mysql` (default port 3306, env-only password), docs and CI/test coverage are updated.

## Alternatives considered

- MySQL Connector/Python: rejected as the default due to heavier packaging/licensing surface; PyMySQL is pure Python and supports TCP socket pinning plus explicit SSL contexts.
- `START TRANSACTION READ ONLY` per query only: rejected after verifying MySQL permits DDL implicit commits after a read in that transaction; session-level `SET SESSION TRANSACTION READ ONLY` with autocommit blocks DDL and DML reliably.
- `PERCENTILE_CONT`: unavailable in MySQL 8; computing quantiles by pulling values into the worker would violate aggregate-only egress, so window-function quantiles execute at the source.
- Approximate histogram/quantile shortcuts from optimizer statistics: rejected because profiles must be exact (or explicitly SAMPLE-labelled) and consistent across connectors.

## Consequences

- MySQL 8.0.4+ is required (window functions, `max_execution_time`, case-sensitive `REGEXP_LIKE` flag); older servers or MariaDB are not advertised as supported.
- Numeric profiles use one aggregate query per numeric column (window-function quantiles included), so `SAMPLE` min/max/mean/stddev/quantiles share the same sampled rows; histograms remain a separate approximated query as on other connectors.
- `verify-ca`/`verify-full` need a reachable CA bundle (`ssl_ca` or system trust store); self-signed MySQL-generated certificates fail full verification as intended. `prefer` intentionally permits a plaintext fallback; use `require` or stricter in production.
- MySQL accounts must have only `SELECT` grants on monitored tables: the read-only session setting is defense in depth, not a security boundary.
- Equality-based rules and `COUNT(DISTINCT)` follow the source column collation; use a binary collation when case-sensitive uniqueness is required.

## Validation

`tests/unit/test_mysql_dialect.py` covers dialect SQL/quoting/injection safety, single-query numeric profile compilation/pipeline behavior, `pymysql[rsa]` dependency metadata, config/capability validation and shared SSRF policy; `tests/unit/test_mysql_tls.py` asserts required TLS modes pass explicit SSL contexts, `disable` passes `ssl_disabled=True`, and a fake non-TLS server receives no login packet in `require`/`verify-ca`/`verify-full`; `tests/contract/test_mysql_connector.py` runs against live MySQL 8.4 (discovery, types, FULL/SAMPLE/INCREMENTAL profiles with quantiles/histograms/character length, full rule matrix, mixed-case regex vs collation semantics, date edge cases / invalid dates / zero dates, `tinyint(1)` value 2, read-only DDL/DML rejection, database scoping, non-TLS authentication, missing-reference and secret-hygiene checks); `tests/integration/test_mysql_connector.py` verifies API source creation/test → worker discovery → profile → contract run → incidents; `tests/integration/test_mysql_migration.py` verifies downgrade refuses while a MySQL source exists and succeeds after removal. CI provisions a `mysql:8.4` service for the backend suite.
