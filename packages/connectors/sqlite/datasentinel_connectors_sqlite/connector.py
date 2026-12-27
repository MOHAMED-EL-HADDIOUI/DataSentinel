"""Read-only SQLite connector built on the Python standard library.

SQLite has no built-in ``STDDEV_SAMP``/quantile aggregate or ``regexp`` function,
so those are registered on the connection. The shared profiler/rule SQL uses
``LEAST``/``GREATEST`` and ``random() < p`` sampling, which are rewritten to
SQLite equivalents at execution time (scalar ``min``/``max`` and a scaled
``abs(random())`` predicate). No data leaves the SQLite file: opened with
``mode=ro`` plus ``PRAGMA query_only`` and confined to allowed file roots.
"""

from __future__ import annotations

import contextlib
import re
import sqlite3
import statistics
import threading
import time
import urllib.parse
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from datasentinel_connectors_base.dialect import SQLiteDialect
from datasentinel_connectors_base.errors import (
    ConnectorError,
    ConnectorNotFoundError,
    ConnectorPermanentError,
    ConnectorTimeoutError,
    ConnectorUnsafeError,
)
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

_RANDOM_RE = re.compile(r"random\(\)\s*<\s*([0-9]*\.?[0-9]+)")


def _regexp(pattern: Any, value: Any) -> int:
    if value is None or pattern is None:
        return 0
    try:
        return 1 if re.search(str(pattern), str(value)) else 0
    except re.error:
        return 0


class _StddevSamp:
    def __init__(self) -> None:
        self.values: list[float] = []

    def step(self, value: Any) -> None:
        if value is not None:
            with contextlib.suppress(TypeError, ValueError):
                self.values.append(float(value))

    def finalize(self) -> float | None:
        if len(self.values) < 2:
            return None
        return statistics.stdev(self.values)


class _QuantileCont:
    def __init__(self) -> None:
        self.values: list[float] = []
        self.q: float = 0.5

    def step(self, value: Any, q: Any = 0.5) -> None:
        with contextlib.suppress(TypeError, ValueError):
            self.q = float(q)
        if value is not None:
            with contextlib.suppress(TypeError, ValueError):
                self.values.append(float(value))

    def finalize(self) -> float | None:
        if not self.values:
            return None
        ordered = sorted(self.values)
        if len(ordered) == 1:
            return ordered[0]
        pos = (len(ordered) - 1) * self.q
        lower = int(pos)
        upper = min(lower + 1, len(ordered) - 1)
        frac = pos - lower
        return ordered[lower] * (1 - frac) + ordered[upper] * frac


def _safe_message(exc: Exception) -> str:
    text = str(exc).strip().splitlines()[0] if str(exc).strip() else exc.__class__.__name__
    return text[:240]


def _resolve_sqlite_path(raw: str, allowed_roots: Sequence[str | Path]) -> Path:
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        raise ConnectorPermanentError("SQLite source requires a 'path'", code="invalid_config")
    try:
        resolved = Path(raw).resolve(strict=True)
    except FileNotFoundError as exc:
        raise ConnectorNotFoundError(
            "SQLite database file not found", code="file_not_found"
        ) from exc
    except OSError as exc:
        raise ConnectorUnsafeError("Configured path cannot be resolved") from exc
    if not resolved.is_file():
        raise ConnectorPermanentError("SQLite source 'path' must be a file", code="invalid_config")
    roots = [Path(r).resolve() for r in allowed_roots if str(r).strip()]
    for allowed in roots:
        if resolved == allowed or allowed in resolved.parents:
            return resolved
    raise ConnectorUnsafeError(
        "Path is outside the directories allowed for local file sources "
        "(configure DATASENTINEL_ALLOWED_FILE_ROOTS)",
        code="path_not_allowed",
    )


class SQLiteConnector:
    """Read-only connector for a local SQLite database file.

    Config: ``{"path": "<file within allowed_file_roots>"}``. The file is
    opened with SQLite ``mode=ro`` and ``PRAGMA query_only=ON``.
    """

    dialect = SQLiteDialect()

    def __init__(self, config: dict[str, Any], allowed_file_roots: Sequence[str | Path]) -> None:
        path_value = config.get("path")
        if not isinstance(path_value, str) or not path_value.strip():
            raise ConnectorPermanentError("SQLite source requires a 'path'", code="invalid_config")
        self.path = _resolve_sqlite_path(path_value, allowed_file_roots)
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.Lock()
        self._deadline: float | None = None
        self._interrupted = False

    # -- connection / execution -------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            uri = "file:" + urllib.parse.quote(str(self.path)) + "?mode=ro"
            try:
                conn = sqlite3.connect(
                    uri, uri=True, timeout=10.0, check_same_thread=False, isolation_level=None
                )
            except sqlite3.Error as exc:
                raise ConnectorPermanentError(
                    f"Unable to open SQLite database: {_safe_message(exc)}",
                    code="connect_failed",
                ) from exc
            conn.create_function("regexp", 2, _regexp)
            conn.create_aggregate("stddev_samp", 1, _StddevSamp)  # type: ignore[arg-type]
            conn.create_aggregate("quantile_cont", 2, _QuantileCont)  # type: ignore[arg-type]
            # Disable SQLite's double-quoted-string fallback so unknown
            # identifiers error instead of silently becoming string literals.
            for _config in (
                getattr(sqlite3, "SQLITE_DBCONFIG_DQS_DML", None),
                getattr(sqlite3, "SQLITE_DBCONFIG_DQS_DDL", None),
            ):
                if _config is not None:
                    with contextlib.suppress(sqlite3.Error):
                        conn.setconfig(_config, False)
            conn.execute("PRAGMA query_only = ON")
            self._conn = conn
        return self._conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
        self._deadline = None

    @staticmethod
    def _adapt_sql(sql: str) -> str:
        adapted = sql.replace("LEAST(", "min(").replace("GREATEST(", "max(")
        return _RANDOM_RE.sub(
            lambda m: f"(abs(random()) % 1000000) < {float(m.group(1)) * 1000000:.3f}",
            adapted,
        )

    def _query_dicts(
        self, sql: str, params: Sequence[Any] = (), timeout: float = 30.0
    ) -> list[dict[str, Any]]:
        conn = self._connect()
        adapted = self._adapt_sql(sql)
        self._interrupted = False
        self._deadline = time.monotonic() + max(timeout, 0.001)

        def _progress() -> int:
            if self._deadline is not None and time.monotonic() > self._deadline:
                self._interrupted = True
                return 1
            return 0

        with self._lock:
            conn.set_progress_handler(_progress, 1000)
            try:
                cursor = conn.execute(adapted, list(params))
                rows = cursor.fetchall()
                columns = [d[0] for d in (cursor.description or [])]
            except sqlite3.Error as exc:
                self._deadline = None
                conn.set_progress_handler(None, 0)
                if self._interrupted or "interrupted" in str(exc).lower():
                    raise ConnectorTimeoutError(
                        "Query timed out at the source", code="query_timeout"
                    ) from exc
                raise ConnectorPermanentError(
                    f"Query failed: {_safe_message(exc)}", code="query_failed"
                ) from exc
            finally:
                self._deadline = None
                conn.set_progress_handler(None, 0)
        return [dict(zip(columns, row, strict=False)) for row in rows]

    # -- protocol ---------------------------------------------------------------
    def get_capabilities(self) -> ConnectorCapabilities:
        return ConnectorCapabilities(
            source_type=SourceType.SQLITE,
            sql_pushdown=True,
            sampling=True,
            approximate_distinct=False,
            read_only_transactions=True,
            query_cancellation=True,
            schema_inspection=True,
            profile_strategies=["FULL", "SAMPLE"],
            check_rules=sorted(SUPPORTED_RULES),
            notes=(
                "SQLite database opened read-only (mode=ro, query_only). "
                "Sampling uses a scaled abs(random()) predicate; regexp checks use "
                "Python re semantics via a registered function."
            ),
        )

    def test_connection(self) -> ConnectionTestResult:
        started = time.perf_counter()
        try:
            rows = self._query_dicts("SELECT sqlite_version() AS version", timeout=10)
            version = str(rows[0]["version"]) if rows else None
        except ConnectorPermanentError as exc:
            return ConnectionTestResult(
                ok=False,
                message=exc.message,
                latency_ms=int((time.perf_counter() - started) * 1000),
                capabilities=self.get_capabilities(),
            )
        return ConnectionTestResult(
            ok=True,
            message="Connected to SQLite database (read-only)",
            latency_ms=int((time.perf_counter() - started) * 1000),
            server_version=(version or "")[:120] or None,
            capabilities=self.get_capabilities(),
        )

    def _table_sql(self, asset: AssetRef) -> str:
        name = asset.qualified_name
        if not name:
            raise ConnectorPermanentError("Invalid qualified asset name", code="invalid_asset")
        return self.dialect.quote_ident(name)

    def discover_assets(self) -> list[DiscoveredAsset]:
        rows = self._query_dicts(
            "SELECT name, type FROM sqlite_master "
            "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' ORDER BY name",
            timeout=20,
        )
        assets: list[DiscoveredAsset] = []
        for row in rows:
            name = str(row["name"])
            asset_type = "view" if str(row["type"]) == "view" else "table"
            ref = AssetRef(qualified_name=name, namespace=None, asset_type=asset_type)
            try:
                snapshot = self.inspect_schema(ref)
            except ConnectorPermanentError:
                snapshot = None
            assets.append(
                DiscoveredAsset(
                    qualified_name=name,
                    namespace=None,
                    asset_type=asset_type,
                    schema_snapshot=snapshot,
                )
            )
        return assets

    def inspect_schema(self, asset: AssetRef) -> SchemaSnapshot:
        quoted = self.dialect.quote_ident(asset.qualified_name)
        rows = self._query_dicts(f"PRAGMA table_info({quoted})", timeout=20)
        if not rows:
            raise ConnectorNotFoundError(
                f"Asset '{asset.qualified_name}' was not found or cannot be described",
                code="asset_not_found",
            )
        columns = [
            SchemaColumn(
                name=str(r["name"]),
                data_type=str(r.get("type") or "BLOB"),
                type_category=categorize_type(str(r.get("type") or "BLOB")),
                is_nullable=not bool(r.get("notnull")),
                ordinal_position=int(r.get("cid", idx)),
            )
            for idx, r in enumerate(rows)
        ]
        return new_schema_snapshot(columns)

    def profile(self, asset: AssetRef, options: ProfileOptions) -> ProfileResult:
        schema = self.inspect_schema(asset)
        size_bytes: int | None = None
        try:
            size_bytes = self.path.stat().st_size
        except OSError:
            size_bytes = None

        def execute(sql: str, params: Sequence[Any], timeout: float) -> list[dict[str, Any]]:
            return self._query_dicts(sql, params, timeout)

        return run_profile_pipeline(
            dialect=self.dialect,
            execute=execute,
            source_sql=self._table_sql(asset),
            schema=schema,
            options=options,
            connector_name="sqlite",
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
                    message=f"Rule '{rule}' is not supported by the SQLite connector.",
                    duration_ms=elapsed(),
                )
        except ConnectorTimeoutError:
            return CheckOutcome(
                status=CheckStatus.ERROR,
                error_code="check_timeout",
                message="Check timed out at the source.",
                duration_ms=elapsed(),
            )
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
                    error_code="query_failed",
                    message=exc.message,
                    duration_ms=elapsed(),
                )
            raise
        outcome.duration_ms = elapsed()
        return outcome
