from __future__ import annotations

import contextlib
import time
from collections.abc import Sequence
from typing import Any, Literal

import psycopg
from datasentinel_connectors_base.dialect import PostgresDialect
from datasentinel_connectors_base.errors import (
    ConnectorAuthError,
    ConnectorError,
    ConnectorNotFoundError,
    ConnectorPermanentError,
    ConnectorTimeoutError,
    ConnectorTransientError,
)
from datasentinel_connectors_base.hostpolicy import validate_source_host
from datasentinel_connectors_base.models import (
    AssetRef,
    CheckOutcome,
    CompiledCheck,
    ConnectionTestResult,
    ConnectorCapabilities,
    DiscoveredAsset,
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
from datasentinel_domain.enums import CheckStatus, SourceType
from datasentinel_profiler.runner import run_profile_pipeline
from psycopg import errors as pg_errors
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


class PostgresConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = Field(min_length=1, max_length=253)
    port: int = Field(default=5432, ge=1, le=65535)
    database: str = Field(min_length=1, max_length=128)
    user: str = Field(min_length=1, max_length=128)
    sslmode: Literal["disable", "prefer", "require", "verify-ca", "verify-full"] = "prefer"
    connect_timeout_seconds: int = Field(default=5, ge=1, le=30)

    @field_validator("host")
    @classmethod
    def _clean_host(cls, value: str) -> str:
        value = value.strip()
        if not value or any(ord(c) < 33 or ord(c) > 126 for c in value):
            raise ValueError("host must contain printable non-space ASCII characters")
        if "://" in value or "/" in value or "@" in value or "?" in value:
            raise ValueError("host must be a hostname or IP address, not a connection URI")
        return value


def _safe_pg_message(exc: Exception) -> str:
    text = str(exc).strip().splitlines()[0] if str(exc).strip() else exc.__class__.__name__
    return text[:240]


class PostgresConnector:
    """Read-only PostgreSQL connector.

    Config (safe): host, port, database, user, sslmode.
    Secret: ``{"password": "..."}``. Passwords are never included in errors.
    """

    dialect = PostgresDialect()

    def __init__(
        self,
        config: dict[str, Any],
        secret: dict[str, Any] | None,
        *,
        allow_private_hosts: bool = False,
        statement_timeout_ms: int = 15000,
    ) -> None:
        try:
            self.config = PostgresConfig.model_validate(config)
        except ValidationError as exc:
            raise ConnectorPermanentError(
                "Invalid PostgreSQL source configuration: "
                + "; ".join(
                    f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:3]
                ),
                code="invalid_config",
            ) from exc
        self._password = str((secret or {}).get("password") or "")
        self.allow_private_hosts = allow_private_hosts
        self.statement_timeout_ms = int(statement_timeout_ms)
        self._conn: psycopg.Connection[Any] | None = None

    def get_capabilities(self) -> ConnectorCapabilities:
        return ConnectorCapabilities(
            source_type=SourceType.POSTGRES,
            sql_pushdown=True,
            sampling=True,
            approximate_distinct=False,
            read_only_transactions=True,
            query_cancellation=True,
            schema_inspection=True,
            profile_strategies=["FULL", "SAMPLE"],
            check_rules=sorted(SUPPORTED_RULES),
            notes=(
                "Read-only session (default_transaction_read_only=on) with statement_timeout. "
                "SAMPLE uses Bernoulli random() sampling and is labelled approximate."
            ),
        )

    def _connect(self) -> psycopg.Connection[Any]:
        if self._conn is not None and not self._conn.closed:
            return self._conn
        cfg = self.config
        ip = validate_source_host(cfg.host, cfg.port, allow_private_hosts=self.allow_private_hosts)
        try:
            conn = psycopg.connect(
                host=cfg.host,
                hostaddr=ip,
                port=cfg.port,
                dbname=cfg.database,
                user=cfg.user,
                password=self._password,
                sslmode=cfg.sslmode,
                connect_timeout=cfg.connect_timeout_seconds,
                autocommit=True,
                application_name="datasentinel",
            )
        except psycopg.OperationalError as exc:
            text = str(exc).lower()
            if "password authentication failed" in text or "authentication" in text:
                raise ConnectorAuthError(
                    "PostgreSQL authentication failed", code="auth_failed"
                ) from exc
            if "does not exist" in text and "database" in text:
                raise ConnectorPermanentError(
                    "Configured PostgreSQL database does not exist", code="database_not_found"
                ) from exc
            if (
                "timeout" in text
                or "could not connect" in text
                or "connection refused" in text
                or "starting up" in text
            ):
                raise ConnectorTransientError(
                    f"Could not connect to PostgreSQL: {_safe_pg_message(exc)}",
                    code="connect_failed",
                ) from exc
            raise ConnectorTransientError(
                f"Could not connect to PostgreSQL: {_safe_pg_message(exc)}", code="connect_failed"
            ) from exc
        except psycopg.Error as exc:
            raise ConnectorTransientError(
                "Could not connect to PostgreSQL", code="connect_failed"
            ) from exc
        try:
            with conn.cursor() as cur:
                # Enforce read-only sessions regardless of the role's grants.
                cur.execute("SET default_transaction_read_only = on")
                cur.execute(
                    "SELECT set_config('statement_timeout', %s, false)",
                    [str(self.statement_timeout_ms)],
                )
        except psycopg.Error as exc:
            conn.close()
            raise ConnectorTransientError(
                "Failed to initialise read-only session", code="session_init"
            ) from exc
        self._conn = conn
        return conn

    def close(self) -> None:
        if self._conn is not None:
            with contextlib.suppress(Exception):
                self._conn.close()
        self._conn = None

    def _execute(
        self, sql: str, params: Sequence[Any] = (), timeout: float | None = None
    ) -> tuple[list[str], list[tuple[Any, ...]]]:
        conn = self._connect()
        timeout_ms = int(
            (timeout if timeout is not None else self.statement_timeout_ms / 1000.0) * 1000
        )
        timeout_ms = max(100, min(timeout_ms, 600_000))
        try:
            with conn.cursor() as raw_cursor:
                cur: Any = raw_cursor
                cur.execute("SELECT set_config('statement_timeout', %s, false)", [str(timeout_ms)])
                if params:
                    cur.execute(sql, list(params))
                else:
                    cur.execute(sql)
                rows = cur.fetchall()
                columns = [d.name for d in (cur.description or [])]
                return columns, rows
        except pg_errors.QueryCanceled as exc:
            raise ConnectorTimeoutError(
                "Query timed out at the source", code="query_timeout"
            ) from exc
        except (psycopg.OperationalError, psycopg.InterfaceError) as exc:
            self.close()
            raise ConnectorTransientError(
                f"PostgreSQL connection error: {_safe_pg_message(exc)}", code="connection_lost"
            ) from exc

    def _query_dicts(
        self, sql: str, params: Sequence[Any] = (), timeout: float | None = None
    ) -> list[dict[str, Any]]:
        columns, rows = self._execute(sql, params, timeout)
        return [dict(zip(columns, row, strict=False)) for row in rows]

    def test_connection(self) -> ConnectionTestResult:
        started = time.perf_counter()
        try:
            rows = self._query_dicts(
                "SELECT current_database() AS db, version() AS version", timeout=10
            )
            version = str(rows[0]["version"]) if rows else None
        except ConnectorError as exc:
            return ConnectionTestResult(
                ok=False,
                message=exc.message,
                latency_ms=int((time.perf_counter() - started) * 1000),
                capabilities=self.get_capabilities(),
            )
        return ConnectionTestResult(
            ok=True,
            message="Connected to PostgreSQL (read-only session)",
            latency_ms=int((time.perf_counter() - started) * 1000),
            server_version=(version or "")[:160] or None,
            capabilities=self.get_capabilities(),
        )

    def _split_name(self, qualified_name: str) -> tuple[str, str]:
        if "." not in qualified_name:
            raise ConnectorPermanentError(
                "PostgreSQL assets use fully qualified names like schema.table",
                code="invalid_asset",
            )
        schema, table = qualified_name.split(".", 1)
        if not schema or not table:
            raise ConnectorPermanentError("Invalid qualified asset name", code="invalid_asset")
        return schema, table

    def _table_sql(self, asset: AssetRef) -> str:
        schema, table = self._split_name(asset.qualified_name)
        return f"{self.dialect.quote_ident(schema)}.{self.dialect.quote_ident(table)}"

    def discover_assets(self) -> list[DiscoveredAsset]:
        rows = self._query_dicts(
            """
            SELECT n.nspname AS schema_name, c.relname AS table_name,
                   CASE WHEN c.relkind IN ('v', 'm') THEN 'view' ELSE 'table' END AS asset_type
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
              AND n.nspname NOT IN ('pg_catalog', 'information_schema')
              AND n.nspname NOT LIKE 'pg\\_toast%%'
              AND n.nspname NOT LIKE 'pg\\_temp\\_%%'
            ORDER BY n.nspname, c.relname
            """,
            timeout=20,
        )
        assets: list[DiscoveredAsset] = []
        for row in rows:
            schema = str(row["schema_name"])
            table = str(row["table_name"])
            qualified = f"{schema}.{table}"
            asset_type = str(row["asset_type"])
            ref = AssetRef(qualified_name=qualified, namespace=schema, asset_type=asset_type)
            try:
                snapshot = self.inspect_schema(ref)
            except ConnectorError:
                snapshot = None
            assets.append(
                DiscoveredAsset(
                    namespace=schema,
                    qualified_name=qualified,
                    asset_type="view" if asset_type == "view" else "table",
                    schema_snapshot=snapshot,
                )
            )
        return assets

    def inspect_schema(self, asset: AssetRef) -> SchemaSnapshot:
        schema_name, table_name = self._split_name(asset.qualified_name)
        rows = self._query_dicts(
            """
            SELECT a.attname AS column_name,
                   format_type(a.atttypid, a.atttypmod) AS data_type,
                   NOT a.attnotnull AS is_nullable,
                   a.attnum AS ordinal_position
            FROM pg_catalog.pg_attribute a
            JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = %s AND c.relname = %s AND a.attnum > 0 AND NOT a.attisdropped
            ORDER BY a.attnum
            """,
            [schema_name, table_name],
            timeout=20,
        )
        if not rows:
            raise ConnectorNotFoundError(
                f"Asset '{asset.qualified_name}' was not found or has no columns",
                code="asset_not_found",
            )
        columns = [
            SchemaColumn(
                name=str(r["column_name"]),
                data_type=str(r["data_type"]),
                type_category=categorize_type(str(r["data_type"])),
                is_nullable=bool(r["is_nullable"]),
                ordinal_position=int(r["ordinal_position"]),
            )
            for r in rows
        ]
        return new_schema_snapshot(columns)

    def _size_bytes(self, asset: AssetRef) -> int | None:
        try:
            rows = self._query_dicts(
                "SELECT pg_total_relation_size(%s::regclass) AS size_bytes",
                [self._table_sql(asset)],
                timeout=10,
            )
            if rows and rows[0].get("size_bytes") is not None:
                return int(rows[0]["size_bytes"])
        except ConnectorError:
            return None
        return None

    def profile(self, asset: AssetRef, options: ProfileOptions) -> ProfileResult:
        schema = self.inspect_schema(asset)
        from_sql = self._table_sql(asset)
        size_bytes = self._size_bytes(asset)

        def execute(sql: str, params: Sequence[Any], timeout: float) -> list[dict[str, Any]]:
            return self._query_dicts(sql, params, timeout)

        return run_profile_pipeline(
            dialect=self.dialect,
            execute=execute,
            source_sql=from_sql,
            schema=schema,
            options=options,
            connector_name="postgres",
            size_bytes=size_bytes,
        )

    def from_clause_for(self, qualified_name: str) -> str:
        return self._table_sql(AssetRef(qualified_name=qualified_name))

    def execute_check(
        self, asset: AssetRef, check: CompiledCheck, options: ExecutionOptions
    ) -> CheckOutcome:
        started = time.perf_counter()
        timeout = min(options.timeout_seconds, check.timeout_seconds)
        rule = check.rule_type
        from_sql = self._table_sql(asset)

        def elapsed() -> int:
            return int((time.perf_counter() - started) * 1000)

        try:
            if rule in SCHEMA_RULES:
                schema = self.inspect_schema(asset)
                outcome = evaluate_schema_rule(rule, check.params, schema)
            elif rule in DRIFT_RULES:
                outcome = run_distribution_drift_queries(
                    self.dialect,
                    lambda sql, params, t: self._query_dicts(sql, params, t),
                    from_sql,
                    check.params,
                    timeout,
                )
            elif rule == "referential_integrity":
                ref_asset = check.params.get("references_asset")
                if not isinstance(ref_asset, str):
                    outcome = CheckOutcome(
                        status=CheckStatus.ERROR,
                        error_code="invalid_rule",
                        message="Rule parameter 'references_asset' is missing",
                    )
                else:
                    try:
                        ref_from = self.from_clause_for(ref_asset)
                    except ConnectorError as exc:
                        outcome = CheckOutcome(
                            status=CheckStatus.ERROR,
                            error_code="reference_not_found",
                            message=f"Referenced asset '{ref_asset}' could not be resolved: {exc.message}",
                        )
                    else:
                        sql = build_referential_query(
                            self.dialect, from_sql, ref_from, check.params
                        )
                        rows = self._query_dicts(sql, [], timeout)
                        outcome = evaluate_referential_row(check.params, rows[0] if rows else {})
            elif rule in AGGREGATE_RULES or rule in ANOMALY_METRIC_RULES:
                sql, params = build_metric_query(rule, check.params, self.dialect, from_sql)
                rows = self._query_dicts(sql, params, timeout)
                row = rows[0] if rows else {}
                if rule in ANOMALY_METRIC_RULES:
                    outcome = evaluate_anomaly_metric_row(rule, check.params, row)
                else:
                    outcome = evaluate_metric_row(rule, check.params, row)
            else:
                return CheckOutcome(
                    status=CheckStatus.ERROR,
                    error_code="unsupported_rule",
                    message=f"Rule '{rule}' is not supported by the PostgreSQL connector.",
                    duration_ms=elapsed(),
                )
        except ConnectorTimeoutError:
            return CheckOutcome(
                status=CheckStatus.ERROR,
                error_code="check_timeout",
                message="Check timed out at the source.",
                duration_ms=elapsed(),
            )
        except ConnectorTransientError:
            raise
        except ConnectorNotFoundError:
            raise
        except RuleEvaluationError as exc:
            return CheckOutcome(
                status=CheckStatus.ERROR,
                error_code="invalid_comparison",
                message=str(exc),
                duration_ms=elapsed(),
            )
        except ConnectorPermanentError as exc:
            if exc.code in {"invalid_rule", "unsupported_rule", "query_failed"}:
                return CheckOutcome(
                    status=CheckStatus.ERROR,
                    error_code=exc.code,
                    message=exc.message,
                    duration_ms=elapsed(),
                )
            raise
        except (
            pg_errors.UndefinedColumn,
            pg_errors.UndefinedTable,
            pg_errors.UndefinedFunction,
            pg_errors.DatatypeMismatch,
            pg_errors.InvalidTextRepresentation,
            pg_errors.GroupingError,
            pg_errors.SyntaxError,
            pg_errors.InvalidParameterValue,
            pg_errors.NumericValueOutOfRange,
        ) as exc:
            return CheckOutcome(
                status=CheckStatus.ERROR,
                error_code="query_failed",
                message=f"Query failed: {_safe_pg_message(exc)}",
                duration_ms=elapsed(),
            )
        except psycopg.Error as exc:
            return CheckOutcome(
                status=CheckStatus.ERROR,
                error_code="query_failed",
                message=f"Query failed: {_safe_pg_message(exc)}",
                duration_ms=elapsed(),
            )
        outcome.duration_ms = elapsed()
        return outcome
