from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from datasentinel_connectors_base import (
    DuckDBDialect,
    PostgresDialect,
    build_metric_query,
    evaluate_metric_row,
    evaluate_schema_rule,
)
from datasentinel_connectors_base.dialect import SqlDialect
from datasentinel_connectors_base.errors import ConnectorPermanentError, ConnectorUnsafeError
from datasentinel_connectors_base.models import SchemaColumn, new_schema_snapshot
from datasentinel_domain.enums import CheckStatus

pytestmark = pytest.mark.unit

PG = PostgresDialect()
DUCK = DuckDBDialect()
FROM = '"analytics"."orders"'


def test_identifier_quoting_and_injection_safety() -> None:
    dialect = SqlDialect()
    assert dialect.quote_ident("order_id") == '"order_id"'
    assert dialect.quote_ident('weird"name') == '"weird""name"'
    assert dialect.qualified(["analytics", "orders"]) == '"analytics"."orders"'
    with pytest.raises(ConnectorUnsafeError):
        dialect.quote_ident("bad\x00name")
    with pytest.raises(ConnectorUnsafeError):
        dialect.quote_ident("")
    # Column named like an injection payload stays a single quoted identifier.
    evil = 'x"; DROP TABLE users; --'
    sql, params = build_metric_query("not_null", {"column": evil}, PG, FROM)
    assert '"x""; DROP TABLE users; --"' in sql
    assert params == []


def test_values_are_bound_as_parameters_not_interpolated() -> None:
    payload = "paid'); DROP TABLE orders; --"
    sql, params = build_metric_query(
        "accepted_values", {"column": "status", "values": ["pending", payload]}, PG, FROM
    )
    assert payload not in sql
    assert params == ["pending", payload]
    assert sql.count("%s") == 2
    # DuckDB uses positional ? placeholders.
    dsql, dparams = build_metric_query(
        "accepted_values", {"column": "status", "values": ["pending", "paid"]}, DUCK, "orders"
    )
    assert dsql.count("?") == 2 and "%s" not in dsql
    assert dparams == ["pending", "paid"]


def test_dialect_specific_sql() -> None:
    pg_sql, _ = build_metric_query("regex", {"column": "code", "pattern": "^A"}, PG, FROM)
    duck_sql, _ = build_metric_query("regex", {"column": "code", "pattern": "^A"}, DUCK, "orders")
    assert 'CAST("code" AS TEXT) ~ %s' in pg_sql
    assert 'regexp_matches(CAST("code" AS TEXT), ?)' in duck_sql
    assert PG.float_cast("x") == "CAST(x AS DOUBLE PRECISION)"
    assert DUCK.float_cast("x") == "CAST(x AS DOUBLE)"
    assert "PERCENTILE_CONT(0.5) WITHIN GROUP" in PG.quantile_expr("x", 0.5)
    assert DUCK.quantile_expr("x", 0.5) == "QUANTILE_CONT(x, 0.5)"
    sql, params = build_metric_query(
        "string_length", {"column": "code", "min_length": 2, "max_length": 4}, PG, FROM
    )
    assert 'LENGTH(CAST("code" AS TEXT)) < %s' in sql
    assert params == [2, 4]


def test_unknown_rule_rejected() -> None:
    with pytest.raises(ConnectorPermanentError):
        build_metric_query("drop_table", {}, PG, FROM)


# ---- rule evaluations ----
def test_not_null_and_null_percentage() -> None:
    row = {"row_count": 100, "non_null_count": 98, "null_count": 2}
    out = evaluate_metric_row("not_null", {"column": "id"}, row)
    assert out.status is CheckStatus.FAILED
    assert out.observed["null_count"] == 2
    out = evaluate_metric_row(
        "not_null", {"column": "id"}, {"row_count": 100, "non_null_count": 100, "null_count": 0}
    )
    assert out.status is CheckStatus.PASSED
    out = evaluate_metric_row("null_percentage", {"column": "id", "max_percentage": 2.0}, row)
    assert out.status is CheckStatus.PASSED and out.observed["null_percentage"] == 2.0
    out = evaluate_metric_row("null_percentage", {"column": "id", "max_percentage": 1.99}, row)
    assert out.status is CheckStatus.FAILED
    # Empty table: 0% nulls, passes.
    out = evaluate_metric_row(
        "null_percentage",
        {"column": "id", "max_percentage": 0.0},
        {"row_count": 0, "non_null_count": 0, "null_count": 0},
    )
    assert out.status is CheckStatus.PASSED


def test_unique_and_duplicate_rows() -> None:
    row = {
        "duplicate_groups": 2,
        "duplicate_rows": 3,
        "rows_in_duplicate_groups": 7,
        "row_count": 50,
    }
    out = evaluate_metric_row("unique", {"columns": ["id"]}, row)
    assert out.status is CheckStatus.FAILED and out.observed["duplicate_groups"] == 2
    out = evaluate_metric_row(
        "unique",
        {"columns": ["id"]},
        {**row, "duplicate_groups": 0, "duplicate_rows": 0, "rows_in_duplicate_groups": 0},
    )
    assert out.status is CheckStatus.PASSED
    out = evaluate_metric_row("duplicate_rows", {"columns": ["a", "b"], "max_count": 5}, row)
    assert out.status is CheckStatus.PASSED


def test_duplicate_rows_percentage_threshold() -> None:
    row = {
        "duplicate_groups": 2,
        "duplicate_rows": 3,
        "rows_in_duplicate_groups": 7,
        "row_count": 50,
    }
    out = evaluate_metric_row(
        "duplicate_rows", {"columns": ["a", "b"], "max_count": 5, "max_percentage": 5.0}, row
    )
    assert out.status is CheckStatus.FAILED
    assert out.observed["duplicate_percentage"] == 6.0


def test_value_bounds_rules() -> None:
    row = {"row_count": 10, "non_null_count": 10, "min_value": -5, "max_value": 120}
    assert (
        evaluate_metric_row("min_value", {"column": "x", "min": 0}, row).status
        is CheckStatus.FAILED
    )
    assert (
        evaluate_metric_row("min_value", {"column": "x", "min": -5}, row).status
        is CheckStatus.PASSED
    )
    assert (
        evaluate_metric_row("max_value", {"column": "x", "max": 100}, row).status
        is CheckStatus.FAILED
    )
    assert (
        evaluate_metric_row("range", {"column": "x", "min": -5, "max": 120}, row).status
        is CheckStatus.PASSED
    )
    assert (
        evaluate_metric_row(
            "range", {"column": "x", "min": -5, "max": 120, "max_inclusive": False}, row
        ).status
        is CheckStatus.FAILED
    )
    assert (
        evaluate_metric_row(
            "range", {"column": "x", "min": -5, "max": 120, "min_inclusive": False}, row
        ).status
        is CheckStatus.FAILED
    )
    # All nulls -> failed, not a crash.
    out = evaluate_metric_row(
        "min_value",
        {"column": "x", "min": 0},
        {"row_count": 5, "non_null_count": 0, "min_value": None, "max_value": None},
    )
    assert out.status is CheckStatus.FAILED
    # Non-numeric actual value -> safe evaluation error.
    from datasentinel_connectors_base.rule_sql import RuleEvaluationError

    with pytest.raises(RuleEvaluationError):
        evaluate_metric_row(
            "min_value",
            {"column": "x", "min": 0},
            {"row_count": 1, "non_null_count": 1, "min_value": "abc", "max_value": "abc"},
        )


def test_accepted_values() -> None:
    params = {"column": "status", "values": ["pending", "paid"], "allow_null": False}
    row = {"row_count": 100, "non_null_count": 98, "null_count": 2, "out_of_set_count": 1}
    out = evaluate_metric_row("accepted_values", params, row)
    assert out.status is CheckStatus.FAILED and out.observed["invalid_count"] == 3
    out = evaluate_metric_row("accepted_values", {**params, "allow_null": True}, row)
    assert out.observed["invalid_count"] == 1 and out.status is CheckStatus.FAILED
    out = evaluate_metric_row(
        "accepted_values", {**params, "allow_null": True}, {**row, "out_of_set_count": 0}
    )
    assert out.status is CheckStatus.PASSED


def test_regex_and_string_length() -> None:
    row = {"row_count": 10, "non_null_count": 8, "null_count": 2, "matching_count": 7}
    out = evaluate_metric_row(
        "regex", {"column": "email", "pattern": "x", "allow_null": False}, row
    )
    assert out.status is CheckStatus.FAILED and out.observed["invalid_count"] == 3
    out = evaluate_metric_row("regex", {"column": "email", "pattern": "x", "allow_null": True}, row)
    assert out.status is CheckStatus.FAILED and out.observed["invalid_count"] == 1
    out = evaluate_metric_row(
        "regex",
        {"column": "email", "pattern": "x", "allow_null": True},
        {**row, "matching_count": 8},
    )
    assert out.status is CheckStatus.PASSED
    lrow = {
        "row_count": 10,
        "non_null_count": 10,
        "null_count": 0,
        "min_length": 1,
        "max_length": 9,
        "below_min_count": 1,
        "above_max_count": 2,
    }
    out = evaluate_metric_row(
        "string_length",
        {"column": "code", "min_length": 2, "max_length": 8, "allow_null": False},
        lrow,
    )
    assert out.status is CheckStatus.FAILED and out.observed["invalid_count"] == 3
    out = evaluate_metric_row(
        "string_length",
        {"column": "code", "min_length": 2, "max_length": 8, "allow_null": True},
        {**lrow, "below_min_count": 0, "above_max_count": 0},
    )
    assert out.status is CheckStatus.PASSED


def test_row_count_and_freshness() -> None:
    assert (
        evaluate_metric_row("row_count", {"min_rows": 5, "max_rows": 10}, {"row_count": 7}).status
        is CheckStatus.PASSED
    )
    assert (
        evaluate_metric_row("row_count", {"min_rows": 5, "max_rows": 10}, {"row_count": 11}).status
        is CheckStatus.FAILED
    )
    assert (
        evaluate_metric_row("row_count", {"min_rows": 5, "max_rows": 10}, {"row_count": 4}).status
        is CheckStatus.FAILED
    )
    now = datetime.now(UTC)
    fresh = evaluate_metric_row(
        "freshness",
        {"column": "created_at", "max_delay": "1h", "allow_future": True},
        {"row_count": 3, "non_null_count": 3, "max_value": now - timedelta(minutes=5)},
    )
    assert fresh.status is CheckStatus.PASSED
    stale = evaluate_metric_row(
        "freshness",
        {"column": "created_at", "max_delay": "1h", "allow_future": True},
        {"row_count": 3, "non_null_count": 3, "max_value": now - timedelta(hours=2)},
    )
    assert stale.status is CheckStatus.FAILED and stale.observed["delay_seconds"] > 3600
    empty = evaluate_metric_row(
        "freshness",
        {"column": "created_at", "max_delay": "1h", "allow_future": True},
        {"row_count": 3, "non_null_count": 0, "max_value": None},
    )
    assert empty.status is CheckStatus.FAILED
    future = evaluate_metric_row(
        "freshness",
        {"column": "created_at", "max_delay": "1h", "allow_future": False},
        {"row_count": 1, "non_null_count": 1, "max_value": now + timedelta(hours=2)},
    )
    assert future.status is CheckStatus.FAILED and future.observed["is_future"] is True
    future_ok = evaluate_metric_row(
        "freshness",
        {"column": "created_at", "max_delay": "1h", "allow_future": True},
        {"row_count": 1, "non_null_count": 1, "max_value": now + timedelta(hours=2)},
    )
    assert future_ok.status is CheckStatus.PASSED
    date_val = evaluate_metric_row(
        "freshness",
        {"column": "d", "max_delay": "1000w", "allow_future": True},
        {"row_count": 1, "non_null_count": 1, "max_value": now.date()},
    )
    assert date_val.status is CheckStatus.PASSED


def test_sql_predicate_evaluation() -> None:
    ok = evaluate_metric_row(
        "sql_predicate", {"predicate": "amount > 0"}, {"row_count": 10, "satisfied_count": 10}
    )
    assert ok.status is CheckStatus.PASSED
    bad = evaluate_metric_row(
        "sql_predicate", {"predicate": "amount > 0"}, {"row_count": 10, "satisfied_count": 7}
    )
    assert bad.status is CheckStatus.FAILED and bad.observed["invalid_count"] == 3
    sql, params = build_metric_query("sql_predicate", {"predicate": "amount > 0"}, PG, FROM)
    assert "CASE WHEN (amount > 0) THEN 1 ELSE 0 END" in sql and params == []


def _schema():
    return new_schema_snapshot(
        [
            SchemaColumn(
                name="id",
                data_type="integer",
                type_category="integer",
                is_nullable=False,
                ordinal_position=1,
            ),
            SchemaColumn(
                name="name",
                data_type="character varying(50)",
                type_category="string",
                is_nullable=True,
                ordinal_position=2,
            ),
            SchemaColumn(
                name="created_at",
                data_type="timestamp with time zone",
                type_category="timestamp",
                is_nullable=False,
                ordinal_position=3,
            ),
        ]
    )


def test_schema_rules() -> None:
    schema = _schema()
    assert len(schema.fingerprint) == 64
    assert (
        evaluate_schema_rule("column_exists", {"column": "id"}, schema).status is CheckStatus.PASSED
    )
    assert (
        evaluate_schema_rule("column_exists", {"column": "missing"}, schema).status
        is CheckStatus.FAILED
    )
    assert (
        evaluate_schema_rule("column_type", {"column": "id", "types": ["integer"]}, schema).status
        is CheckStatus.PASSED
    )
    assert (
        evaluate_schema_rule("column_type", {"column": "name", "types": ["integer"]}, schema).status
        is CheckStatus.FAILED
    )
    assert (
        evaluate_schema_rule(
            "column_type", {"column": "missing", "types": ["integer"]}, schema
        ).status
        is CheckStatus.FAILED
    )
    allow = evaluate_schema_rule(
        "column_set", {"mode": "allowlist", "columns": ["id", "name", "created_at"]}, schema
    )
    assert allow.status is CheckStatus.PASSED
    allow_bad = evaluate_schema_rule(
        "column_set", {"mode": "allowlist", "columns": ["id", "name"]}, schema
    )
    assert allow_bad.status is CheckStatus.FAILED and allow_bad.observed["unexpected_columns"] == [
        "created_at"
    ]
    deny = evaluate_schema_rule("column_set", {"mode": "denylist", "columns": ["password"]}, schema)
    assert deny.status is CheckStatus.PASSED
    deny_bad = evaluate_schema_rule("column_set", {"mode": "denylist", "columns": ["name"]}, schema)
    assert deny_bad.status is CheckStatus.FAILED
    assert (
        evaluate_schema_rule(
            "column_nullability", {"column": "id", "nullable": False}, schema
        ).status
        is CheckStatus.PASSED
    )
    assert (
        evaluate_schema_rule(
            "column_nullability", {"column": "name", "nullable": False}, schema
        ).status
        is CheckStatus.FAILED
    )
    # Fingerprint changes when a column changes.
    changed = new_schema_snapshot(
        [
            *schema.columns,
            SchemaColumn(
                name="extra",
                data_type="text",
                type_category="string",
                is_nullable=True,
                ordinal_position=4,
            ),
        ]
    )
    assert changed.fingerprint != schema.fingerprint
