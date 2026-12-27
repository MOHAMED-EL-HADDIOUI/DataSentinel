from __future__ import annotations

from collections.abc import Sequence

import pytest
from datasentinel_connectors_base import (
    AssetRef,
    CompiledCheck,
    ExecutionOptions,
    MySQLDialect,
    PostgresDialect,
    build_metric_query,
)
from datasentinel_connectors_base.errors import (
    ConnectorPermanentError,
    ConnectorUnsafeError,
)
from datasentinel_connectors_base.models import (
    ProfileOptions,
    SchemaColumn,
    categorize_type,
    new_schema_snapshot,
)
from datasentinel_connectors_mysql import MySQLConnector, validate_source_host
from datasentinel_domain.enums import SourceType
from datasentinel_profiler.runner import run_profile_pipeline
from datasentinel_profiler.sql import profile_column_query

pytestmark = pytest.mark.unit

MYSQL = MySQLDialect()
FROM = "`analytics`.`orders`"


def test_mysql_dialect_quoting_and_compiled_sql() -> None:
    assert MYSQL.quote_ident("order_id") == "`order_id`"
    assert MYSQL.quote_ident("weird`name") == "`weird``name`"
    assert MYSQL.qualified(["analytics", "orders"]) == "`analytics`.`orders`"
    with pytest.raises(ConnectorUnsafeError):
        MYSQL.quote_ident("bad\x00name")
    with pytest.raises(ConnectorUnsafeError):
        MYSQL.quote_ident("")

    evil = "x`; DROP TABLE users; --"
    sql, params = build_metric_query("not_null", {"column": evil}, MYSQL, FROM)
    assert "`x``; DROP TABLE users; --`" in sql
    assert params == []

    payload = "paid'); DROP TABLE orders; --"
    sql, params = build_metric_query(
        "accepted_values", {"column": "status", "values": ["pending", payload]}, MYSQL, FROM
    )
    assert payload not in sql
    assert params == ["pending", payload]
    assert sql.count("%s") == 2

    regex_sql, regex_params = build_metric_query(
        "regex", {"column": "code", "pattern": "^[A-Z]{2}$"}, MYSQL, FROM
    )
    assert "REGEXP_LIKE(CAST(`code` AS CHAR), %s, 'c')" in regex_sql
    assert regex_params == ["^[A-Z]{2}$"]

    length_sql, length_params = build_metric_query(
        "string_length", {"column": "code", "min_length": 2, "max_length": 4}, MYSQL, FROM
    )
    assert "CHAR_LENGTH(CAST(`code` AS CHAR)) < %s" in length_sql
    assert length_params == [2, 4]

    date_sql, date_params = build_metric_query(
        "date_parseable",
        {"column": "created_on", "target": "date"},
        MYSQL,
        FROM,
    )
    assert "REGEXP_LIKE" in date_sql and "AS DATE" in date_sql
    assert date_params == []
    ts_sql, _ = build_metric_query(
        "date_parseable",
        {"column": "created_on", "target": "timestamp"},
        MYSQL,
        FROM,
    )
    assert "REGEXP_LIKE" in ts_sql and "AS DATETIME" in ts_sql
    assert MYSQL.sample_fraction_predicate() == "RAND() < "
    assert MYSQL.float_cast("x") == "CAST(x AS DOUBLE)"
    assert MYSQL.length_expr("x") == "CHAR_LENGTH(CAST(x AS CHAR))"


def test_mysql_numeric_profile_is_single_query_pipeline() -> None:
    assert MYSQL.supports_aggregate_quantiles is False
    column = SchemaColumn(
        name="amount",
        data_type="decimal(10,2)",
        type_category="decimal",
        ordinal_position=1,
    )
    column_sql = profile_column_query(MYSQL, "`db`.`orders`", column)
    assert "ROW_NUMBER() OVER (ORDER BY (`amount` IS NULL), CAST(`amount` AS DOUBLE))" in (
        column_sql
    )
    assert "SUM(CASE WHEN `amount` IS NOT NULL THEN 1 ELSE 0 END) OVER ()" in column_sql
    assert "AVG(ds_float)" in column_sql and "STDDEV_SAMP(ds_float)" in column_sql
    assert "q_0_25" in column_sql and "q_0_5" in column_sql and "q_0_75" in column_sql
    assert "q_0_9" in column_sql and "q_0_99" in column_sql
    assert "PERCENTILE_CONT" not in column_sql
    pg_sql = profile_column_query(PostgresDialect(), '"db"."orders"', column)
    assert "PERCENTILE_CONT" in pg_sql

    schema = new_schema_snapshot([column])
    calls: list[tuple[str, list[object]]] = []

    def execute(sql: str, params: Sequence[object], timeout: float) -> list[dict[str, object]]:
        calls.append((sql, list(params)))
        if "ROW_NUMBER() OVER" in sql:
            return [
                {
                    "row_count": 2,
                    "non_null_count": 2,
                    "distinct_count": 2,
                    "min_value": 1,
                    "max_value": 2,
                    "mean_value": 1.5,
                    "stddev_value": 0.7071,
                    "q_0_25": 1.25,
                    "q_0_5": 1.5,
                    "q_0_75": 1.75,
                    "q_0_9": 1.9,
                    "q_0_99": 1.99,
                }
            ]
        if "GROUP BY 1" in sql:
            return [{"bucket": 0, "count": 1}, {"bucket": 9, "count": 1}]
        if sql.startswith("SELECT COUNT(*) AS row_count FROM"):
            return [{"row_count": 2}]
        raise AssertionError(sql)

    result = run_profile_pipeline(
        dialect=MYSQL,
        execute=execute,
        source_sql="`db`.`orders`",
        schema=schema,
        options=ProfileOptions(strategy="SAMPLE", sample_percent=100.0),
        connector_name="mysql",
    )
    assert result.table.is_exact is False
    assert result.table.notes and "RAND()" in result.table.notes[0]
    assert any("RAND() < 1.000000" in sql for sql, _ in calls)
    assert sum("ROW_NUMBER() OVER" in sql for sql, _ in calls) == 1
    cols = {c.name: c for c in result.table.columns}
    assert cols["amount"].min_value == 1
    assert cols["amount"].max_value == 2
    assert cols["amount"].quantiles == {
        "p25": 1.25,
        "p50": 1.5,
        "p75": 1.75,
        "p90": 1.9,
        "p99": 1.99,
    }
    assert cols["amount"].histogram and sum(b["count"] for b in cols["amount"].histogram) == 2


def test_mysql_connector_declares_rsa_auth_dependency() -> None:
    import importlib.metadata as md

    requires = md.requires("datasentinel-connectors-mysql") or []
    assert any("pymysql[rsa]" in requirement for requirement in requires), requires


def test_mysql_config_validation_and_capabilities() -> None:
    conn = MySQLConnector({"host": "127.0.0.1", "database": "analytics", "user": "reader"}, {})
    caps = conn.get_capabilities()
    assert caps.source_type is SourceType.MYSQL
    assert caps.sql_pushdown is True and caps.read_only_transactions is True
    assert caps.query_cancellation is True and caps.schema_inspection is True
    assert {"date_parseable", "referential_integrity", "distribution_drift"} <= set(
        caps.check_rules
    )
    assert categorize_type("mediumint") == "integer"
    assert categorize_type("longtext") == "string"

    for config in (
        {"host": "mysql://user:pw@host/db", "database": "d", "user": "u"},
        {"host": "localhost", "database": "d", "user": "u", "port": 99999},
        {"host": "localhost", "database": "d", "user": "u", "sslmode": "bogus"},
        {"host": "localhost", "database": "d", "user": "u", "ssl_ca": "/tmp/bad\x00ca"},
    ):
        with pytest.raises(ConnectorPermanentError) as exc:
            MySQLConnector(config, {}, allow_private_hosts=True)
        assert exc.value.code == "invalid_config"

    missing_ca = MySQLConnector(
        {
            "host": "127.0.0.1",
            "database": "d",
            "user": "u",
            "sslmode": "verify-ca",
            "ssl_ca": "/no/such/ca.pem",
        },
        {},
        allow_private_hosts=True,
    )
    result = missing_ca.test_connection()
    assert result.ok is False and "CA certificate" in result.message


def test_mysql_ssrf_host_policy_shared() -> None:
    with pytest.raises(ConnectorUnsafeError):
        validate_source_host("169.254.169.254", 3306, allow_private_hosts=True)
    with pytest.raises(ConnectorUnsafeError):
        validate_source_host("127.0.0.1", 3306, allow_private_hosts=False)
    with pytest.raises(ConnectorUnsafeError):
        validate_source_host("10.1.2.3", 3306, allow_private_hosts=False)
    assert validate_source_host("127.0.0.1", 3306, allow_private_hosts=True) == "127.0.0.1"
    with pytest.raises(ConnectorPermanentError):
        validate_source_host("does-not-exist.invalid", 3306, allow_private_hosts=True)
    blocked = MySQLConnector(
        {"host": "127.0.0.1", "database": "d", "user": "u"}, {}, allow_private_hosts=False
    )
    result = blocked.test_connection()
    assert result.ok is False and "blocked" in result.message.lower()


def test_mysql_check_asset_validation_does_not_connect() -> None:
    conn = MySQLConnector({"host": "127.0.0.1", "database": "analytics", "user": "reader"}, {})
    with pytest.raises(ConnectorPermanentError) as exc:
        conn.execute_check(
            AssetRef(qualified_name="orders", asset_type="table"),
            CompiledCheck(check_key="c", rule_type="not_null", params={"column": "id"}),
            ExecutionOptions(),
        )
    assert exc.value.code == "invalid_asset"
    with pytest.raises(ConnectorPermanentError):
        conn.inspect_schema(AssetRef(qualified_name="other.orders", asset_type="table"))
