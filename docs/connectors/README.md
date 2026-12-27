# Connectors

Connectors run in the worker/execution plane and implement the `DataConnector` protocol from `datasentinel-connectors-base`:

```python
class DataConnector(Protocol):
    def get_capabilities(self) -> ConnectorCapabilities: ...
    def test_connection(self) -> ConnectionTestResult: ...
    def discover_assets(self) -> list[DiscoveredAsset]: ...
    def inspect_schema(self, asset: AssetRef) -> SchemaSnapshot: ...
    def profile(self, asset: AssetRef, options: ProfileOptions) -> ProfileResult: ...
    def execute_check(
        self, asset: AssetRef, check: CompiledCheck, options: ExecutionOptions
    ) -> CheckOutcome: ...
    def close(self) -> None: ...
```

Capabilities declare `source_type`, `sql_pushdown`, `sampling`, `approximate_distinct`, `read_only_transactions`, `query_cancellation`, `schema_inspection`, supported `profile_strategies` and `check_rules`, plus notes. Connectors must not advertise what they do not implement.

## Matrix

| Connector | Source type(s) | Execution | Profile strategies | Read-only | Query timeout | Sampling semantics |
| --- | --- | --- | --- | --- | --- | --- |
| PostgreSQL | `postgres` | SQL pushdown | `FULL`, `SAMPLE`, `INCREMENTAL` | `default_transaction_read_only=on` session | `statement_timeout` per query | Bernoulli `random() < p` on sampled source |
| MySQL | `mysql` | SQL pushdown (PyMySQL) | `FULL`, `SAMPLE`, `INCREMENTAL` | `SET SESSION TRANSACTION READ ONLY` (defense in depth; use SELECT-only grants) | `max_execution_time` per query | Bernoulli `RAND() < p` on sampled source |
| DuckDB file | `duckdb` | SQL pushdown | `FULL`, `SAMPLE`, `INCREMENTAL` | opened `read_only=True` | `connection.interrupt()` timer | Bernoulli `random() < p` |
| S3 object storage | `s3` | DuckDB scans via short-lived presigned HTTPS URLs (boto3 signing) | `FULL`, `SAMPLE`, `INCREMENTAL` | read-only presigned GETs scoped to bucket/prefix | DuckDB interrupt timer | Bernoulli `random() < p` |
| SQLite file | `sqlite` | SQL pushdown (stdlib `sqlite3`, read-only `mode=ro`) | `FULL`, `SAMPLE`, `INCREMENTAL` | `mode=ro` + `PRAGMA query_only=ON` | progress-handler deadline (interrupt) | Scaled `abs(random())` predicate |
| Local files | `csv`, `parquet`, `jsonl` | DuckDB lazy scans (`read_csv_auto`, `read_parquet`, `read_json_auto`); optional Polars lazy scan for CSV/Parquet **profiling** (`engine: polars`) | `FULL`, `SAMPLE`, `INCREMENTAL` | in-memory DuckDB or Polars engine | `connection.interrupt()` timer | Bernoulli `random() < p` (DuckDB); seeded uniform sample (Polars) |

All connectors support the full allowlisted rule set compiled by `rule_sql.py` (aggregate, anomaly-metric, drift, referential integrity and schema rules), subject to source capabilities.

## PostgreSQL

Configuration (`config_safe_json`): `host`, `port` (5432), `database`, `user`, `sslmode` (`disable|prefer|require|verify-ca|verify-full`, default `prefer`), `connect_timeout_seconds` (5). Secret: `{"password": "…"}` encrypted at rest.

Security controls:
- Hostnames are resolved before connecting; cloud metadata endpoints (`169.254.169.254`, `169.254.170.2`, `fd00:ec2::254`) are always blocked. Loopback, private, link-local, reserved and multicast destinations require `DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS=true`. Validation happens per connection.
- Connection URI schemes / embedded credentials in `host` are rejected by config validation.
- Sessions force `default_transaction_read_only = on` even if the role could write, and set a statement timeout per query.
- Errors are sanitized (single-line, truncated, never include passwords). Authentication failures and missing databases are classified as permanent; connection failures/timeouts are transient and retried with backoff.
- `pg_total_relation_size` provides approximate storage size for tables.

Recommended: create a dedicated read-only role with `CONNECT`, `USAGE` on the schema and `SELECT` on monitored relations.

## MySQL

Configuration (`config_safe_json`): `host`, `port` (3306), `database`, `user`, `sslmode` (`disable|prefer|require|verify-ca|verify-full`, default `prefer`), optional `ssl_ca` certificate file path, `connect_timeout_seconds` (5). Secret: `{"password": "…"}` encrypted at rest. Requires MySQL 8.0.4+ (tested against MySQL 8.4 LTS). The package depends on `pymysql[rsa]` so `cryptography` is present for `caching_sha2_password` authentication over non-TLS connections.

Security controls:
- Shared SSRF policy with PostgreSQL: cloud metadata endpoints (`169.254.169.254`, `169.254.170.2`, `fd00:ec2::254`) are always blocked; loopback, private, link-local, reserved and multicast destinations require `DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS=true`.
- Hostnames are resolved before connecting and the TCP socket is pinned to the validated IP while the configured hostname is retained for TLS SNI/hostname verification. Connection URI schemes / embedded credentials in `host` are rejected by config validation.
- TLS is fail-closed for `require`/`verify-ca`/`verify-full`: each mode passes an explicit `ssl.SSLContext` to PyMySQL, so a server without TLS is rejected before any login packet is sent (covered by `tests/unit/test_mysql_tls.py` against a fake non-TLS server). `require` encrypts without certificate verification; `verify-ca` verifies the chain against `ssl_ca` or system CAs; `verify-full` also verifies the hostname. `disable` passes `ssl_disabled=True`; `prefer` uses PyMySQL's PREFERRED upgrade with a documented plaintext fallback (send login unencrypted if the server does not advertise TLS).
- Sessions set `SET SESSION TRANSACTION READ ONLY`, `time_zone = '+00:00'` and per-query `max_execution_time`. The read-only session is **defense in depth only, not a security boundary**: MySQL permits changing session transaction mode and temporary-table semantics vary, so always use a dedicated account with only `SELECT` grants on monitored tables/views (`GRANT SELECT ON analytics.* TO 'datasentinel_ro'@'%'`). The connector itself only executes allowlisted aggregate/catalog queries and never user-supplied SQL statements.
- Password/secret material is never included in errors; authentication, missing-database and TLS failures are permanent, connection failures transient, and query/data errors surface as sanitized `query_failed` check outcomes.
- Asset names are fully qualified `database.table` and confined to the configured `database`. Discovery lists base tables and views from `information_schema.tables`; schemas come from `information_schema.columns` (`COLUMN_TYPE` preserved, `DATA_TYPE` categorized; `tinyint(1)` is categorized as `integer` because MySQL does not enforce a 0/1 domain and may store values such as `2`); `size_bytes` uses `DATA_LENGTH + INDEX_LENGTH`.
- Numeric profiling computes counts, min/max, mean/stddev, histograms and window-function quantiles (`ROW_NUMBER()`/`COUNT(*) OVER ()`, linear interpolation) in one aggregate query per column, so a `SAMPLE` query uses the same sampled rows for min/max and quantiles; string lengths use `CHAR_LENGTH` (characters, not bytes). `SAMPLE` uses Bernoulli `RAND() < p` and is labelled approximate; `INCREMENTAL` compares temporal watermarks with typed `DATE`/`DATETIME` casts.
- `regex` uses `REGEXP_LIKE(..., 'c')` so patterns such as `^[A-Z]+$` are case-sensitive. Equality-based rules and profile counts (`unique`, `duplicate_rows`, `accepted_values`, `COUNT(DISTINCT)`) intentionally follow the MySQL column collation (for default case-insensitive collations `A` and `a` compare equal, matching MySQL indexes); use a binary/case-sensitive column collation when case must be preserved. `date_parseable` anchors strict ISO patterns and checks `CAST(... AS DATE/DATETIME) IS NOT NULL`, so trailing text (`2024-01-01abc`), nonexistent dates (`2024-02-31`) and zero dates (`0000-00-00`) are rejected.

Recommended: create a dedicated account with `SELECT` grants only on the monitored database (`GRANT SELECT ON analytics.* TO 'datasentinel_ro'@'%'`). Example test infrastructure: `docker run --rm --tmpfs /var/lib/mysql -e MYSQL_DATABASE=datasentinel_mysql_source -e MYSQL_USER=datasentinel -e MYSQL_PASSWORD=datasentinel -e MYSQL_ROOT_PASSWORD=rootpw -p 3306:3306 mysql:8.4`; the contract/integration tests skip when MySQL is unreachable.

## DuckDB files

Configuration: `{"path": "<path within allowed file roots>"}`. The file must exist and is opened read-only. Discovery lists tables and views from `information_schema.tables` excluding system schemas; assets use `schema.table` qualified names (default schema `main`).

## SQLite files

Configuration: `{"path": "<database file within allowed file roots>"}` (no secret needed). The file must exist; it is opened with SQLite URI `mode=ro` and `PRAGMA query_only=ON`, so writes are impossible even though the worker user may own the file. Discovery lists tables/views from `sqlite_master` (excluding `sqlite_%` internals); asset names are the bare table/view names and schema comes from `PRAGMA table_info` with declared types categorized by the shared `categorize_type` mapping (empty declared types become `BLOB`/`other`).

SQLite lacks several aggregates used by the shared profiler/rule SQL, so the connector registers them on its connection: `stddev_samp` (sample standard deviation, null for <2 values), `quantile_cont(value, q)` (linear interpolation) and `regexp(pattern, value)` (Python `re` semantics; invalid patterns simply do not match). Shared SQL is adapted at execution time: scalar `LEAST`/`GREATEST` become SQLite `min`/`max`, and the profiler's `random() < p` sampling predicate becomes `(abs(random()) % 1000000) < p*1000000`. SQLite's double-quoted-string fallback (unknown identifiers silently becoming string literals) is disabled via `SQLITE_DBCONFIG_DQS_DML/DDL` so missing columns fail as `query_failed` like other connectors. `date_parseable` uses `datetime(col)` for timestamps (date-only strings parse as midnight, matching PostgreSQL `timestamp` input) and `date(col)` plus no `:` for dates. Query timeouts use a progress handler that interrupts long-running statements (`check_timeout`).

## S3-compatible object storage

Configuration (`config_safe_json`): `bucket` (required), optional `prefix` (only objects under it are catalogued/scanned), `region` (default `us-east-1`), optional `endpoint_url` for S3-compatible stores (MinIO/R2/Spaces; http(s) only, no embedded credentials; metadata endpoints always blocked, private/loopback literal IPs require `DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS=true`). Secret: `{"access_key_id": …, "secret_access_key": …, "session_token": … (optional)}`, encrypted at rest.

- Discovery lists `.csv`/`.parquet`/`.jsonl`/`.ndjson` objects under the prefix; qualified names are prefix-relative (subdirectories preserved).
- Checks/profiles scan lazily with DuckDB through short-lived presigned GET URLs generated per query (≤3600 s). Credentials never enter DuckDB settings or SQL text, and issued URLs/signatures/access-key ids are scrubbed from every surfaced error message. Treat presigned URLs as capability URLs for their TTL: they are never persisted or logged by DataSentinel.
- Grant the key read-only access to the single bucket/prefix only (`s3:ListBucket` + `s3:GetObject`). Temporary credentials work via `session_token`.

## Local files (CSV / Parquet / JSON Lines)

Configuration: `{"path": "<file or directory>", "engine": "duckdb"}`.
- Paths are resolved (`Path.resolve(strict=True)`) and must lie inside one of `DATASENTINEL_ALLOWED_FILE_ROOTS` (comma-separated, default `examples/sample-data,/tmp/datasentinel`). Escapes and symlinks pointing outside allowed roots are rejected/ignored.
- Source type selects the accepted extension(s): `csv` → `.csv`; `parquet` → `.parquet`; `jsonl` → `.jsonl`/`.ndjson`. Directories are walked non-recursively through subdirectories in sorted order; hidden files are skipped. Qualified names are POSIX paths relative to the configured root.
- Files are scanned lazily by DuckDB; nothing is copied into the metadata database. Each aggregate query reads the file again (Parquet benefits from column pruning; CSV requires parsing).
- **Optional Polars profiling engine**: set `"engine": "polars"` for CSV/Parquet sources to compute the same privacy-safe profile aggregates with a single Polars lazy multi-column aggregation (plus one lazy histogram query per numeric column and one per opt-in top-values column), using Polars date inference for CSV. Profiles produced by both engines match (cross-checked in `tests/contract/test_connectors.py`); checks still execute through DuckDB. Polars `SAMPLE` draws one seeded uniform sample (approximate and explicitly noted). Invalid engine values or JSONL + polars are rejected with `invalid_config`.
- Deleting or moving a file makes the asset fail with `asset_not_found`.

## Profiling details

For each profiled column (unless excluded):
- Base query: `COUNT(*)`, `COUNT(col)`, `COUNT(DISTINCT col)`, `MIN`, `MAX` (boolean/json/other use text-cast MIN/MAX for PostgreSQL compatibility).
- Numeric (`integer`, `float`, `decimal`): `AVG(CAST(col AS DOUBLE))`, `STDDEV_SAMP`, quantiles p25/p50/p75/p90/p99; equal-width 10-bucket histogram query using bound bounds; optional top values. MySQL computes quantiles in a follow-up server-side aggregate using window functions with linear interpolation.
- String: `MIN/MAX/AVG(LENGTH(CAST(col AS TEXT)))` (MySQL uses `CHAR_LENGTH(CAST(col AS CHAR))` for character lengths).
- Table query: `COUNT(*)`; connectors may add size metadata.

Output is a `TableProfile` with `strategy`, `is_exact`, `sample_percent`, `notes`, `duration_ms`, `connector`, `collected_at`, and `ColumnProfile` entries. For `SAMPLE`, each aggregate runs over an independent Bernoulli sample and every result is marked approximate (`is_exact=false`, explanatory note, `APPROXIMATE` badge in the UI). Top values are opt-in (`include_top_values`), limited to 5 by default (max 20) and stored only in the profile JSON. For `INCREMENTAL`, the worker injects the watermark from the previous INCREMENTAL profile on the same monotonic numeric/date/timestamp column; aggregates cover only newer rows (exact for that window, noted in `notes`, watermark recorded as `incremental_watermark`). The first INCREMENTAL run covers all rows and initializes the watermark; late-arriving older rows are excluded from future windows by design.

## Error classification

| Error | Category | Handling |
| --- | --- | --- |
| `ConnectorTransientError` / `ConnectorTimeoutError` | transient / timeout | Run requeued with backoff while attempts remain; check-level timeouts become `ERROR` results |
| `ConnectorPermanentError` | permanent | Run fails immediately with a safe message |
| `ConnectorAuthError`, `ConnectorNotFoundError`, `ConnectorUnsafeError` | permanent subclasses | Safe `error_code` + message; no retries |
| SQL/data errors during a check (e.g. unknown column, datatype mismatch) | check-level | Recorded as `CheckOutcome(status=ERROR, error_code="query_failed")`; the run continues |

## Adding a connector

1. Create `packages/connectors/<name>/datasentinel_connectors_<name>/` with a `pyproject.toml` (hatchling) and add it to root `pyproject.toml` workspace members and `tool.uv.sources`.
2. Implement `DataConnector`, declaring honest capabilities.
3. Register it in `packages/connectors/factory/datasentinel_connectors_factory/provider.py` and add the dependency to the factory, API and worker pyprojects.
4. Add allowlisted `SourceType` handling if needed (API/UI forms), conformance tests in `tests/contract/test_connectors.py`, and docs here.
5. Ensure secrets never enter `config_safe_json` and enforce read-only/TLS/SSRF policies appropriate to the source.
