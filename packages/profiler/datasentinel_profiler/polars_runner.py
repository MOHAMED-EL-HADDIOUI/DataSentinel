"""Polars-backed profiling for local CSV/Parquet files.

This is an optional execution engine (``engine: polars`` in a file source config)
that computes the same privacy-safe aggregates as the SQL pushdown pipeline in a
single multi-column lazy scan, plus one lazy query per numeric histogram and one
per opt-in top-values column. Only aggregate scalars leave Polars; raw rows are
never stored. DuckDB remains the default engine for files (and the only engine
for JSON Lines and for check execution).
"""

from __future__ import annotations

import time
from typing import Any

import polars as pl
from datasentinel_connectors_base.errors import ConnectorPermanentError
from datasentinel_connectors_base.models import (
    ColumnProfile,
    ProfileOptions,
    ProfileResult,
    SchemaColumn,
    SchemaSnapshot,
    to_jsonable,
)

from datasentinel_profiler.sql import NUMERIC_CATEGORIES, QUANTILES, column_query_kind
from datasentinel_profiler.stats import build_column_profile, build_table_profile

HISTOGRAM_BINS = 10


def _normalize_expr(column: SchemaColumn, dtype: pl.DataType) -> pl.Expr:
    col = pl.col(column.name)
    category = column.type_category
    if category == "integer":
        return col if dtype == pl.Int64 else col.cast(pl.Int64, strict=False)
    if category in {"float", "decimal"}:
        return col if dtype == pl.Float64 else col.cast(pl.Float64, strict=False)
    if category == "string":
        return col if dtype == pl.String else col.cast(pl.String, strict=False)
    if category == "boolean":
        return col if dtype == pl.Boolean else col.cast(pl.Boolean, strict=False)
    if category == "date":
        if dtype == pl.String:
            return col.str.to_date(strict=False)
        return col if dtype == pl.Date else col.cast(pl.Date, strict=False)
    if category == "timestamp":
        if dtype == pl.String:
            return col.str.to_datetime(strict=False, time_zone="UTC")
        if dtype == pl.Date:
            return col.cast(pl.Datetime)
        return col
    return col


def _min_max_expr(column: SchemaColumn) -> tuple[pl.Expr, pl.Expr]:
    col = pl.col(column.name)
    if column.type_category in {"integer", "float", "decimal", "string", "date", "timestamp"}:
        return col.min(), col.max()
    text = col.cast(pl.String, strict=False)
    return text.min(), text.max()


def run_polars_profile(
    *,
    frame: pl.LazyFrame,
    schema: SchemaSnapshot,
    options: ProfileOptions,
    connector_name: str,
    size_bytes: int | None = None,
    sample_seed: int = 42,
) -> ProfileResult:
    """Profile a Polars LazyFrame and return the same models as the SQL pipeline."""
    started = time.perf_counter()
    is_exact = options.strategy != "SAMPLE"
    notes: list[str] = []
    if not is_exact:
        frac = max(min(options.sample_percent / 100.0, 1.0), 0.0001)
        try:
            sampled = frame.collect().sample(fraction=frac, seed=sample_seed, shuffle=False)
        except (pl.exceptions.PolarsError, OSError) as exc:
            raise ConnectorPermanentError(
                f"Polars could not sample local file: {str(exc).splitlines()[0][:200]}",
                code="query_failed",
            ) from exc
        frame = sampled.lazy()
        notes.append(
            f"Sampled profile: aggregates computed on a Polars random sample of "
            f"{options.sample_percent:g}% of rows (≈{sampled.height} rows, seed={sample_seed}); "
            "counts are approximate, not exact full-table results."
        )

    try:
        input_schema = frame.collect_schema()
    except (pl.exceptions.PolarsError, OSError) as exc:
        raise ConnectorPermanentError(
            f"Polars could not read local file: {str(exc).splitlines()[0][:200]}",
            code="query_failed",
        ) from exc
    for column in schema.columns:
        if input_schema.get(column.name) is None:
            raise ConnectorPermanentError(
                f"Column '{column.name}' is missing from the Polars scan", code="query_failed"
            )
    normalized = frame.select(
        [
            _normalize_expr(column, input_schema[column.name]).alias(column.name)
            for column in schema.columns
        ]
    )

    excluded = set(options.excluded_columns)
    included = [c for c in schema.columns if c.name not in excluded]
    exprs: list[pl.Expr] = [pl.len().alias("row_count")]
    for idx, column in enumerate(included):
        alias = f"c{idx}__"
        col = pl.col(column.name)
        min_expr, max_expr = _min_max_expr(column)
        exprs.extend(
            [
                col.count().alias(alias + "non_null"),
                col.drop_nulls().n_unique().alias(alias + "distinct"),
                min_expr.alias(alias + "min"),
                max_expr.alias(alias + "max"),
            ]
        )
        kind = column_query_kind(column)
        if kind == "numeric":
            as_float = col.cast(pl.Float64)
            exprs.append(as_float.mean().alias(alias + "mean"))
            exprs.append(as_float.std().alias(alias + "stddev"))
            for q in QUANTILES:
                exprs.append(
                    as_float.quantile(q, interpolation="linear").alias(
                        alias + "q_" + str(q).replace(".", "_")
                    )
                )
        elif kind == "string":
            lengths = pl.col(column.name).cast(pl.String).str.len_chars()
            exprs.append(lengths.min().alias(alias + "min_length"))
            exprs.append(lengths.max().alias(alias + "max_length"))
            exprs.append(lengths.cast(pl.Float64).mean().alias(alias + "avg_length"))

    try:
        agg_rows = normalized.select(exprs).collect().to_dicts()
    except (pl.exceptions.PolarsError, OSError) as exc:
        raise ConnectorPermanentError(
            f"Polars profiling query failed: {str(exc).splitlines()[0][:200]}",
            code="query_failed",
        ) from exc
    agg = agg_rows[0] if agg_rows else {}
    table_rows = int(agg.get("row_count") or 0)

    columns: list[ColumnProfile] = []
    for idx, column in enumerate(included):
        alias = f"c{idx}__"
        metrics: dict[str, Any] = {
            "row_count": table_rows,
            "non_null_count": agg.get(alias + "non_null"),
            "distinct_count": agg.get(alias + "distinct"),
            "min_value": agg.get(alias + "min"),
            "max_value": agg.get(alias + "max"),
        }
        kind = column_query_kind(column)
        if kind == "numeric":
            metrics["mean_value"] = agg.get(alias + "mean")
            metrics["stddev_value"] = agg.get(alias + "stddev")
            for q in QUANTILES:
                key = "q_" + str(q).replace(".", "_")
                metrics[key] = agg.get(alias + key)
        elif kind == "string":
            metrics["min_length"] = agg.get(alias + "min_length")
            metrics["max_length"] = agg.get(alias + "max_length")
            metrics["avg_length"] = agg.get(alias + "avg_length")

        histogram: list[dict[str, Any]] | None = None
        if column.type_category in NUMERIC_CATEGORIES:
            try:
                lo = float(metrics["min_value"]) if metrics.get("min_value") is not None else None
                hi = float(metrics["max_value"]) if metrics.get("max_value") is not None else None
            except (TypeError, ValueError):
                lo = hi = None
            if lo is not None and hi is not None and hi > lo:
                width = (hi - lo) / HISTOGRAM_BINS
                bucket = (
                    ((pl.col(column.name).cast(pl.Float64) - lo) / width)
                    .floor()
                    .clip(0, HISTOGRAM_BINS - 1)
                    .cast(pl.Int64)
                    .alias("bucket")
                )
                try:
                    hrows = (
                        normalized.filter(pl.col(column.name).is_not_null())
                        .select(bucket)
                        .group_by("bucket")
                        .len()
                        .collect()
                        .to_dicts()
                    )
                except (pl.exceptions.PolarsError, OSError) as exc:
                    raise ConnectorPermanentError(
                        f"Polars histogram query failed: {str(exc).splitlines()[0][:200]}",
                        code="query_failed",
                    ) from exc
                by_bucket = {
                    int(r["bucket"]): int(r["len"]) for r in hrows if r.get("bucket") is not None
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
            limit = max(1, min(int(options.top_values_limit), 20))
            try:
                trows = (
                    normalized.select(pl.col(column.name).cast(pl.String).alias("value"))
                    .drop_nulls()
                    .group_by("value")
                    .len()
                    .rename({"len": "count"})
                    .sort(["count", "value"], descending=[True, False])
                    .head(limit)
                    .collect()
                    .to_dicts()
                )
            except (pl.exceptions.PolarsError, OSError) as exc:
                raise ConnectorPermanentError(
                    f"Polars top-values query failed: {str(exc).splitlines()[0][:200]}",
                    code="query_failed",
                ) from exc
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
        notes=notes,
    )
    return ProfileResult(schema_snapshot=schema, table=table, distinct_approximate=False)
