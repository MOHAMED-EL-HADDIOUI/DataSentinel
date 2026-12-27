"""Allowlisted, parameterized SQL compilation for contract rules.

Nothing in this module concatenates user-supplied *values* into SQL: literals are
bound as parameters. Identifiers (table and column names) come from the asset
registry and are always quoted through the connector's dialect. ``sql_predicate``
is the only rule that embeds an expression, and it is validated by the contract
parser's restricted-syntax validator before a contract can be saved.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, time
from typing import Any

from datasentinel_domain.enums import CheckStatus

from datasentinel_connectors_base.dialect import SqlDialect
from datasentinel_connectors_base.errors import ConnectorPermanentError
from datasentinel_connectors_base.models import (
    CheckOutcome,
    SchemaSnapshot,
    to_jsonable,
)

AGGREGATE_RULES: frozenset[str] = frozenset(
    {
        "not_null",
        "null_percentage",
        "unique",
        "duplicate_rows",
        "min_value",
        "max_value",
        "range",
        "accepted_values",
        "regex",
        "string_length",
        "row_count",
        "freshness",
        "sql_predicate",
        "date_parseable",
    }
)
ANOMALY_METRIC_RULES: frozenset[str] = frozenset({"row_count_anomaly", "null_rate_anomaly"})
DRIFT_RULES: frozenset[str] = frozenset({"distribution_drift"})
SCHEMA_RULES: frozenset[str] = frozenset(
    {"column_exists", "column_type", "column_set", "column_nullability"}
)
SUPPORTED_RULES: frozenset[str] = (
    AGGREGATE_RULES | ANOMALY_METRIC_RULES | DRIFT_RULES | SCHEMA_RULES | {"referential_integrity"}
)


class RuleEvaluationError(ValueError):
    """Safe, user-actionable evaluation failure (e.g. comparing text with a number)."""


def _col(params: Mapping[str, Any], key: str = "column") -> str:
    value = params.get(key)
    if not isinstance(value, str) or not value:
        raise ConnectorPermanentError(f"Rule parameter '{key}' is missing", code="invalid_rule")
    return value


def _cols(params: Mapping[str, Any]) -> list[str]:
    value = params.get("columns")
    if not isinstance(value, list) or not value or not all(isinstance(v, str) and v for v in value):
        raise ConnectorPermanentError("Rule parameter 'columns' is missing", code="invalid_rule")
    return list(value)


def _q(dialect: SqlDialect, name: str) -> str:
    return dialect.quote_ident(name)


def _p(dialect: SqlDialect) -> str:
    return dialect.placeholder


def _int(value: Any) -> int:
    if value is None:
        return 0
    return int(value)


def _float(value: Any) -> float:
    return float(value)


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    j = to_jsonable(value)
    return str(j)


def build_metric_query(
    rule_type: str, params: Mapping[str, Any], dialect: SqlDialect, from_sql: str
) -> tuple[str, list[Any]]:
    """Compile one aggregate rule to (sql, bound_parameters)."""
    ph = _p(dialect)

    if rule_type == "not_null" or rule_type == "null_percentage":
        col = _q(dialect, _col(params))
        sql = (
            f"SELECT COUNT(*) AS row_count, COUNT({col}) AS non_null_count, "
            f"COUNT(*) - COUNT({col}) AS null_count FROM {from_sql}"
        )
        return sql, []

    if rule_type in {"unique", "duplicate_rows"}:
        cols = [_q(dialect, c) for c in _cols(params)]
        select_cols = ", ".join(cols)
        sql = (
            f"SELECT COUNT(*) AS duplicate_groups, "
            f"COALESCE(SUM(group_count - 1), 0) AS duplicate_rows, "
            f"COALESCE(SUM(group_count), 0) AS rows_in_duplicate_groups, "
            f"(SELECT COUNT(*) FROM {from_sql}) AS row_count "
            f"FROM (SELECT COUNT(*) AS group_count FROM {from_sql} "
            f"GROUP BY {select_cols} HAVING COUNT(*) > 1) AS duplicate_groups_sub"
        )
        return sql, []

    if rule_type in {"min_value", "max_value", "range"}:
        col = _q(dialect, _col(params))
        sql = (
            f"SELECT COUNT(*) AS row_count, COUNT({col}) AS non_null_count, "
            f"MIN({col}) AS min_value, MAX({col}) AS max_value FROM {from_sql}"
        )
        return sql, []

    if rule_type == "accepted_values":
        col = _q(dialect, _col(params))
        values = params.get("values")
        if not isinstance(values, list) or not values:
            raise ConnectorPermanentError("Rule parameter 'values' is missing", code="invalid_rule")
        placeholders = ", ".join(ph for _ in values)
        sql = (
            f"SELECT COUNT(*) AS row_count, COUNT({col}) AS non_null_count, "
            f"COALESCE(SUM(CASE WHEN {col} IS NULL THEN 1 ELSE 0 END), 0) AS null_count, "
            f"COALESCE(SUM(CASE WHEN {col} IS NOT NULL AND {col} NOT IN ({placeholders}) "
            f"THEN 1 ELSE 0 END), 0) AS out_of_set_count FROM {from_sql}"
        )
        return sql, list(values)

    if rule_type == "regex":
        col = _q(dialect, _col(params))
        pattern = params.get("pattern")
        if not isinstance(pattern, str):
            raise ConnectorPermanentError(
                "Rule parameter 'pattern' is missing", code="invalid_rule"
            )
        match_expr = dialect.regex_match(col, ph)
        sql = (
            f"SELECT COUNT(*) AS row_count, COUNT({col}) AS non_null_count, "
            f"COALESCE(SUM(CASE WHEN {col} IS NULL THEN 1 ELSE 0 END), 0) AS null_count, "
            f"COALESCE(SUM(CASE WHEN {col} IS NOT NULL AND {match_expr} THEN 1 ELSE 0 END), 0) "
            f"AS matching_count FROM {from_sql}"
        )
        return sql, [pattern]

    if rule_type == "string_length":
        col = _q(dialect, _col(params))
        length = dialect.length_expr(col)
        params_out: list[Any] = []
        if params.get("min_length") is not None:
            below_expr = (
                f"COALESCE(SUM(CASE WHEN {col} IS NOT NULL AND {length} < {ph} "
                f"THEN 1 ELSE 0 END), 0)"
            )
            params_out.append(int(params["min_length"]))
        else:
            below_expr = "0"
        if params.get("max_length") is not None:
            above_expr = (
                f"COALESCE(SUM(CASE WHEN {col} IS NOT NULL AND {length} > {ph} "
                f"THEN 1 ELSE 0 END), 0)"
            )
            params_out.append(int(params["max_length"]))
        else:
            above_expr = "0"
        sql = (
            f"SELECT COUNT(*) AS row_count, COUNT({col}) AS non_null_count, "
            f"COALESCE(SUM(CASE WHEN {col} IS NULL THEN 1 ELSE 0 END), 0) AS null_count, "
            f"MIN(CASE WHEN {col} IS NOT NULL THEN {length} END) AS min_length, "
            f"MAX(CASE WHEN {col} IS NOT NULL THEN {length} END) AS max_length, "
            f"{below_expr} AS below_min_count, {above_expr} AS above_max_count "
            f"FROM {from_sql}"
        )
        return sql, params_out

    if rule_type == "row_count" or rule_type == "row_count_anomaly":
        return f"SELECT COUNT(*) AS row_count, COUNT(*) AS value FROM {from_sql}", []

    if rule_type == "null_rate_anomaly":
        col = _q(dialect, _col(params))
        sql = (
            f"SELECT COUNT(*) AS row_count, COUNT({col}) AS non_null_count, "
            f"COUNT(*) - COUNT({col}) AS null_count FROM {from_sql}"
        )
        return sql, []

    if rule_type == "freshness":
        col = _q(dialect, _col(params))
        sql = (
            f"SELECT COUNT(*) AS row_count, COUNT({col}) AS non_null_count, "
            f"MAX({col}) AS max_value FROM {from_sql}"
        )
        return sql, []

    if rule_type == "sql_predicate":
        predicate = params.get("predicate")
        if not isinstance(predicate, str) or not predicate.strip():
            raise ConnectorPermanentError(
                "Rule parameter 'predicate' is missing", code="invalid_rule"
            )
        sql = (
            f"SELECT COUNT(*) AS row_count, "
            f"COALESCE(SUM(CASE WHEN ({predicate}) THEN 1 ELSE 0 END), 0) AS satisfied_count "
            f"FROM {from_sql}"
        )
        return sql, []

    if rule_type == "date_parseable":
        col = _q(dialect, _col(params))
        target = str(params.get("target") or "timestamp")
        if target not in {"date", "timestamp"}:
            raise ConnectorPermanentError("Invalid date_parseable target", code="invalid_rule")
        query_params: list[Any] = []
        parse_expr = dialect.date_parse_expr(col, target, query_params)
        sql = (
            f"SELECT COUNT(*) AS row_count, COUNT({col}) AS non_null_count, "
            f"COALESCE(SUM(CASE WHEN {col} IS NULL THEN 1 ELSE 0 END), 0) AS null_count, "
            f"COALESCE(SUM(CASE WHEN {col} IS NOT NULL AND {parse_expr} THEN 1 ELSE 0 END), 0) "
            f"AS matching_count FROM {from_sql}"
        )
        return sql, query_params

    raise ConnectorPermanentError(f"Unsupported rule type {rule_type!r}", code="unsupported_rule")


def _wrap(
    rule_type: str,
    status: CheckStatus,
    observed: dict[str, Any],
    expected: dict[str, Any],
    message: str,
) -> CheckOutcome:
    return CheckOutcome(status=status, observed=observed, expected=expected, message=message)


def evaluate_metric_row(
    rule_type: str, params: Mapping[str, Any], row: Mapping[str, Any]
) -> CheckOutcome:
    """Interpret the single aggregate row returned by ``build_metric_query``."""
    expected: dict[str, Any] = {}
    if rule_type == "not_null":
        col = _col(params)
        null_count = _int(row.get("null_count"))
        observed = {
            "column": col,
            "row_count": _int(row.get("row_count")),
            "non_null_count": _int(row.get("non_null_count")),
            "null_count": null_count,
        }
        expected = {"column": col, "null_count": 0}
        if null_count == 0:
            return _wrap(
                rule_type,
                CheckStatus.PASSED,
                observed,
                expected,
                f"Column '{col}' has no NULL values ({observed['row_count']} rows).",
            )
        return _wrap(
            rule_type,
            CheckStatus.FAILED,
            observed,
            expected,
            f"Column '{col}' has {null_count} NULL value(s) out of {observed['row_count']} rows.",
        )

    if rule_type == "null_percentage":
        col = _col(params)
        max_pct = _float(params["max_percentage"])
        row_count = _int(row.get("row_count"))
        null_count = _int(row.get("null_count"))
        pct = (null_count / row_count * 100.0) if row_count else 0.0
        observed = {
            "column": col,
            "row_count": row_count,
            "null_count": null_count,
            "null_percentage": round(pct, 4),
        }
        expected = {"column": col, "max_percentage": max_pct}
        status = CheckStatus.PASSED if pct <= max_pct else CheckStatus.FAILED
        msg = f"NULL percentage for '{col}' is {pct:.4f}% (max {max_pct:g}%)."
        return _wrap(rule_type, status, observed, expected, msg)

    if rule_type in {"unique", "duplicate_rows"}:
        columns = _cols(params)
        duplicate_groups = _int(row.get("duplicate_groups"))
        duplicate_rows = _int(row.get("duplicate_rows"))
        row_count = _int(row.get("row_count"))
        dup_pct = (duplicate_rows / row_count * 100.0) if row_count else 0.0
        observed = {
            "columns": columns,
            "row_count": row_count,
            "duplicate_groups": duplicate_groups,
            "duplicate_rows": duplicate_rows,
            "rows_in_duplicate_groups": _int(row.get("rows_in_duplicate_groups")),
            "duplicate_percentage": round(dup_pct, 4),
        }
        if rule_type == "unique":
            expected = {"columns": columns, "duplicate_groups": 0, "duplicate_rows": 0}
            ok = duplicate_groups == 0
            msg = (
                f"Columns {columns} are unique across {row_count} rows."
                if ok
                else f"Columns {columns} have {duplicate_groups} duplicate group(s) covering "
                f"{duplicate_rows} excess row(s)."
            )
            return _wrap(
                rule_type, CheckStatus.PASSED if ok else CheckStatus.FAILED, observed, expected, msg
            )

        max_count = int(params.get("max_count", 0) or 0)
        max_pct = params.get("max_percentage")
        expected = {"columns": columns, "max_count": max_count, "max_percentage": max_pct}
        ok = duplicate_rows <= max_count and (max_pct is None or dup_pct <= _float(max_pct))
        msg = (
            f"Duplicate rows {duplicate_rows} (max count {max_count}"
            + (f", max {_float(max_pct):g}%" if max_pct is not None else "")
            + f") across {row_count} rows; observed {dup_pct:.4f}%."
        )
        return _wrap(
            rule_type, CheckStatus.PASSED if ok else CheckStatus.FAILED, observed, expected, msg
        )

    if rule_type in {"min_value", "max_value", "range"}:
        col = _col(params)
        non_null = _int(row.get("non_null_count"))
        min_obs_raw = row.get("min_value")
        max_obs_raw = row.get("max_value")
        observed = {
            "column": col,
            "row_count": _int(row.get("row_count")),
            "non_null_count": non_null,
            "min_value": to_jsonable(min_obs_raw),
            "max_value": to_jsonable(max_obs_raw),
        }
        if rule_type == "min_value":
            bound = _float(params["min"])
            expected = {"column": col, "min": bound}
        elif rule_type == "max_value":
            bound = _float(params["max"])
            expected = {"column": col, "max": bound}
        else:
            expected = {"column": col}
            if params.get("min") is not None:
                expected["min"] = _float(params["min"])
                expected["min_inclusive"] = bool(params.get("min_inclusive", True))
            if params.get("max") is not None:
                expected["max"] = _float(params["max"])
                expected["max_inclusive"] = bool(params.get("max_inclusive", True))

        if non_null == 0:
            return _wrap(
                rule_type,
                CheckStatus.FAILED,
                observed,
                expected,
                f"Column '{col}' has no non-null values to validate.",
            )
        try:
            failures: list[str] = []
            if rule_type in {"min_value", "range"} and expected.get("min") is not None:
                bound = expected["min"]
                inclusive = expected.get("min_inclusive", True)
                actual = _float(min_obs_raw)
                ok = actual >= bound if inclusive else actual > bound
                if not ok:
                    failures.append(
                        f"minimum {actual:g} is {'below' if inclusive else 'not above'} {bound:g}"
                    )
            if rule_type in {"max_value", "range"} and expected.get("max") is not None:
                bound = expected["max"]
                inclusive = expected.get("max_inclusive", True)
                actual = _float(max_obs_raw)
                ok = actual <= bound if inclusive else actual < bound
                if not ok:
                    failures.append(
                        f"maximum {actual:g} is {'above' if inclusive else 'not below'} {bound:g}"
                    )
        except (TypeError, ValueError) as exc:
            raise RuleEvaluationError(
                f"Column '{col}' cannot be compared numerically with the configured bound"
            ) from exc
        status = CheckStatus.FAILED if failures else CheckStatus.PASSED
        msg = (
            f"Column '{col}' values are within bounds."
            if not failures
            else f"Column '{col}' violates bounds: {'; '.join(failures)}."
        )
        return _wrap(rule_type, status, observed, expected, msg)

    if rule_type == "accepted_values":
        col = _col(params)
        values = list(params["values"])
        allow_null = bool(params.get("allow_null", False))
        null_count = _int(row.get("null_count"))
        out_of_set = _int(row.get("out_of_set_count"))
        invalid = out_of_set + (0 if allow_null else null_count)
        observed = {
            "column": col,
            "row_count": _int(row.get("row_count")),
            "non_null_count": _int(row.get("non_null_count")),
            "null_count": null_count,
            "out_of_set_count": out_of_set,
            "invalid_count": invalid,
        }
        expected = {"column": col, "values": values, "allow_null": allow_null, "invalid_count": 0}
        ok = invalid == 0
        msg = (
            f"All values in '{col}' are accepted ({observed['row_count']} rows)."
            if ok
            else f"Column '{col}' has {invalid} invalid value(s): {out_of_set} outside the accepted set"
            + ("" if allow_null else f" and {null_count} NULL(s)")
            + "."
        )
        return _wrap(
            rule_type, CheckStatus.PASSED if ok else CheckStatus.FAILED, observed, expected, msg
        )

    if rule_type == "regex":
        col = _col(params)
        pattern = str(params["pattern"])
        allow_null = bool(params.get("allow_null", False))
        row_count = _int(row.get("row_count"))
        non_null = _int(row.get("non_null_count"))
        null_count = _int(row.get("null_count"))
        matching = _int(row.get("matching_count"))
        non_matching = non_null - matching
        invalid = non_matching + (0 if allow_null else null_count)
        observed = {
            "column": col,
            "row_count": row_count,
            "non_null_count": non_null,
            "null_count": null_count,
            "matching_count": matching,
            "non_matching_count": non_matching,
            "invalid_count": invalid,
        }
        expected = {"column": col, "pattern": pattern, "allow_null": allow_null, "invalid_count": 0}
        ok = invalid == 0
        msg = (
            f"All {non_null} non-null value(s) in '{col}' match the pattern."
            if ok
            else f"Column '{col}' has {non_matching} non-matching value(s)"
            + ("" if allow_null else f" and {null_count} NULL(s)")
            + "."
        )
        return _wrap(
            rule_type, CheckStatus.PASSED if ok else CheckStatus.FAILED, observed, expected, msg
        )

    if rule_type == "string_length":
        col = _col(params)
        allow_null = bool(params.get("allow_null", False))
        null_count = _int(row.get("null_count"))
        below = _int(row.get("below_min_count"))
        above = _int(row.get("above_max_count"))
        invalid = below + above + (0 if allow_null else null_count)
        observed = {
            "column": col,
            "row_count": _int(row.get("row_count")),
            "non_null_count": _int(row.get("non_null_count")),
            "null_count": null_count,
            "min_length_observed": to_jsonable(row.get("min_length")),
            "max_length_observed": to_jsonable(row.get("max_length")),
            "below_min_count": below,
            "above_max_count": above,
            "invalid_count": invalid,
        }
        expected = {"column": col, "allow_null": allow_null, "invalid_count": 0}
        if params.get("min_length") is not None:
            expected["min_length"] = int(params["min_length"])
        if params.get("max_length") is not None:
            expected["max_length"] = int(params["max_length"])
        ok = invalid == 0
        msg = (
            f"String lengths in '{col}' satisfy the configured bounds."
            if ok
            else f"Column '{col}' has {below} value(s) below min length, {above} above max length"
            + ("" if allow_null else f", {null_count} NULL(s)")
            + "."
        )
        return _wrap(
            rule_type, CheckStatus.PASSED if ok else CheckStatus.FAILED, observed, expected, msg
        )

    if rule_type == "row_count":
        count = _int(row.get("row_count"))
        min_rows = params.get("min_rows")
        max_rows = params.get("max_rows")
        ok = (min_rows is None or count >= int(min_rows)) and (
            max_rows is None or count <= int(max_rows)
        )
        expected = {"min_rows": min_rows, "max_rows": max_rows}
        observed = {"row_count": count}
        parts = []
        if min_rows is not None:
            parts.append(f"min {int(min_rows)}")
        if max_rows is not None:
            parts.append(f"max {int(max_rows)}")
        msg = f"Row count {count} vs expected {' and '.join(parts)}."
        return _wrap(
            rule_type, CheckStatus.PASSED if ok else CheckStatus.FAILED, observed, expected, msg
        )

    if rule_type == "freshness":
        from datasentinel_contracts.models import parse_duration_seconds

        col = _col(params)
        max_delay = str(params.get("max_delay", ""))
        max_delay_seconds = parse_duration_seconds(max_delay)
        allow_future = bool(params.get("allow_future", True))
        non_null = _int(row.get("non_null_count"))
        expected = {
            "column": col,
            "max_delay": max_delay,
            "max_delay_seconds": max_delay_seconds,
            "allow_future": allow_future,
        }
        raw = row.get("max_value")
        if non_null == 0 or raw is None:
            observed = {
                "column": col,
                "non_null_count": non_null,
                "max_value": None,
                "delay_seconds": None,
            }
            return _wrap(
                rule_type,
                CheckStatus.FAILED,
                observed,
                expected,
                f"Column '{col}' has no non-null timestamps; freshness cannot be satisfied.",
            )
        if isinstance(raw, datetime):
            ts = raw if raw.tzinfo is not None else raw.replace(tzinfo=UTC)
        elif isinstance(raw, date):
            ts = datetime.combine(raw, time.min, tzinfo=UTC)
        else:
            try:
                ts = datetime.fromisoformat(str(raw))
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=UTC)
            except ValueError as exc:
                raise RuleEvaluationError(
                    f"Column '{col}' did not return a timestamp/date value for freshness"
                ) from exc
        now = datetime.now(UTC)
        delay = (now - ts).total_seconds()
        future = delay < 0
        ok = delay <= max_delay_seconds and (allow_future or not future)
        observed = {
            "column": col,
            "non_null_count": non_null,
            "row_count": _int(row.get("row_count")),
            "max_value": ts.isoformat(),
            "delay_seconds": round(delay, 3),
            "is_future": future,
        }
        if ok:
            msg = f"Latest '{col}' value is {delay:.1f}s old (SLA {max_delay})."
        elif future and not allow_future:
            msg = f"Latest '{col}' value is in the future ({-delay:.1f}s ahead)."
        else:
            msg = f"Latest '{col}' value is {delay:.1f}s old, exceeding the {max_delay} freshness SLA."
        return _wrap(
            rule_type, CheckStatus.PASSED if ok else CheckStatus.FAILED, observed, expected, msg
        )

    if rule_type == "sql_predicate":
        row_count = _int(row.get("row_count"))
        satisfied = _int(row.get("satisfied_count"))
        invalid = row_count - satisfied
        observed = {"row_count": row_count, "satisfied_count": satisfied, "invalid_count": invalid}
        expected = {"predicate": params.get("predicate"), "invalid_count": 0}
        ok = invalid == 0
        msg = (
            f"All {row_count} row(s) satisfy the predicate."
            if ok
            else f"{invalid} of {row_count} row(s) do not satisfy the predicate."
        )
        return _wrap(
            rule_type, CheckStatus.PASSED if ok else CheckStatus.FAILED, observed, expected, msg
        )

    if rule_type == "date_parseable":
        col = _col(params)
        target = str(params.get("target") or "timestamp")
        allow_null = bool(params.get("allow_null", False))
        row_count = _int(row.get("row_count"))
        non_null = _int(row.get("non_null_count"))
        null_count = _int(row.get("null_count"))
        matching = _int(row.get("matching_count"))
        non_parseable = non_null - matching
        invalid = non_parseable + (0 if allow_null else null_count)
        observed = {
            "column": col,
            "target": target,
            "row_count": row_count,
            "non_null_count": non_null,
            "null_count": null_count,
            "parseable_count": matching,
            "non_parseable_count": non_parseable,
            "invalid_count": invalid,
        }
        expected = {"column": col, "target": target, "allow_null": allow_null, "invalid_count": 0}
        ok = invalid == 0
        msg = (
            f"All {non_null} non-null value(s) in '{col}' parse as {target}."
            if ok
            else f"Column '{col}' has {non_parseable} value(s) that do not parse as {target}"
            + ("" if allow_null else f" and {null_count} NULL(s)")
            + "."
        )
        return _wrap(
            rule_type, CheckStatus.PASSED if ok else CheckStatus.FAILED, observed, expected, msg
        )

    raise ConnectorPermanentError(f"Unsupported rule type {rule_type!r}", code="unsupported_rule")


def build_referential_query(
    dialect: SqlDialect,
    from_sql: str,
    reference_from_sql: str,
    params: Mapping[str, Any],
) -> str:
    """LEFT JOIN against distinct reference keys; values never leave the source."""
    col = _q(dialect, _col(params))
    ref_col = _q(dialect, _col(params, "references_column"))
    return (
        f"SELECT COUNT(*) AS row_count, COUNT(child.{col}) AS non_null_count, "
        f"COUNT(*) - COUNT(child.{col}) AS null_count, "
        f"COALESCE(SUM(CASE WHEN child.{col} IS NOT NULL AND ref.{ref_col} IS NULL "
        f"THEN 1 ELSE 0 END), 0) AS orphan_count "
        f"FROM {from_sql} AS child "
        f"LEFT JOIN (SELECT DISTINCT {ref_col} FROM {reference_from_sql} "
        f"WHERE {ref_col} IS NOT NULL) AS ref ON ref.{ref_col} = child.{col}"
    )


def evaluate_referential_row(params: Mapping[str, Any], row: Mapping[str, Any]) -> CheckOutcome:
    col = _col(params)
    ref_asset = _col(params, "references_asset")
    ref_col = _col(params, "references_column")
    allow_null = bool(params.get("allow_null", False))
    row_count = _int(row.get("row_count"))
    non_null = _int(row.get("non_null_count"))
    null_count = _int(row.get("null_count"))
    orphans = _int(row.get("orphan_count"))
    invalid = orphans + (0 if allow_null else null_count)
    observed = {
        "column": col,
        "references_asset": ref_asset,
        "references_column": ref_col,
        "row_count": row_count,
        "non_null_count": non_null,
        "null_count": null_count,
        "orphan_count": orphans,
        "invalid_count": invalid,
    }
    expected = {
        "column": col,
        "references_asset": ref_asset,
        "references_column": ref_col,
        "allow_null": allow_null,
        "invalid_count": 0,
    }
    ok = invalid == 0
    if ok:
        msg = (
            f"All {non_null} non-null value(s) in '{col}' reference existing "
            f"'{ref_asset}.{ref_col}' values."
        )
    else:
        extra = ""
        if not allow_null and null_count:
            extra = f" and {null_count} NULL(s)"
        msg = (
            f"Column '{col}' has {orphans} orphan value(s) not present in "
            f"'{ref_asset}.{ref_col}'{extra}."
        )
    return _wrap(
        "referential_integrity",
        CheckStatus.PASSED if ok else CheckStatus.FAILED,
        observed,
        expected,
        msg,
    )


QueryExecutor = Callable[[str, list[Any], float], list[dict[str, Any]]]


def build_drift_stats_query(dialect: SqlDialect, from_sql: str, params: Mapping[str, Any]) -> str:
    col = _q(dialect, _col(params))
    return (
        f"SELECT COUNT(*) AS row_count, COUNT({col}) AS non_null_count, "
        f"MIN({col}) AS min_value, MAX({col}) AS max_value FROM {from_sql}"
    )


def build_drift_bucket_query(
    dialect: SqlDialect,
    from_sql: str,
    column: str,
    lo: float,
    hi: float,
    bins: int,
) -> tuple[str, list[Any]]:
    col = _q(dialect, column)
    as_float = dialect.float_cast(col)
    ph = dialect.placeholder
    buckets = max(int(bins), 2)
    width = (hi - lo) / buckets
    inner = f"FLOOR(({as_float} - {ph}) / {ph})"
    sql = (
        f"SELECT LEAST(GREATEST({inner}, 0), {buckets - 1}) AS bucket, COUNT(*) AS count "
        f"FROM {from_sql} WHERE {col} IS NOT NULL GROUP BY 1 ORDER BY 1"
    )
    return sql, [lo, width]


def run_distribution_drift_queries(
    dialect: SqlDialect,
    execute: QueryExecutor,
    from_sql: str,
    params: Mapping[str, Any],
    timeout: float,
) -> CheckOutcome:
    """Collect a histogram for a numeric column, preferring contract or baseline bounds.

    Returns an intermediate PASSED outcome whose ``observed`` holds the raw
    histogram; the engine evaluates PSI/JS drift against prior observations.
    """
    col = _col(params)
    method = str(params.get("method") or "psi")
    threshold = params.get("threshold")
    if threshold is None:
        threshold = 0.2 if method == "psi" else 0.1
    configured_bins = int(params.get("bins") or 10)
    stats_rows = execute(build_drift_stats_query(dialect, from_sql, params), [], timeout)
    stats = stats_rows[0] if stats_rows else {}
    row_count = _int(stats.get("row_count"))
    non_null = _int(stats.get("non_null_count"))
    min_value = stats.get("min_value")
    max_value = stats.get("max_value")

    expected: dict[str, Any] = {
        "column": col,
        "method": method,
        "threshold": float(threshold),
        "bins": configured_bins,
    }
    lo: float | None = None
    hi: float | None = None
    counts: list[int] = []
    if non_null > 0 and min_value is not None and max_value is not None:
        # 1) explicit contract bounds (min/max), 2) baseline bounds injected by the worker,
        # 3) current data range for the first observation.
        try:
            if params.get("min") is not None and params.get("max") is not None:
                lo, hi = float(params["min"]), float(params["max"])
            else:
                baseline_bounds = params.get("baseline_bounds")
                if (
                    isinstance(baseline_bounds, Mapping)
                    and baseline_bounds.get("lo") is not None
                    and baseline_bounds.get("hi") is not None
                    and float(baseline_bounds["hi"]) > float(baseline_bounds["lo"])
                ):
                    lo, hi = float(baseline_bounds["lo"]), float(baseline_bounds["hi"])
                else:
                    lo, hi = float(min_value), float(max_value)
            if hi > lo:
                sql, bind = build_drift_bucket_query(
                    dialect, from_sql, col, lo, hi, configured_bins
                )
                rows = execute(sql, bind, timeout)
                by_bucket = {
                    int(r["bucket"]): int(r["count"]) for r in rows if r.get("bucket") is not None
                }
                counts = [by_bucket.get(i, 0) for i in range(configured_bins)]
            else:
                counts = [non_null]
                hi = lo
        except (TypeError, ValueError) as exc:
            raise RuleEvaluationError(
                f"Column '{col}' is not numeric and cannot be histogrammed"
            ) from exc

    observed = {
        "column": col,
        "row_count": row_count,
        "non_null_count": non_null,
        "null_count": max(row_count - non_null, 0),
        "min_value": to_jsonable(min_value),
        "max_value": to_jsonable(max_value),
        "lo": lo,
        "hi": hi,
        "bins": len(counts),
        "counts": counts,
    }
    return _wrap(
        "distribution_drift",
        CheckStatus.PASSED,
        observed,
        expected,
        "Histogram collected; awaiting drift evaluation.",
    )


def evaluate_anomaly_metric_row(
    rule_type: str, params: Mapping[str, Any], row: Mapping[str, Any]
) -> CheckOutcome:
    """Return the raw metric observation for baseline-aware anomaly checks."""
    if rule_type == "row_count_anomaly":
        value = _int(row.get("value", row.get("row_count")))
        observed = {"metric": "row_count", "value": value, "row_count": value}
        return CheckOutcome(
            status=CheckStatus.PASSED,
            observed=observed,
            expected={"baseline": params.get("baseline")},
            message="Metric collected; awaiting baseline evaluation.",
        )
    if rule_type == "null_rate_anomaly":
        col = _col(params)
        row_count = _int(row.get("row_count"))
        null_count = _int(row.get("null_count"))
        pct = (null_count / row_count * 100.0) if row_count else 0.0
        observed = {
            "metric": f"null_rate:{col}",
            "column": col,
            "value": round(pct, 4),
            "row_count": row_count,
            "null_count": null_count,
            "null_percentage": round(pct, 4),
        }
        return CheckOutcome(
            status=CheckStatus.PASSED,
            observed=observed,
            expected={"baseline": params.get("baseline")},
            message="Metric collected; awaiting baseline evaluation.",
        )
    raise ConnectorPermanentError(
        f"Unsupported anomaly rule {rule_type!r}", code="unsupported_rule"
    )


def evaluate_schema_rule(
    rule_type: str, params: Mapping[str, Any], schema: SchemaSnapshot
) -> CheckOutcome:
    """Evaluate schema checks against an inspected schema snapshot."""
    names = [c.name for c in schema.columns]
    by_name = {c.name: c for c in schema.columns}

    if rule_type == "column_exists":
        col = _col(params)
        exists = col in by_name
        observed = {"column": col, "exists": exists, "column_count": len(names)}
        expected = {"column": col, "exists": True}
        msg = (
            f"Column '{col}' exists."
            if exists
            else f"Required column '{col}' is missing from the asset schema."
        )
        return _wrap(
            rule_type, CheckStatus.PASSED if exists else CheckStatus.FAILED, observed, expected, msg
        )

    if rule_type == "column_type":
        col = _col(params)
        types = list(params.get("types") or [])
        column = by_name.get(col)
        expected = {"column": col, "types": types}
        if column is None:
            observed = {"column": col, "exists": False, "data_type": None, "type_category": None}
            return _wrap(
                rule_type,
                CheckStatus.FAILED,
                observed,
                expected,
                f"Column '{col}' is missing; type cannot be checked.",
            )
        ok = column.type_category in types
        observed = {
            "column": col,
            "exists": True,
            "data_type": column.data_type,
            "type_category": column.type_category,
        }
        msg = (
            f"Column '{col}' has compatible type '{column.data_type}' ({column.type_category})."
            if ok
            else f"Column '{col}' has type '{column.data_type}' ({column.type_category}), expected one of {types}."
        )
        return _wrap(
            rule_type, CheckStatus.PASSED if ok else CheckStatus.FAILED, observed, expected, msg
        )

    if rule_type == "column_set":
        mode = str(params.get("mode", "allowlist"))
        columns = list(params.get("columns") or [])
        configured = set(columns)
        extra = sorted(c for c in names if c not in configured)
        blocked = sorted(c for c in names if c in configured)
        observed = {
            "mode": mode,
            "column_count": len(names),
            "unexpected_columns": extra if mode == "allowlist" else blocked,
        }
        expected = {"mode": mode, "columns": columns}
        if mode == "allowlist":
            ok = not extra
            msg = (
                f"Schema matches the allowlist ({len(names)} columns)."
                if ok
                else f"Unexpected column(s) present: {', '.join(extra)}."
            )
        else:
            ok = not blocked
            msg = (
                "None of the denied columns are present."
                if ok
                else f"Denied column(s) present: {', '.join(blocked)}."
            )
        return _wrap(
            rule_type, CheckStatus.PASSED if ok else CheckStatus.FAILED, observed, expected, msg
        )

    if rule_type == "column_nullability":
        col = _col(params)
        expected_nullable = bool(params.get("nullable"))
        column = by_name.get(col)
        expected = {"column": col, "nullable": expected_nullable}
        if column is None:
            observed = {"column": col, "exists": False, "nullable": None}
            return _wrap(
                rule_type,
                CheckStatus.FAILED,
                observed,
                expected,
                f"Column '{col}' is missing; nullability cannot be checked.",
            )
        ok = column.is_nullable == expected_nullable
        observed = {
            "column": col,
            "exists": True,
            "nullable": column.is_nullable,
            "data_type": column.data_type,
        }
        msg = (
            f"Column '{col}' nullability matches (nullable={column.is_nullable})."
            if ok
            else f"Column '{col}' is nullable={column.is_nullable}, expected nullable={expected_nullable}."
        )
        return _wrap(
            rule_type, CheckStatus.PASSED if ok else CheckStatus.FAILED, observed, expected, msg
        )

    raise ConnectorPermanentError(f"Unsupported schema rule {rule_type!r}", code="unsupported_rule")


__all__ = [
    "AGGREGATE_RULES",
    "ANOMALY_METRIC_RULES",
    "DRIFT_RULES",
    "SCHEMA_RULES",
    "SUPPORTED_RULES",
    "RuleEvaluationError",
    "build_drift_bucket_query",
    "build_drift_stats_query",
    "build_metric_query",
    "build_referential_query",
    "evaluate_anomaly_metric_row",
    "evaluate_metric_row",
    "evaluate_referential_row",
    "evaluate_schema_rule",
    "run_distribution_drift_queries",
]
