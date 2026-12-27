from __future__ import annotations

import re
from collections.abc import Sequence

from datasentinel_connectors_base.errors import ConnectorUnsafeError

_IDENTIFIER_FORBIDDEN = re.compile(r"[\x00-\x1f\x7f]")


class SqlDialect:
    """Small dialect adapter. Identifiers are always quoted; values are bound."""

    name = "generic"
    placeholder = "%s"
    supports_tablesample = False
    supports_aggregate_quantiles = True

    def quote_ident(self, identifier: str) -> str:
        if not identifier or _IDENTIFIER_FORBIDDEN.search(identifier):
            raise ConnectorUnsafeError("Invalid SQL identifier")
        return '"' + identifier.replace('"', '""') + '"'

    def qualified(self, parts: list[str]) -> str:
        return ".".join(self.quote_ident(p) for p in parts)

    def text_cast(self, expr: str) -> str:
        return f"CAST({expr} AS TEXT)"

    def float_cast(self, expr: str) -> str:
        return f"CAST({expr} AS DOUBLE PRECISION)"

    def quantile_expr(self, expr: str, q: float) -> str:
        return f"PERCENTILE_CONT({q}) WITHIN GROUP (ORDER BY {expr})"

    def numeric_profile_query(
        self, src_sql: str, column_sql: str, quantiles: Sequence[float]
    ) -> str:
        """Single server-side aggregate query for numeric profile metrics.

        Dialects without an in-query aggregate quantile (``supports_aggregate_quantiles
        = False``) implement this so counts, min/max, mean/stddev and quantiles are
        computed over the same sampled source rows in one query.
        """
        raise NotImplementedError

    def regex_match(self, column_sql: str, placeholder: str) -> str:
        raise NotImplementedError

    def regex_operator(self) -> str:
        return "~"

    def date_parse_expr(self, column_sql: str, target: str, params: list[object]) -> str:
        """Boolean SQL expression: does the text value parse as ``date``/``timestamp``?"""
        raise NotImplementedError

    def length_expr(self, column_sql: str) -> str:
        return f"LENGTH({self.text_cast(column_sql)})"

    def sample_fraction_predicate(self) -> str:
        return "random() < "

    def percent_rank_expr(self) -> str:
        return "PERCENT_RANK() OVER (ORDER BY 1)"


class PostgresDialect(SqlDialect):
    name = "postgres"
    placeholder = "%s"
    supports_tablesample = True

    def regex_match(self, column_sql: str, placeholder: str) -> str:
        return f"{self.text_cast(column_sql)} ~ {placeholder}"

    def date_parse_expr(self, column_sql: str, target: str, params: list[object]) -> str:
        # pg_input_is_valid (PostgreSQL 16+) validates input without raising errors.
        params.append("date" if target == "date" else "timestamp")
        return f"pg_input_is_valid({self.text_cast(column_sql)}, {self.placeholder})"


class DuckDBDialect(SqlDialect):
    name = "duckdb"
    placeholder = "?"
    supports_tablesample = True

    def float_cast(self, expr: str) -> str:
        return f"CAST({expr} AS DOUBLE)"

    def quantile_expr(self, expr: str, q: float) -> str:
        return f"QUANTILE_CONT({expr}, {q})"

    def regex_match(self, column_sql: str, placeholder: str) -> str:
        return f"regexp_matches({self.text_cast(column_sql)}, {placeholder})"

    def date_parse_expr(self, column_sql: str, target: str, params: list[object]) -> str:
        sql_type = "DATE" if target == "date" else "TIMESTAMP"
        return f"TRY_CAST({self.text_cast(column_sql)} AS {sql_type}) IS NOT NULL"


class SQLiteDialect(SqlDialect):
    """SQLite dialect; quantile/regexp are provided by the connector runtime."""

    name = "sqlite"
    placeholder = "?"

    def float_cast(self, expr: str) -> str:
        return f"CAST({expr} AS DOUBLE)"

    def quantile_expr(self, expr: str, q: float) -> str:
        return f"quantile_cont({expr}, {q})"

    def regex_operator(self) -> str:
        return "REGEXP"

    def regex_match(self, column_sql: str, placeholder: str) -> str:
        return f"regexp({placeholder}, {self.text_cast(column_sql)})"

    def date_parse_expr(self, column_sql: str, target: str, params: list[object]) -> str:
        text = self.text_cast(column_sql)
        if target == "date":
            return f"(date({text}) IS NOT NULL AND instr({text}, ':') = 0)"
        return f"(datetime({text}) IS NOT NULL)"


class MySQLDialect(SqlDialect):
    """MySQL 8 dialect: backtick identifiers, REGEXP, RAND and window quantiles."""

    name = "mysql"
    placeholder = "%s"
    supports_aggregate_quantiles = False

    def quote_ident(self, identifier: str) -> str:
        if not identifier or _IDENTIFIER_FORBIDDEN.search(identifier):
            raise ConnectorUnsafeError("Invalid SQL identifier")
        return "`" + identifier.replace("`", "``") + "`"

    def text_cast(self, expr: str) -> str:
        return f"CAST({expr} AS CHAR)"

    def float_cast(self, expr: str) -> str:
        return f"CAST({expr} AS DOUBLE)"

    def regex_match(self, column_sql: str, placeholder: str) -> str:
        return f"REGEXP_LIKE({self.text_cast(column_sql)}, {placeholder}, 'c')"

    def length_expr(self, column_sql: str) -> str:
        return f"CHAR_LENGTH({self.text_cast(column_sql)})"

    def sample_fraction_predicate(self) -> str:
        return "RAND() < "

    def date_parse_expr(self, column_sql: str, target: str, params: list[object]) -> str:
        text = self.text_cast(column_sql)
        if target == "date":
            pattern = "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
            return f"(REGEXP_LIKE({text}, '{pattern}', 'c') AND CAST({text} AS DATE) IS NOT NULL)"
        pattern = (
            "^[0-9]{4}-[0-9]{2}-[0-9]{2}"
            "([ T][0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]+)?"
            "(Z|[+-][0-9]{2}:?[0-9]{2})?)?$"
        )
        return f"(REGEXP_LIKE({text}, '{pattern}', 'c') AND CAST({text} AS DATETIME) IS NOT NULL)"

    def numeric_profile_query(
        self, src_sql: str, column_sql: str, quantiles: Sequence[float]
    ) -> str:
        # MySQL has no PERCENTILE_CONT aggregate and no single aggregate for
        # linear-interpolated quantiles. Compute every numeric metric over one
        # windowed derived table so SAMPLE queries use the same sampled rows for
        # min/max/mean/stddev and quantiles.
        as_float = self.float_cast(column_sql)
        inner_parts: list[str] = []
        outer_parts: list[str] = []
        for q in quantiles:
            tag = f"q_{str(q).replace('.', '_')}"
            q_literal = repr(float(q))
            inner_parts.append(
                f"MAX(CASE WHEN ds_rank = FLOOR((ds_total - 1) * {q_literal}) + 1 "
                f"THEN ds_float END) AS lo_{tag}"
            )
            inner_parts.append(
                f"MAX(CASE WHEN ds_rank = CEIL((ds_total - 1) * {q_literal}) + 1 "
                f"THEN ds_float END) AS hi_{tag}"
            )
            outer_parts.append(
                f"CASE WHEN n > 0 THEN lo_{tag} + (hi_{tag} - lo_{tag}) * "
                f"(((n - 1) * {q_literal}) - FLOOR((n - 1) * {q_literal})) "
                f"ELSE NULL END AS {tag}"
            )
        return (
            f"SELECT row_count, non_null_count, distinct_count, min_value, max_value, "
            f"mean_value, stddev_value, {', '.join(outer_parts)} FROM ("
            f"SELECT COUNT(*) AS row_count, COUNT(ds_value) AS non_null_count, "
            f"COUNT(DISTINCT ds_value) AS distinct_count, "
            f"MIN(ds_value) AS min_value, MAX(ds_value) AS max_value, "
            f"AVG(ds_float) AS mean_value, STDDEV_SAMP(ds_float) AS stddev_value, "
            f"MAX(ds_total) AS n, {', '.join(inner_parts)} "
            f"FROM ("
            f"SELECT {column_sql} AS ds_value, {as_float} AS ds_float, "
            f"ROW_NUMBER() OVER (ORDER BY ({column_sql} IS NULL), {as_float}) AS ds_rank, "
            f"SUM(CASE WHEN {column_sql} IS NOT NULL THEN 1 ELSE 0 END) OVER () AS ds_total "
            f"FROM {src_sql}"
            f") AS ds_numeric_rows"
            f") AS ds_numeric_metrics"
        )


# Re-export for convenience in connector packages.
__all__ = ["DuckDBDialect", "MySQLDialect", "PostgresDialect", "SQLiteDialect", "SqlDialect"]
