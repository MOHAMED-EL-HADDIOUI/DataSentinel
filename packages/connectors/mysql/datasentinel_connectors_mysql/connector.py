"""Read-only MySQL connector (PyMySQL) with SQL-pushdown profiling and checks.

The connector pins every TCP connection to the SSRF-validated IP address while
passing the configured hostname to PyMySQL so TLS hostname verification and SNI
still use the original host. Sessions force ``SET SESSION TRANSACTION READ ONLY``
(which also blocks DDL), run with a UTC session time zone and apply per-query
``max_execution_time`` timeouts. Only aggregate results leave the source.
"""

from __future__ import annotations

import contextlib
import socket
import ssl
import threading
import time
from collections.abc import Sequence
from typing import Any, Literal

import pymysql
from datasentinel_connectors_base.dialect import MySQLDialect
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
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

_QUERY_TIMEOUT_ERRNOS = frozenset({1317, 3024})
_CONNECTION_LOST_ERRNOS = frozenset({2006, 2013, 2014, 2055})
_CONNECT_TRANSIENT_ERRNOS = frozenset({1040, 1203, 2002, 2003, 2005, 2006, 2013, 2026})


class MySQLConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = Field(min_length=1, max_length=253)
    port: int = Field(default=3306, ge=1, le=65535)
    database: str = Field(min_length=1, max_length=128)
    user: str = Field(min_length=1, max_length=128)
    sslmode: Literal["disable", "prefer", "require", "verify-ca", "verify-full"] = "prefer"
    ssl_ca: str | None = Field(default=None, max_length=4096)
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

    @field_validator("ssl_ca")
    @classmethod
    def _clean_ssl_ca(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            return None
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("ssl_ca must be a certificate file path")
        return value


def _mysql_errno(exc: BaseException) -> int | None:
    if exc.args and isinstance(exc.args[0], int):
        return int(exc.args[0])
    return None


def _safe_mysql_message(exc: BaseException, *, secret: str = "") -> str:
    raw = str(exc).strip()
    text = raw.splitlines()[0] if raw else exc.__class__.__name__
    if secret:
        text = text.replace(secret, "***")
    return text[:240]


def _mysql_ssl_kwargs(config: MySQLConfig) -> dict[str, Any]:
    if config.sslmode == "disable":
        return {"ssl_disabled": True}
    if config.sslmode == "prefer":
        # PyMySQL's default PREFERRED mode upgrades to TLS when supported and
        # falls back to plaintext otherwise.
        return {}
    try:
        context = (
            ssl.create_default_context(cafile=config.ssl_ca)
            if config.ssl_ca
            else ssl.create_default_context()
        )
    except (OSError, ssl.SSLError) as exc:
        raise ConnectorPermanentError(
            "MySQL TLS CA certificate could not be loaded", code="invalid_config"
        ) from exc
    # Match PyMySQL's handling of MySQL auto-generated self-signed certificates.
    context.verify_flags &= ~ssl.VERIFY_X509_STRICT
    if config.sslmode == "require":
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    elif config.sslmode == "verify-ca":
        context.check_hostname = False
        context.verify_mode = ssl.CERT_REQUIRED
    else:
        context.check_hostname = True
        context.verify_mode = ssl.CERT_REQUIRED
    return {"ssl": context}


class MySQLConnector:
    """Read-only MySQL connector.

    Config (safe): host, port, database, user, sslmode, optional ssl_ca.
    Secret: ``{"password": "..."}``. Passwords are never included in errors.
    """

    dialect = MySQLDialect()

    def __init__(
        self,
        config: dict[str, Any],
        secret: dict[str, Any] | None,
        *,
        allow_private_hosts: bool = False,
        statement_timeout_ms: int = 15000,
    ) -> None:
        try:
            self.config = MySQLConfig.model_validate(config)
        except ValidationError as exc:
            raise ConnectorPermanentError(
                "Invalid MySQL source configuration: "
                + "; ".join(
                    f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:3]
                ),
                code="invalid_config",
            ) from exc
        self._password = str((secret or {}).get("password") or "")
        self.allow_private_hosts = allow_private_hosts
        self.statement_timeout_ms = int(statement_timeout_ms)
        self._conn: Any = None
        self._lock = threading.RLock()

    def get_capabilities(self) -> ConnectorCapabilities:
        return ConnectorCapabilities(
            source_type=SourceType.MYSQL,
            sql_pushdown=True,
            sampling=True,
            approximate_distinct=False,
            read_only_transactions=True,
            query_cancellation=True,
            schema_inspection=True,
            profile_strategies=["FULL", "SAMPLE"],
            check_rules=sorted(SUPPORTED_RULES),
            notes=(
                "Best-effort read-only session (SET SESSION TRANSACTION READ ONLY) with "
                "per-query max_execution_time; use a SELECT-only account as the security "
                "boundary. SAMPLE uses Bernoulli RAND() sampling and is labelled approximate; "
                "numeric quantiles are computed server-side in the same query with window "
                "functions."
            ),
        )

    def _connect(self) -> Any:
        with self._lock:
            if self._conn is not None and self._conn.open:
                return self._conn
            cfg = self.config
            ip = validate_source_host(
                cfg.host, cfg.port, allow_private_hosts=self.allow_private_hosts
            )
            ssl_kwargs = _mysql_ssl_kwargs(cfg)
            sock: socket.socket | None = None
            conn: Any = None
            try:
                sock = socket.create_connection((ip, cfg.port), timeout=cfg.connect_timeout_seconds)
                conn = pymysql.connect(
                    host=cfg.host,
                    port=cfg.port,
                    user=cfg.user,
                    password=self._password,
                    database=cfg.database,
                    charset="utf8mb4",
                    connect_timeout=cfg.connect_timeout_seconds,
                    autocommit=True,
                    defer_connect=True,
                    program_name="datasentinel",
                    **ssl_kwargs,
                )
                conn.connect(sock=sock)
                sock = None
                self._configure_session(conn)
            except ConnectorError:
                self._discard_connection(conn, sock)
                raise
            except pymysql.MySQLError as exc:
                self._discard_connection(conn, sock)
                message = str(exc).lower()
                if _mysql_errno(exc) == 1045 or "access denied for user" in message:
                    raise ConnectorAuthError(
                        "MySQL authentication failed", code="auth_failed"
                    ) from exc
                if _mysql_errno(exc) == 1044:
                    raise ConnectorAuthError(
                        "MySQL authentication was denied", code="auth_failed"
                    ) from exc
                if _mysql_errno(exc) == 1049:
                    raise ConnectorPermanentError(
                        "Configured MySQL database does not exist", code="database_not_found"
                    ) from exc
                if (
                    _mysql_errno(exc) == 2026
                    or "ssl is required" in message
                    or "certificate verify failed" in message
                    or "ssl:" in message
                ):
                    raise ConnectorPermanentError(
                        "MySQL TLS connection or certificate verification failed",
                        code="tls_failed",
                    ) from exc
                if _mysql_errno(exc) in _CONNECT_TRANSIENT_ERRNOS or isinstance(
                    exc, pymysql.err.OperationalError
                ):
                    raise ConnectorTransientError(
                        "Could not connect to MySQL: "
                        + _safe_mysql_message(exc, secret=self._password),
                        code="connect_failed",
                    ) from exc
                raise ConnectorPermanentError(
                    "Could not connect to MySQL: "
                    + _safe_mysql_message(exc, secret=self._password),
                    code="connect_failed",
                ) from exc
            except ssl.SSLError as exc:
                self._discard_connection(conn, sock)
                raise ConnectorPermanentError(
                    "MySQL TLS verification failed", code="tls_failed"
                ) from exc
            except OSError as exc:
                self._discard_connection(conn, sock)
                raise ConnectorTransientError(
                    "Could not connect to MySQL: "
                    + _safe_mysql_message(exc, secret=self._password),
                    code="connect_failed",
                ) from exc
            self._conn = conn
            return conn

    @staticmethod
    def _discard_connection(conn: Any, sock: socket.socket | None) -> None:
        if conn is not None:
            with contextlib.suppress(Exception):
                conn.close()
        if sock is not None:
            with contextlib.suppress(Exception):
                sock.close()

    def _configure_session(self, conn: Any) -> None:
        try:
            with conn.cursor() as cur:
                cur.execute("SET SESSION TRANSACTION READ ONLY")
                cur.execute("SET SESSION time_zone = '+00:00'")
                cur.execute("SET SESSION max_execution_time = %s", [int(self.statement_timeout_ms)])
        except pymysql.MySQLError as exc:
            raise ConnectorTransientError(
                "Failed to initialise read-only MySQL session", code="session_init"
            ) from exc

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                with contextlib.suppress(Exception):
                    self._conn.close()
            self._conn = None

    def _query_dicts(
        self, sql: str, params: Sequence[Any] = (), timeout: float | None = None
    ) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            timeout_seconds = timeout if timeout is not None else self.statement_timeout_ms / 1000.0
            timeout_ms = max(100, min(int(timeout_seconds * 1000), 600_000))
            try:
                with conn.cursor() as cur:
                    cur.execute("SET SESSION max_execution_time = %s", [timeout_ms])
                    if params:
                        cur.execute(sql, list(params))
                    else:
                        cur.execute(sql)
                    rows = cur.fetchall()
                    columns = [d[0] for d in (cur.description or [])]
            except pymysql.err.OperationalError as exc:
                errno = _mysql_errno(exc)
                message = str(exc).lower()
                if errno in _QUERY_TIMEOUT_ERRNOS or "maximum statement execution time" in message:
                    raise ConnectorTimeoutError(
                        "Query timed out at the source", code="query_timeout"
                    ) from exc
                if (
                    errno in _CONNECTION_LOST_ERRNOS
                    or "lost connection" in message
                    or "server has gone away" in message
                ):
                    self.close()
                    raise ConnectorTransientError(
                        "MySQL connection error: "
                        + _safe_mysql_message(exc, secret=self._password),
                        code="connection_lost",
                    ) from exc
                raise ConnectorPermanentError(
                    "Query failed: " + _safe_mysql_message(exc, secret=self._password),
                    code="query_failed",
                ) from exc
            except pymysql.err.InterfaceError as exc:
                self.close()
                raise ConnectorTransientError(
                    "MySQL connection error: " + _safe_mysql_message(exc, secret=self._password),
                    code="connection_lost",
                ) from exc
            except pymysql.MySQLError as exc:
                raise ConnectorPermanentError(
                    "Query failed: " + _safe_mysql_message(exc, secret=self._password),
                    code="query_failed",
                ) from exc
            return [dict(zip(columns, row, strict=False)) for row in rows]

    # -- protocol ---------------------------------------------------------------
    def test_connection(self) -> ConnectionTestResult:
        started = time.perf_counter()
        try:
            rows = self._query_dicts("SELECT DATABASE() AS db, VERSION() AS version", timeout=10)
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
            message="Connected to MySQL (read-only session)",
            latency_ms=int((time.perf_counter() - started) * 1000),
            server_version=(version or "")[:160] or None,
            capabilities=self.get_capabilities(),
        )

    def _split_name(self, qualified_name: str) -> tuple[str, str]:
        if "." not in qualified_name:
            raise ConnectorPermanentError(
                "MySQL assets use fully qualified names like database.table",
                code="invalid_asset",
            )
        schema, table = qualified_name.split(".", 1)
        if not schema or not table:
            raise ConnectorPermanentError("Invalid qualified asset name", code="invalid_asset")
        if schema.casefold() != self.config.database.casefold():
            raise ConnectorPermanentError(
                f"MySQL asset '{qualified_name}' is outside the configured database",
                code="invalid_asset",
            )
        return schema, table

    def _table_sql(self, asset: AssetRef) -> str:
        _schema, table = self._split_name(asset.qualified_name)
        return self.dialect.qualified([self.config.database, table])

    def discover_assets(self) -> list[DiscoveredAsset]:
        rows = self._query_dicts(
            """
            SELECT TABLE_NAME AS table_name, TABLE_TYPE AS table_type
            FROM information_schema.tables
            WHERE table_schema = %s AND table_type IN ('BASE TABLE', 'VIEW')
            ORDER BY table_name
            """,
            [self.config.database],
            timeout=20,
        )
        assets: list[DiscoveredAsset] = []
        for row in rows:
            table = str(row["table_name"])
            qualified = f"{self.config.database}.{table}"
            asset_type = "view" if str(row["table_type"]).upper() == "VIEW" else "table"
            ref = AssetRef(
                qualified_name=qualified, namespace=self.config.database, asset_type=asset_type
            )
            try:
                snapshot = self.inspect_schema(ref)
            except ConnectorError:
                snapshot = None
            assets.append(
                DiscoveredAsset(
                    namespace=self.config.database,
                    qualified_name=qualified,
                    asset_type=asset_type,
                    schema_snapshot=snapshot,
                )
            )
        return assets

    def inspect_schema(self, asset: AssetRef) -> SchemaSnapshot:
        _schema_name, table_name = self._split_name(asset.qualified_name)
        rows = self._query_dicts(
            """
            SELECT COLUMN_NAME AS column_name, COLUMN_TYPE AS column_type,
                   DATA_TYPE AS data_type, IS_NULLABLE AS is_nullable,
                   ORDINAL_POSITION AS ordinal_position
            FROM information_schema.columns
            WHERE table_schema = %s AND table_name = %s
            ORDER BY ordinal_position
            """,
            [self.config.database, table_name],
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
                data_type=str(r["column_type"]),
                type_category=categorize_type(str(r["data_type"])),
                is_nullable=str(r["is_nullable"]).upper() == "YES",
                ordinal_position=int(r["ordinal_position"]),
            )
            for r in rows
        ]
        return new_schema_snapshot(columns)

    def _size_bytes(self, asset: AssetRef) -> int | None:
        _schema, table = self._split_name(asset.qualified_name)
        try:
            rows = self._query_dicts(
                """
                SELECT DATA_LENGTH AS data_length, INDEX_LENGTH AS index_length
                FROM information_schema.tables
                WHERE table_schema = %s AND table_name = %s
                """,
                [self.config.database, table],
                timeout=10,
            )
            if rows:
                data_length = rows[0].get("data_length")
                index_length = rows[0].get("index_length")
                if data_length is not None or index_length is not None:
                    return int(data_length or 0) + int(index_length or 0)
        except ConnectorError:
            return None
        return None

    def profile(self, asset: AssetRef, options: ProfileOptions) -> ProfileResult:
        schema = self.inspect_schema(asset)
        size_bytes = self._size_bytes(asset)

        def execute(sql: str, params: Sequence[Any], timeout: float) -> list[dict[str, Any]]:
            return self._query_dicts(sql, params, timeout)

        return run_profile_pipeline(
            dialect=self.dialect,
            execute=execute,
            source_sql=self._table_sql(asset),
            schema=schema,
            options=options,
            connector_name="mysql",
            size_bytes=size_bytes,
        )

    def from_clause_for(self, qualified_name: str) -> str:
        # Validate existence so missing referenced assets surface as
        # reference_not_found instead of a generic query failure.
        self.inspect_schema(AssetRef(qualified_name=qualified_name))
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
                            message=(
                                f"Referenced asset '{ref_asset}' could not be resolved: "
                                f"{exc.message}"
                            ),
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
                    message=f"Rule '{rule}' is not supported by the MySQL connector.",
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
        outcome.duration_ms = elapsed()
        return outcome
