from __future__ import annotations

from datasentinel_connectors_base.dialect import SqlDialect
from datasentinel_connectors_base.models import SchemaColumn

NUMERIC_CATEGORIES: frozenset[str] = frozenset({"integer", "float", "decimal"})
QUANTILES: tuple[float, ...] = (0.25, 0.5, 0.75, 0.9, 0.99)


def column_query_kind(column: SchemaColumn) -> str:
    if column.type_category in NUMERIC_CATEGORIES:
        return "numeric"
    if column.type_category == "string":
        return "string"
    if column.type_category == "timestamp":
        return "temporal"
    return "basic"


def table_count_query(dialect: SqlDialect, src_sql: str) -> str:
    return f"SELECT COUNT(*) AS row_count FROM {src_sql}"


def profile_column_query(dialect: SqlDialect, src_sql: str, column: SchemaColumn) -> str:
    """One aggregate query per column (pushdown; no rows leave the source)."""
    col = dialect.quote_ident(column.name)
    if column.type_category in {"integer", "float", "decimal", "string", "date", "timestamp"}:
        min_expr, max_expr = f"MIN({col})", f"MAX({col})"
    else:
        # PostgreSQL has no MIN/MAX aggregate for boolean/json; text casting works on both dialects.
        min_expr = f"MIN({dialect.text_cast(col)})"
        max_expr = f"MAX({dialect.text_cast(col)})"
    base = (
        f"SELECT COUNT(*) AS row_count, COUNT({col}) AS non_null_count, "
        f"COUNT(DISTINCT {col}) AS distinct_count, "
        f"{min_expr} AS min_value, {max_expr} AS max_value FROM {src_sql}"
    )
    kind = column_query_kind(column)
    if kind == "numeric":
        if not dialect.supports_aggregate_quantiles:
            return dialect.numeric_profile_query(src_sql, col, QUANTILES)
        as_float = dialect.float_cast(col)
        numeric = (
            f"SELECT COUNT(*) AS row_count, COUNT({col}) AS non_null_count, "
            f"COUNT(DISTINCT {col}) AS distinct_count, "
            f"{min_expr} AS min_value, {max_expr} AS max_value, "
            f"AVG({as_float}) AS mean_value, STDDEV_SAMP({as_float}) AS stddev_value"
        )
        quantiles = ", ".join(
            f"{dialect.quantile_expr(as_float, q)} AS q_{str(q).replace('.', '_')}"
            for q in QUANTILES
        )
        return f"{numeric}, {quantiles} FROM {src_sql}"
    if kind == "string":
        return (
            f"SELECT COUNT(*) AS row_count, COUNT({col}) AS non_null_count, "
            f"COUNT(DISTINCT {col}) AS distinct_count, "
            f"{min_expr} AS min_value, {max_expr} AS max_value, "
            f"MIN({dialect.length_expr(col)}) AS min_length, "
            f"MAX({dialect.length_expr(col)}) AS max_length, "
            f"AVG({dialect.float_cast(dialect.length_expr(col))}) AS avg_length "
            f"FROM {src_sql}"
        )
    return base


def histogram_query(
    dialect: SqlDialect, src_sql: str, column_name: str, lo: float, hi: float, bins: int
) -> tuple[str, list[object]]:
    """Equal-width histogram over a numeric column; bounds are bound parameters."""
    col = dialect.quote_ident(column_name)
    as_float = dialect.float_cast(col)
    ph = dialect.placeholder
    buckets = max(int(bins), 1)
    width = (hi - lo) / buckets if hi > lo else 1.0
    inner = f"FLOOR(({as_float} - {ph}) / {ph})"
    sql = (
        f"SELECT LEAST(GREATEST({inner}, 0), {buckets - 1}) AS bucket, COUNT(*) AS count "
        f"FROM {src_sql} WHERE {col} IS NOT NULL GROUP BY 1 ORDER BY 1"
    )
    return sql, [lo, width]


def top_values_query(dialect: SqlDialect, src_sql: str, column_name: str, limit: int) -> str:
    """Top values are only queried when the caller explicitly opts in."""
    col = dialect.quote_ident(column_name)
    text = dialect.text_cast(col)
    safe_limit = max(1, min(int(limit), 20))
    return (
        f"SELECT {text} AS value, COUNT(*) AS count FROM {src_sql} "
        f"WHERE {col} IS NOT NULL GROUP BY {text} ORDER BY count DESC, value ASC LIMIT {safe_limit}"
    )
