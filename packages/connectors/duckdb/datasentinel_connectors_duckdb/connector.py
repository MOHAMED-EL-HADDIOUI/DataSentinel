from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import duckdb
from datasentinel_connectors_base.dialect import DuckDBDialect
from datasentinel_connectors_base.errors import (
    ConnectorError,
    ConnectorNotFoundError,
    ConnectorPermanentError,
    ConnectorTimeoutError,
    ConnectorTransientError,
    ConnectorUnsafeError,
)
from datasentinel_connectors_base.models import (
    AssetRef,
    CheckOutcome,
    CompiledCheck,
    ExecutionOptions,
    ProfileOptions,
    ProfileResult,
    SchemaColumn,
    SchemaSnapshot,
    categorize_type,
    new_schema_snapshot,
)
from datasentinel_connectors_base.rule_sql import (
    AGGREGATE_RULES,
    ANOMALY_METRIC_RULES,
    DRIFT_RULES,
    SCHEMA_RULES,
    SUPPORTED_RULES,
    RuleEvaluationError,
    build_metric_query,
    build_referential_query,
    evaluate_anomaly_metric_row,
    evaluate_metric_row,
    evaluate_referential_row,
    evaluate_schema_rule,
    run_distribution_drift_queries,
)
from datasentinel_domain.enums import CheckStatus

HISTOGRAM_BINS = 10


def quote_sql_string(value: str) -> str:
    """Quote a filesystem path or literal for SQL. NUL bytes are rejected."""
    if "\x00" in value:
        raise ConnectorUnsafeError("Invalid path")
    return "'" + value.replace("'", "''") + "'"


def _safe_db_message(exc: Exception) -> str:
    text = str(exc).strip().splitlines()[0] if str(exc).strip() else exc.__class__.__name__
    return text[:240]


class DuckDBRunner:
    """Shared execution helper used by the DuckDB and local-files connectors."""

    dialect = DuckDBDialect()

    def __init__(self, connection: duckdb.DuckDBPyConnection) -> None:
        self.conn = connection
        self._interrupted = False

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.conn.close()

    def query(
        self, sql: str, params: Sequence[Any] = (), timeout: float = 30.0
    ) -> tuple[list[str], list[tuple[Any, ...]]]:
        self._interrupted = False

        def _interrupt() -> None:
            self._interrupted = True
            with contextlib.suppress(Exception):
                self.conn.interrupt()

        timer = threading.Timer(timeout, _interrupt)
        timer.daemon = True
        timer.start()
        try:
            cursor = self.conn.execute(sql, list(params)) if params else self.conn.execute(sql)
            rows = cursor.fetchall()
            columns = [d[0] for d in (cursor.description or [])]
            return columns, rows
        except duckdb.Error as exc:
            if self._interrupted or "interrupt" in str(exc).lower():
                raise ConnectorTimeoutError(
                    "Query timed out at the source", code="query_timeout"
                ) from exc
            name = exc.__class__.__name__.lower()
            if (
                "binder" in name
                or "catalog" in name
                or "parser" in name
                or "conversion" in name
                or "invalidinput" in name
            ):
                raise ConnectorPermanentError(
                    f"Query failed: {_safe_db_message(exc)}", code="query_failed"
                ) from exc
            if "io" in name or "http" in name:
                raise ConnectorTransientError(
                    f"Source I/O error: {_safe_db_message(exc)}", code="source_io"
                ) from exc
            raise ConnectorPermanentError(
                f"Query failed: {_safe_db_message(exc)}", code="query_failed"
            ) from exc
        finally:
            timer.cancel()

    def query_dicts(
        self, sql: str, params: Sequence[Any] = (), timeout: float = 30.0
    ) -> list[dict[str, Any]]:
        columns, rows = self.query(sql, params, timeout)
        return [dict(zip(columns, row, strict=False)) for row in rows]

    def describe(self, source_sql: str, timeout: float = 30.0) -> list[SchemaColumn]:
        rows = self.query_dicts(f"DESCRIBE SELECT * FROM {source_sql}", timeout=timeout)
        columns: list[SchemaColumn] = []
        for idx, row in enumerate(rows, start=1):
            name = str(row.get("column_name"))
            data_type = str(row.get("column_type"))
            nullable_raw = row.get("null")
            nullable = True
            if nullable_raw is not None:
                nullable = str(nullable_raw).strip().upper() in {"YES", "TRUE", "1"}
            columns.append(
                SchemaColumn(
                    name=name,
                    data_type=data_type,
                    type_category=categorize_type(data_type),
                    is_nullable=nullable,
                    ordinal_position=idx,
                )
            )
        return columns

    def _sample_source(self, source_sql: str, options: ProfileOptions) -> tuple[str, bool]:
        if options.strategy == "SAMPLE":
            frac = max(min(options.sample_percent / 100.0, 1.0), 0.0001)
            return (
                f"(SELECT * FROM {source_sql} WHERE random() < {frac:.6f}) AS sampled_source",
                False,
            )
        return source_sql, True

    def profile_from_source(
        self,
        source_sql: str,
        schema: SchemaSnapshot,
        options: ProfileOptions,
        *,
        connector_name: str,
        size_bytes: int | None = None,
    ) -> ProfileResult:
        from datasentinel_profiler.runner import run_profile_pipeline

        def execute(sql: str, params: Sequence[Any], timeout: float) -> list[dict[str, Any]]:
            return self.query_dicts(sql, params, timeout=timeout)

        return run_profile_pipeline(
            dialect=self.dialect,
            execute=execute,
            source_sql=source_sql,
            schema=schema,
            options=options,
            connector_name=connector_name,
            size_bytes=size_bytes,
        )

    def execute_check_from_source(
        self,
        asset: AssetRef,
        source_sql: str,
        check: CompiledCheck,
        options: ExecutionOptions,
        from_resolver: Any = None,
    ) -> CheckOutcome:
        started = time.perf_counter()
        timeout = min(options.timeout_seconds, check.timeout_seconds)
        rule = check.rule_type
        try:
            if rule in SCHEMA_RULES:
                schema = new_schema_snapshot(self.describe(source_sql, timeout=timeout))
                outcome = evaluate_schema_rule(rule, check.params, schema)
            elif rule in DRIFT_RULES:
                outcome = run_distribution_drift_queries(
                    self.dialect, self.query_dicts, source_sql, check.params, timeout
                )
            elif rule == "referential_integrity":
                ref_asset = check.params.get("references_asset")
                if from_resolver is None or not isinstance(ref_asset, str):
                    outcome = CheckOutcome(
                        status=CheckStatus.ERROR,
                        error_code="reference_unavailable",
                        message="Referenced asset could not be resolved by this connector.",
                    )
                else:
                    try:
                        ref_from = from_resolver(ref_asset)
                    except ConnectorError as exc:
                        outcome = CheckOutcome(
                            status=CheckStatus.ERROR,
                            error_code="reference_not_found",
                            message=f"Referenced asset '{ref_asset}' could not be resolved: {exc.message}",
                        )
                    else:
                        sql = build_referential_query(
                            self.dialect, source_sql, ref_from, check.params
                        )
                        rows = self.query_dicts(sql, [], timeout=timeout)
                        outcome = evaluate_referential_row(check.params, rows[0] if rows else {})
            elif rule in AGGREGATE_RULES or rule in ANOMALY_METRIC_RULES:
                sql, params = build_metric_query(rule, check.params, self.dialect, source_sql)
                rows = self.query_dicts(sql, params, timeout=timeout)
                row = rows[0] if rows else {}
                if rule in ANOMALY_METRIC_RULES:
                    outcome = evaluate_anomaly_metric_row(rule, check.params, row)
                else:
                    outcome = evaluate_metric_row(rule, check.params, row)
            else:
                return CheckOutcome(
                    status=CheckStatus.ERROR,
                    error_code="unsupported_rule",
                    message=f"Rule '{rule}' is not supported by the DuckDB connector.",
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )
        except ConnectorTimeoutError:
            return CheckOutcome(
                status=CheckStatus.ERROR,
                error_code="check_timeout",
                message="Check timed out at the source.",
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
        except RuleEvaluationError as exc:
            return CheckOutcome(
                status=CheckStatus.ERROR,
                error_code="invalid_comparison",
                message=str(exc),
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
        except ConnectorPermanentError as exc:
            if getattr(exc, "code", "") in {"query_failed", "invalid_rule", "unsupported_rule"}:
                return CheckOutcome(
                    status=CheckStatus.ERROR,
                    error_code="query_failed",
                    message=exc.message,
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )
            raise
        except ConnectorTransientError:
            raise
        outcome.duration_ms = int((time.perf_counter() - started) * 1000)
        return outcome


class DuckDBConnector:
    """Connector for a read-only DuckDB database file.

    Config: ``{"path": "<path within allowed_file_roots>"}``.
    """

    def __init__(self, config: dict[str, Any], allowed_file_roots: Sequence[str | Path]) -> None:
        path_value = config.get("path")
        if not isinstance(path_value, str) or not path_value.strip():
            raise ConnectorPermanentError("DuckDB source requires a 'path'", code="invalid_config")
        self.path = resolve_allowed_path(path_value, allowed_file_roots)
        if not self.path.is_file():
            raise ConnectorNotFoundError("DuckDB database file not found", code="file_not_found")
        self._connection: duckdb.DuckDBPyConnection | None = None
        self._runner: DuckDBRunner | None = None

    def _connect(self) -> DuckDBRunner:
        if self._runner is None:
            try:
                # Read-only connection: the connector never mutates the source file.
                self._connection = duckdb.connect(str(self.path), read_only=True)
            except duckdb.Error as exc:
                raise ConnectorTransientError(
                    f"Unable to open DuckDB database: {_safe_db_message(exc)}",
                    code="connect_failed",
                ) from exc
            self._runner = DuckDBRunner(self._connection)
        return self._runner

    def close(self) -> None:
        if self._runner is not None:
            self._runner.close()
        self._runner = None
        self._connection = None

    def get_capabilities(self):
        from datasentinel_connectors_base.models import ConnectorCapabilities
        from datasentinel_domain.enums import SourceType

        return ConnectorCapabilities(
            source_type=SourceType.DUCKDB,
            sql_pushdown=True,
            sampling=True,
            approximate_distinct=False,
            read_only_transactions=True,
            query_cancellation=True,
            schema_inspection=True,
            profile_strategies=["FULL", "SAMPLE"],
            check_rules=sorted(SUPPORTED_RULES),
            notes="DuckDB database file opened read-only; SAMPLE uses Bernoulli random() sampling.",
        )

    def test_connection(self):
        import time

        from datasentinel_connectors_base.models import ConnectionTestResult

        started = time.perf_counter()
        runner = self._connect()
        try:
            _cols, rows = runner.query("SELECT current_database(), version()", timeout=10)
            version = str(rows[0][1]) if rows and rows[0] else None
        except ConnectorError as exc:
            return ConnectionTestResult(
                ok=False,
                message=exc.message,
                latency_ms=int((time.perf_counter() - started) * 1000),
                capabilities=self.get_capabilities(),
            )
        return ConnectionTestResult(
            ok=True,
            message="Connected to DuckDB database",
            latency_ms=int((time.perf_counter() - started) * 1000),
            server_version=(version or "")[:120] or None,
            capabilities=self.get_capabilities(),
        )

    def _split_name(self, qualified_name: str) -> tuple[str, str]:
        if "." in qualified_name:
            schema, table = qualified_name.split(".", 1)
        else:
            schema, table = "main", qualified_name
        if not schema or not table:
            raise ConnectorPermanentError("Invalid qualified asset name", code="invalid_asset")
        return schema, table

    def _table_sql(self, asset: AssetRef) -> str:
        schema, table = self._split_name(asset.qualified_name)
        return f"{self.dialect.quote_ident(schema)}.{self.dialect.quote_ident(table)}"

    dialect = DuckDBDialect()

    def discover_assets(self) -> list[Any]:
        from datasentinel_connectors_base.models import DiscoveredAsset

        runner = self._connect()
        rows = runner.query_dicts(
            "SELECT table_schema, table_name, table_type FROM information_schema.tables "
            "WHERE table_schema NOT IN ('information_schema', 'pg_catalog') "
            "ORDER BY table_schema, table_name",
            timeout=20,
        )
        assets: list[DiscoveredAsset] = []
        for row in rows:
            schema_name = str(row["table_schema"])
            table_name = str(row["table_name"])
            qualified = f"{schema_name}.{table_name}"
            ttype = str(row.get("table_type", "")).upper()
            asset_type = "view" if "VIEW" in ttype else "table"
            asset = AssetRef(qualified_name=qualified, namespace=schema_name, asset_type=asset_type)
            try:
                snapshot = self.inspect_schema(asset)
            except ConnectorError:
                snapshot = None
            assets.append(
                DiscoveredAsset(
                    qualified_name=qualified,
                    namespace=schema_name,
                    asset_type=asset_type,  # type: ignore[arg-type]
                    schema_snapshot=snapshot,
                )
            )
        return assets

    def inspect_schema(self, asset: AssetRef) -> SchemaSnapshot:
        runner = self._connect()
        try:
            columns = runner.describe(self._table_sql(asset), timeout=20)
        except ConnectorPermanentError as exc:
            raise ConnectorNotFoundError(
                f"Asset '{asset.qualified_name}' was not found or cannot be described",
                code="asset_not_found",
            ) from exc
        if not columns:
            raise ConnectorNotFoundError(
                f"Asset '{asset.qualified_name}' has no discoverable columns",
                code="asset_not_found",
            )
        return new_schema_snapshot(columns)

    def profile(self, asset: AssetRef, options: ProfileOptions) -> ProfileResult:
        runner = self._connect()
        schema = self.inspect_schema(asset)
        size_bytes: int | None = None
        try:
            sch, tbl = self._split_name(asset.qualified_name)
            rows = runner.query_dicts(
                "SELECT estimated_size FROM duckdb_tables() WHERE schema_name = ? AND table_name = ?",
                [sch, tbl],
                timeout=10,
            )
            if rows and rows[0].get("estimated_size") is not None:
                size_bytes = int(rows[0]["estimated_size"])
        except ConnectorError:
            size_bytes = None
        return runner.profile_from_source(
            self._table_sql(asset),
            schema,
            options,
            connector_name="duckdb",
            size_bytes=size_bytes,
        )

    def from_clause_for(self, qualified_name: str) -> str:
        schema, table = self._split_name(qualified_name)
        return f"{self.dialect.quote_ident(schema)}.{self.dialect.quote_ident(table)}"

    def execute_check(
        self, asset: AssetRef, check: CompiledCheck, options: ExecutionOptions
    ) -> CheckOutcome:
        runner = self._connect()
        return runner.execute_check_from_source(
            asset, self._table_sql(asset), check, options, from_resolver=self.from_clause_for
        )


def resolve_allowed_path(raw: str, allowed_roots: Sequence[str | Path]) -> Path:
    """Resolve a user-supplied path and confine it to configured allowed roots."""
    if "\x00" in raw:
        raise ConnectorUnsafeError("Invalid path")
    candidate = Path(raw)
    try:
        resolved = candidate.resolve(strict=True)
    except FileNotFoundError as exc:
        raise ConnectorNotFoundError(
            "Configured file or directory does not exist", code="file_not_found"
        ) from exc
    except OSError as exc:
        raise ConnectorUnsafeError("Configured path cannot be resolved") from exc
    roots = [Path(r).resolve() for r in allowed_roots if str(r).strip()]
    for root in roots:
        if resolved == root or root in resolved.parents:
            return resolved
    raise ConnectorUnsafeError(
        "Path is outside the directories allowed for local file sources "
        "(configure DATASENTINEL_ALLOWED_FILE_ROOTS)",
        code="path_not_allowed",
    )
