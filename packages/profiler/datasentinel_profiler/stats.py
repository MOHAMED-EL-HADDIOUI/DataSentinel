from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Literal

from datasentinel_connectors_base.models import (
    ColumnProfile,
    SchemaColumn,
    SchemaSnapshot,
    TableProfile,
    to_jsonable,
)

from datasentinel_profiler.sql import NUMERIC_CATEGORIES, QUANTILES, column_query_kind


def percentile(values: Sequence[float], q: float) -> float | None:
    """Linear-interpolation percentile used for client-side summary helpers."""
    if not values:
        return None
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q
    lower = int(pos)
    upper = min(lower + 1, len(ordered) - 1)
    frac = pos - lower
    return ordered[lower] * (1 - frac) + ordered[upper] * frac


def _as_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def build_column_profile(
    column: SchemaColumn,
    metrics: Mapping[str, Any],
    *,
    row_count_for_percentage: int | None = None,
    histogram: list[dict[str, Any]] | None = None,
    top_values: list[dict[str, Any]] | None = None,
) -> ColumnProfile:
    """Turn raw aggregate metrics (from one SQL row) into a privacy-safe profile."""
    kind = column_query_kind(column)
    row_count = _as_int(metrics.get("row_count"))
    denom = row_count_for_percentage if row_count_for_percentage is not None else row_count
    non_null = _as_int(metrics.get("non_null_count"))
    null_count: int | None = None
    null_percentage: float | None = None
    if row_count is not None and non_null is not None:
        null_count = max(row_count - non_null, 0)
        null_percentage = round((null_count / denom * 100.0), 4) if denom else 0.0

    quantiles: dict[str, float] = {}
    mean = stddev = None
    if kind == "numeric":
        mean = _as_float(metrics.get("mean_value"))
        stddev = _as_float(metrics.get("stddev_value"))
        for q in QUANTILES:
            key = f"q_{str(q).replace('.', '_')}"
            value = _as_float(metrics.get(key))
            if value is not None:
                quantiles[f"p{round(q * 100)}"] = value

    min_length = max_length = avg_length = None
    if kind == "string":
        min_length = _as_int(metrics.get("min_length"))
        max_length = _as_int(metrics.get("max_length"))
        avg_length = _as_float(metrics.get("avg_length"))
        if avg_length is not None:
            avg_length = round(avg_length, 3)

    return ColumnProfile(
        name=column.name,
        data_type=column.data_type,
        type_category=column.type_category,
        is_nullable=column.is_nullable,
        null_count=null_count,
        null_percentage=null_percentage,
        distinct_count=_as_int(metrics.get("distinct_count")),
        distinct_is_approximate=False,
        min_value=to_jsonable(metrics.get("min_value")),
        max_value=to_jsonable(metrics.get("max_value")),
        mean=mean,
        stddev=stddev,
        quantiles=quantiles,
        min_length=min_length,
        max_length=max_length,
        avg_length=avg_length,
        top_values=top_values,
        histogram=histogram,
    )


def build_table_profile(
    schema: SchemaSnapshot,
    *,
    row_count: int,
    columns: list[ColumnProfile],
    strategy: str,
    is_exact: bool,
    sample_percent: float | None,
    connector: str,
    duration_ms: int,
    size_bytes: int | None = None,
    freshness_column: str | None = None,
    freshness_max_value: Any = None,
    incremental_column: str | None = None,
    incremental_watermark: str | None = None,
    notes: list[str] | None = None,
) -> TableProfile:
    freshness_iso = None
    if freshness_max_value is not None:
        j = to_jsonable(freshness_max_value)
        freshness_iso = j if isinstance(j, str) else str(j)
    resolved_strategy: Literal["FULL", "SAMPLE", "INCREMENTAL"] = "FULL"
    if strategy == "SAMPLE":
        resolved_strategy = "SAMPLE"
    elif strategy == "INCREMENTAL":
        resolved_strategy = "INCREMENTAL"
    return TableProfile(
        row_count=row_count,
        column_count=len(schema.columns),
        schema_fingerprint=schema.fingerprint,
        size_bytes=size_bytes,
        freshness_column=freshness_column,
        freshness_max_value=freshness_iso,
        strategy=resolved_strategy,
        is_exact=is_exact,
        sample_percent=sample_percent if strategy == "SAMPLE" else None,
        incremental_column=incremental_column,
        incremental_watermark=incremental_watermark,
        columns=columns,
        collected_at=datetime.now().astimezone(),
        duration_ms=duration_ms,
        connector=connector,
        notes=list(notes or []),
    )


def summarize_numeric_profile(column: ColumnProfile) -> dict[str, Any]:
    """Small helper for tests/UI payloads; exposes no raw values."""
    return {
        "name": column.name,
        "numeric": column.type_category in NUMERIC_CATEGORIES,
        "null_percentage": column.null_percentage,
        "distinct_count": column.distinct_count,
        "quartiles": {k: column.quantiles.get(k) for k in ("p25", "p50", "p75")},
    }
