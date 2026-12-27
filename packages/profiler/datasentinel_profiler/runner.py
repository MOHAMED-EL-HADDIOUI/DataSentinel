from __future__ import annotations

import math
import re
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from datasentinel_connectors_base.dialect import SqlDialect
from datasentinel_connectors_base.errors import ConnectorPermanentError
from datasentinel_connectors_base.models import (
    ColumnProfile,
    ProfileOptions,
    ProfileResult,
    SchemaSnapshot,
    to_jsonable,
)

from datasentinel_profiler.sql import (
    NUMERIC_CATEGORIES,
    histogram_query,
    profile_column_query,
    table_count_query,
    top_values_query,
)
from datasentinel_profiler.stats import build_column_profile, build_table_profile

QueryExecutor = Callable[[str, Sequence[Any], float], list[dict[str, Any]]]
HISTOGRAM_BINS = 10

_INCREMENTAL_CATEGORIES = NUMERIC_CATEGORIES | {"date", "timestamp"}
_NUMERIC_LITERAL_RE = re.compile(r"^-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$")


def _incremental_predicate(
    schema: SchemaSnapshot, column_name: str, since: Any, dialect: SqlDialect
) -> str:
    """Build a typed ``column > watermark`` predicate with a validated literal.

    Comparisons are typed (never raw text comparison) so timestamp separator
    formats (`T` vs space) cannot skew window membership.
    """
    column = next((c for c in schema.columns if c.name == column_name), None)
    if column is None:
        raise ConnectorPermanentError(
            f"Incremental column '{column_name}' does not exist in the asset schema",
            code="invalid_config",
        )
    if column.type_category not in _INCREMENTAL_CATEGORIES:
        raise ConnectorPermanentError(
            "Incremental column must be a numeric, date, or timestamp column",
            code="invalid_config",
        )
    quoted = dialect.quote_ident(column.name)
    if column.type_category in NUMERIC_CATEGORIES:
        try:
            numeric = float(since)  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise ConnectorPermanentError(
                "Incremental watermark must be numeric for a numeric column",
                code="invalid_config",
            ) from exc
        if not math.isfinite(numeric):
            raise ConnectorPermanentError(
                "Incremental watermark must be finite", code="invalid_config"
            )
        return f"{dialect.float_cast(quoted)} > {numeric!r}"
    text = str(since).strip()
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    date_only = "T" not in normalized and " " not in normalized
    try:
        parsed = datetime.fromisoformat(normalized if not date_only else normalized + "T00:00:00")
    except ValueError as exc:
        raise ConnectorPermanentError(
            "Incremental watermark must be an ISO-8601 date or timestamp for a temporal column",
            code="invalid_config",
        ) from exc
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    if date_only or column.type_category == "date":
        literal_text = parsed.date().isoformat()
        sql_type = "DATE"
    else:
        literal_text = parsed.isoformat(sep="T")
        sql_type = "TIMESTAMP"
    literal = "'" + literal_text.replace("'", "''") + "'"
    if dialect.name == "sqlite":
        fn = "date" if sql_type == "DATE" else "datetime"
        return f"{fn}({quoted}) > {fn}({literal})"
    if dialect.name == "mysql":
        cast_type = "DATE" if sql_type == "DATE" else "DATETIME"
        return f"CAST({quoted} AS {cast_type}) > CAST({literal} AS {cast_type})"
    if dialect.name in {"postgres", "duckdb"}:
        return f"CAST({quoted} AS {sql_type}) > CAST({literal} AS {sql_type})"
    return f"{quoted} > {literal}"


def run_profile_pipeline(
    *,
    dialect: SqlDialect,
    execute: QueryExecutor,
    source_sql: str,
    schema: SchemaSnapshot,
    options: ProfileOptions,
    connector_name: str,
    size_bytes: int | None = None,
) -> ProfileResult:
    """Execute aggregate profile queries at the source and assemble the profile.

    Only aggregates leave the source; no raw rows are fetched. When strategy is
    SAMPLE, each aggregate runs over an independent Bernoulli sample and every
    resulting metric is explicitly marked approximate (``is_exact=False``).
    When strategy is INCREMENTAL, aggregates cover only rows whose monotonic
    ``incremental_column`` exceeds the worker-injected ``incremental_since``
    watermark (exact over that window), and the result records the new
    watermark (max of the column over the full source).
    """
    started = time.perf_counter()
    is_exact = options.strategy != "SAMPLE"
    incremental_column: str | None = None
    incremental_watermark: str | None = None
    notes: list[str] = []
    if options.strategy == "SAMPLE":
        frac = max(min(options.sample_percent / 100.0, 1.0), 0.0001)
        predicate = dialect.sample_fraction_predicate()
        src = f"(SELECT * FROM {source_sql} WHERE {predicate}{frac:.6f}) AS sampled_source"
        notes.append(
            f"Sampled profile: each aggregate uses an independent Bernoulli sample of "
            f"{options.sample_percent:g}% of rows ({predicate}{options.sample_percent / 100:.4f}); "
            "counts are approximate, not exact full-table results."
        )
    elif options.strategy == "INCREMENTAL":
        column_name = options.incremental_column or ""
        if options.incremental_since is None:
            src = source_sql
            notes.append(
                f"Initial incremental profile on '{column_name}': all rows are included "
                "and the watermark is initialized to the current maximum."
            )
        else:
            predicate = _incremental_predicate(
                schema, column_name, options.incremental_since, dialect
            )
            src = f"(SELECT * FROM {source_sql} WHERE {predicate}) AS incremental_source"
            notes.append(
                f"Incremental profile on '{column_name}': only rows with "
                f"{column_name} > {options.incremental_since} are included; "
                "counts cover the new window only, not the full table."
            )
        incremental_column = column_name
    else:
        src = source_sql
    timeout = options.timeout_seconds

    count_rows = execute(table_count_query(dialect, src), [], timeout)
    table_rows = int(count_rows[0]["row_count"]) if count_rows else 0
    excluded = set(options.excluded_columns)
    columns: list[ColumnProfile] = []

    for column in schema.columns:
        if column.name in excluded:
            continue
        metrics_rows = execute(profile_column_query(dialect, src, column), [], timeout)
        metrics = dict(metrics_rows[0]) if metrics_rows else {}

        histogram: list[dict[str, Any]] | None = None
        if column.type_category in NUMERIC_CATEGORIES:
            try:
                lo = float(metrics["min_value"]) if metrics.get("min_value") is not None else None
                hi = float(metrics["max_value"]) if metrics.get("max_value") is not None else None
            except (TypeError, ValueError):
                lo = hi = None
            if lo is not None and hi is not None and hi > lo:
                hsql, hparams = histogram_query(dialect, src, column.name, lo, hi, HISTOGRAM_BINS)
                hrows = execute(hsql, hparams, timeout)
                width = (hi - lo) / HISTOGRAM_BINS
                by_bucket = {
                    int(r["bucket"]): int(r["count"]) for r in hrows if r.get("bucket") is not None
                }
                histogram = [
                    {
                        "lower": lo + i * width,
                        "upper": lo + (i + 1) * width,
                        "count": by_bucket.get(i, 0),
                    }
                    for i in range(HISTOGRAM_BINS)
                ]

        top_values: list[dict[str, Any]] | None = None
        if options.include_top_values:
            trows = execute(
                top_values_query(dialect, src, column.name, options.top_values_limit), [], timeout
            )
            top_values = [
                {"value": to_jsonable(r.get("value")), "count": int(r.get("count", 0))}
                for r in trows
            ]

        columns.append(
            build_column_profile(
                column,
                metrics,
                row_count_for_percentage=table_rows,
                histogram=histogram,
                top_values=top_values,
            )
        )

    if options.strategy == "INCREMENTAL" and incremental_column:
        column_obj = next((c for c in schema.columns if c.name == incremental_column), None)
        if column_obj is None:
            raise ConnectorPermanentError(
                f"Incremental column '{incremental_column}' does not exist in the asset schema",
                code="invalid_config",
            )
        quoted = dialect.quote_ident(column_obj.name)
        wm_rows = execute(f"SELECT MAX({quoted}) AS watermark FROM {source_sql}", [], timeout)
        raw_watermark = wm_rows[0].get("watermark") if wm_rows else None
        watermark_value = to_jsonable(raw_watermark)
        incremental_watermark = None if watermark_value is None else str(watermark_value)
        notes.append(
            f"Incremental watermark for '{incremental_column}' advanced to "
            f"{incremental_watermark if incremental_watermark is not None else '(empty source)'}; "
            "rows arriving later with older values will not be included in future windows."
        )

    duration_ms = int((time.perf_counter() - started) * 1000)
    table = build_table_profile(
        schema,
        row_count=table_rows,
        columns=columns,
        strategy=options.strategy,
        is_exact=is_exact,
        sample_percent=options.sample_percent if not is_exact else None,
        connector=connector_name,
        duration_ms=duration_ms,
        size_bytes=size_bytes,
        incremental_column=incremental_column,
        incremental_watermark=incremental_watermark,
        notes=notes,
    )
    return ProfileResult(schema_snapshot=schema, table=table)
