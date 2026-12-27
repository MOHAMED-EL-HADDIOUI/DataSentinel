from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pymysql
import pytest
from datasentinel_connectors_base import (
    AssetRef,
    CompiledCheck,
    ConnectorPermanentError,
    ExecutionOptions,
    ProfileOptions,
)
from datasentinel_connectors_mysql import MySQLConnector
from datasentinel_domain.enums import CheckStatus, SourceType

pytestmark = pytest.mark.integration

HOST = os.environ.get("MYSQL_TEST_HOST", "127.0.0.1")
PORT = int(os.environ.get("MYSQL_TEST_PORT", "3306"))
DATABASE = os.environ.get("MYSQL_TEST_DATABASE", "datasentinel_mysql_source")
USER = os.environ.get("MYSQL_TEST_USER", "datasentinel")
PASSWORD = os.environ.get("MYSQL_TEST_PASSWORD", "datasentinel")


def _write_connection() -> pymysql.connections.Connection:
    return pymysql.connect(
        host=HOST,
        port=PORT,
        user=USER,
        password=PASSWORD,
        database=DATABASE,
        connect_timeout=2,
        autocommit=True,
    )


def _run(conn: MySQLConnector, ref: AssetRef, rule: str, **params: Any):
    return conn.execute_check(
        ref,
        CompiledCheck(check_key=f"test-{rule}", rule_type=rule, params=params),
        ExecutionOptions(timeout_seconds=20),
    )


@pytest.fixture(scope="module")
def mysql_fixture() -> Iterator[dict[str, Any]]:
    try:
        raw = _write_connection()
    except pymysql.MySQLError as exc:  # pragma: no cover - infra dependent
        pytest.skip(f"MySQL test infrastructure is not available: {exc}")
    with raw.cursor() as cur:
        cur.execute("DROP VIEW IF EXISTS ds_contract_paid_orders")
        cur.execute("DROP TABLE IF EXISTS ds_contract_orders")
        cur.execute("DROP TABLE IF EXISTS ds_contract_customers")
        cur.execute("DROP TABLE IF EXISTS ds_contract_case")
        cur.execute("DROP TABLE IF EXISTS ds_contract_edge_cases")
        cur.execute(
            """
            CREATE TABLE ds_contract_customers (
                id INT PRIMARY KEY,
                full_name VARCHAR(60) NOT NULL,
                country VARCHAR(2),
                is_active TINYINT(1) NOT NULL,
                lifetime_value DECIMAL(10,2),
                signup_date DATE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )
        cur.execute(
            """
            INSERT INTO ds_contract_customers
              (id, full_name, country, is_active, lifetime_value, signup_date)
            VALUES
              (1, 'Ada Lovelace', 'GB', 1, 100.50, '2025-01-02'),
              (2, 'Ben Müller', 'DE', 0, 200.25, '2025-02-03'),
              (3, 'Cy', 'FR', 1, NULL, NULL)
            """
        )
        cur.execute(
            """
            CREATE TABLE ds_contract_orders (
                order_id INT NOT NULL,
                customer_id INT,
                status VARCHAR(20),
                total_amount DECIMAL(10,2),
                currency VARCHAR(10),
                created_at DATETIME,
                raw_ts VARCHAR(40),
                note TEXT,
                payload JSON
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )
        cur.execute(
            """
            INSERT INTO ds_contract_orders
              (order_id, customer_id, status, total_amount, currency, created_at, raw_ts, note, payload)
            VALUES
              (1, 1, 'paid', 10.50, 'USD', '2026-12-19 10:00:00',
               '2026-12-19T10:00:00', 'ok', '{"a": 1}'),
              (2, 2, 'paid', 20.00, 'USD', '2026-12-19 11:00:00',
               '2026-12-19T11:00:00', 'hello', '{"a": 2}'),
              (3, 999, 'unknown', 30.25, 'US', '2026-12-19 12:00:00',
               'not-a-date', NULL, '[]'),
              (4, NULL, 'pending', 40.00, 'EUR', '2026-12-19 13:00:00',
               '2026-12-19', 'x', NULL)
            """
        )
        cur.execute(
            "CREATE VIEW ds_contract_paid_orders AS "
            "SELECT * FROM ds_contract_orders WHERE status = 'paid'"
        )
        cur.execute(
            "CREATE TABLE ds_contract_case (id INT, code VARCHAR(20)) "
            "ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
        )
        cur.execute("INSERT INTO ds_contract_case VALUES (1, 'A'), (2, 'a'), (3, 'B')")
        cur.execute(
            "CREATE TABLE ds_contract_edge_cases ("
            "id INT, flag TINYINT(1), raw_date VARCHAR(40), raw_ts VARCHAR(40)"
            ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
        )
        cur.execute(
            """
            INSERT INTO ds_contract_edge_cases VALUES
              (1, 0, '2024-01-01', '2024-01-01 00:00:00'),
              (2, 1, '2024-01-01abc', '2024-01-01abc'),
              (3, 2, '2024-02-31', '2024-02-31 10:00:00'),
              (4, 0, '0000-00-00', '0000-00-00 00:00:00'),
              (5, NULL, NULL, NULL)
            """
        )
    raw.close()
    yield {"database": DATABASE}
    with _write_connection() as raw, raw.cursor() as cur:
        cur.execute("DROP VIEW IF EXISTS ds_contract_paid_orders")
        cur.execute("DROP TABLE IF EXISTS ds_contract_orders")
        cur.execute("DROP TABLE IF EXISTS ds_contract_customers")
        cur.execute("DROP TABLE IF EXISTS ds_contract_case")
        cur.execute("DROP TABLE IF EXISTS ds_contract_edge_cases")
        cur.execute("DROP TABLE IF EXISTS ds_contract_should_fail")


def test_mysql_connector_discovery_schema_profile_and_checks(
    mysql_fixture: dict[str, Any],
) -> None:
    database = mysql_fixture["database"]
    config = {
        "host": HOST,
        "port": PORT,
        "database": database,
        "user": USER,
        "sslmode": "prefer",
    }
    conn = MySQLConnector(config, {"password": PASSWORD}, allow_private_hosts=True)
    try:
        caps = conn.get_capabilities()
        assert caps.source_type is SourceType.MYSQL
        assert caps.read_only_transactions is True and caps.query_cancellation is True
        assert caps.sql_pushdown is True and caps.schema_inspection is True
        assert set(caps.profile_strategies) == {"FULL", "SAMPLE"}
        assert {"date_parseable", "referential_integrity", "distribution_drift"} <= set(
            caps.check_rules
        )
        tested = conn.test_connection()
        assert tested.ok is True and tested.server_version and "8." in tested.server_version

        discovered = conn.discover_assets()
        names = {a.qualified_name: a.asset_type for a in discovered}
        assert names[f"{database}.ds_contract_customers"] == "table"
        assert names[f"{database}.ds_contract_orders"] == "table"
        assert names[f"{database}.ds_contract_paid_orders"] == "view"

        customers_ref = AssetRef(
            qualified_name=f"{database}.ds_contract_customers", asset_type="table"
        )
        orders_ref = AssetRef(qualified_name=f"{database}.ds_contract_orders", asset_type="table")
        customers_schema = conn.inspect_schema(customers_ref)
        cats = {c.name: c for c in customers_schema.columns}
        assert cats["id"].type_category == "integer" and cats["id"].is_nullable is False
        assert cats["is_active"].data_type == "tinyint(1)"
        assert cats["is_active"].type_category == "integer"
        assert cats["lifetime_value"].type_category == "decimal"
        assert cats["signup_date"].type_category == "date"
        assert cats["full_name"].data_type == "varchar(60)"
        orders_schema = conn.inspect_schema(orders_ref)
        order_cats = {c.name: c.type_category for c in orders_schema.columns}
        assert order_cats["created_at"] == "timestamp"
        assert order_cats["payload"] == "json"
        assert order_cats["note"] == "string"

        full = conn.profile(
            orders_ref,
            ProfileOptions(strategy="FULL", include_top_values=True, top_values_limit=2),
        )
        assert full.table.is_exact is True and full.table.row_count == 4
        assert full.table.connector == "mysql" and full.table.size_bytes is not None
        assert full.table.size_bytes >= 0
        cols = {c.name: c for c in full.table.columns}
        assert cols["total_amount"].min_value == 10.5
        assert cols["total_amount"].max_value == 40.0
        assert cols["total_amount"].mean == pytest.approx(25.1875)
        assert cols["total_amount"].stddev is not None and cols["total_amount"].stddev > 0
        assert cols["total_amount"].quantiles["p25"] == pytest.approx(17.625)
        assert cols["total_amount"].quantiles["p50"] == pytest.approx(25.125)
        assert cols["total_amount"].quantiles["p75"] == pytest.approx(32.6875)
        assert sum(b["count"] for b in cols["total_amount"].histogram or []) == 4
        assert len(cols["total_amount"].histogram or []) == 10
        assert cols["status"].min_length == 4 and cols["status"].max_length == 7
        assert cols["status"].avg_length == pytest.approx(5.5)
        assert cols["status"].top_values is not None
        assert cols["status"].top_values[0] == {"value": "paid", "count": 2}

        customers_full = conn.profile(customers_ref, ProfileOptions(strategy="FULL"))
        ccols = {c.name: c for c in customers_full.table.columns}
        assert ccols["full_name"].max_length == 12
        assert ccols["full_name"].avg_length == pytest.approx(8.0, abs=0.01)

        sampled = conn.profile(orders_ref, ProfileOptions(strategy="SAMPLE", sample_percent=100.0))
        assert sampled.table.is_exact is False and sampled.table.strategy == "SAMPLE"
        assert sampled.table.sample_percent == 100.0
        assert sampled.table.row_count == 4
        assert any("approximate" in note.lower() for note in sampled.table.notes)
        for _ in range(3):
            partial = conn.profile(
                orders_ref, ProfileOptions(strategy="SAMPLE", sample_percent=50.0)
            )
            for col in partial.table.columns:
                if col.quantiles:
                    assert col.min_value is not None and col.max_value is not None
                    for quantile in col.quantiles.values():
                        assert col.min_value <= quantile <= col.max_value

        incremental = conn.profile(
            orders_ref,
            ProfileOptions(
                strategy="INCREMENTAL", incremental_column="order_id", incremental_since=2
            ),
        )
        assert incremental.table.row_count == 2
        assert incremental.table.incremental_watermark == "4"
        by_ts = conn.profile(
            orders_ref,
            ProfileOptions(
                strategy="INCREMENTAL",
                incremental_column="created_at",
                incremental_since="2026-12-19T12:00:00",
            ),
        )
        assert by_ts.table.row_count == 1

        assert _run(conn, orders_ref, "not_null", column="order_id").status is CheckStatus.PASSED
        nulls = _run(conn, orders_ref, "not_null", column="customer_id")
        assert nulls.status is CheckStatus.FAILED and nulls.observed["null_count"] == 1
        assert _run(conn, orders_ref, "unique", columns=["order_id"]).status is CheckStatus.PASSED
        assert (
            _run(
                conn, orders_ref, "accepted_values", column="status", values=["paid", "pending"]
            ).status
            is CheckStatus.FAILED
        )
        assert (
            _run(conn, orders_ref, "min_value", column="total_amount", min=11).status
            is CheckStatus.FAILED
        )
        assert (
            _run(conn, orders_ref, "max_value", column="total_amount", max=40).status
            is CheckStatus.PASSED
        )
        assert (
            _run(conn, orders_ref, "range", column="total_amount", min=10, max=41).status
            is CheckStatus.PASSED
        )
        regex_fail = _run(conn, orders_ref, "regex", column="currency", pattern="^[A-Z]{3}$")
        assert regex_fail.status is CheckStatus.FAILED
        assert regex_fail.observed["non_matching_count"] == 1
        assert (
            _run(
                conn,
                orders_ref,
                "string_length",
                column="note",
                min_length=1,
                max_length=10,
                allow_null=True,
            ).status
            is CheckStatus.PASSED
        )
        assert (
            _run(
                conn, orders_ref, "string_length", column="note", min_length=1, max_length=10
            ).status
            is CheckStatus.FAILED
        )
        assert (
            _run(conn, orders_ref, "row_count", min_rows=4, max_rows=4).status is CheckStatus.PASSED
        )
        assert (
            _run(conn, orders_ref, "freshness", column="created_at", max_delay="36500d").status
            is CheckStatus.PASSED
        )
        assert (
            _run(conn, orders_ref, "freshness", column="created_at", max_delay="1s").status
            is CheckStatus.FAILED
        )
        assert (
            _run(conn, orders_ref, "sql_predicate", predicate="total_amount > 0").status
            is CheckStatus.PASSED
        )
        assert (
            _run(
                conn,
                orders_ref,
                "sql_predicate",
                predicate="total_amount > 0 AND status <> 'unknown'",
            ).status
            is CheckStatus.FAILED
        )

        ts_parsed = _run(
            conn,
            orders_ref,
            "date_parseable",
            column="raw_ts",
            target="timestamp",
            allow_null=True,
        )
        assert ts_parsed.status is CheckStatus.FAILED
        assert ts_parsed.observed["parseable_count"] == 3
        assert ts_parsed.observed["non_parseable_count"] == 1
        date_parsed = _run(
            conn,
            orders_ref,
            "date_parseable",
            column="raw_ts",
            target="date",
            allow_null=True,
        )
        assert date_parsed.status is CheckStatus.FAILED
        assert date_parsed.observed["parseable_count"] == 1
        assert date_parsed.observed["non_parseable_count"] == 3

        referential = _run(
            conn,
            orders_ref,
            "referential_integrity",
            column="customer_id",
            references_asset=f"{database}.ds_contract_customers",
            references_column="id",
            allow_null=True,
        )
        assert referential.status is CheckStatus.FAILED
        assert referential.observed["orphan_count"] == 1
        assert referential.observed["null_count"] == 1
        missing_ref = _run(
            conn,
            orders_ref,
            "referential_integrity",
            column="customer_id",
            references_asset=f"{database}.does_not_exist",
            references_column="id",
            allow_null=True,
        )
        assert missing_ref.status is CheckStatus.ERROR
        assert missing_ref.error_code == "reference_not_found"

        drift = _run(
            conn,
            orders_ref,
            "distribution_drift",
            column="total_amount",
            bins=4,
            min=0,
            max=100,
        )
        assert drift.status is CheckStatus.PASSED
        assert drift.observed["counts"] == [2, 2, 0, 0]
        assert drift.observed["bins"] == 4

        assert _run(conn, orders_ref, "column_exists", column="status").status is CheckStatus.PASSED
        assert (
            _run(conn, orders_ref, "column_type", column="order_id", types=["integer"]).status
            is CheckStatus.PASSED
        )
        assert (
            _run(conn, orders_ref, "column_set", mode="allowlist", columns=["order_id"]).status
            is CheckStatus.FAILED
        )
        assert (
            _run(conn, orders_ref, "column_nullability", column="order_id", nullable=False).status
            is CheckStatus.PASSED
        )

        anomaly = _run(conn, orders_ref, "row_count_anomaly")
        assert anomaly.status is CheckStatus.PASSED
        assert anomaly.observed["value"] == 4

        # Mixed case: regex patterns are case-sensitive ('c' flag), while equality/grouping
        # checks and COUNT(DISTINCT) follow the MySQL column collation.
        case_ref = AssetRef(qualified_name=f"{database}.ds_contract_case", asset_type="table")
        case_profile = conn.profile(case_ref, ProfileOptions(strategy="FULL"))
        case_cols = {c.name: c for c in case_profile.table.columns}
        assert case_cols["code"].distinct_count == 2
        unique_case = _run(conn, case_ref, "unique", columns=["code"])
        assert unique_case.status is CheckStatus.FAILED
        assert unique_case.observed["duplicate_groups"] == 1
        regex_case = _run(conn, case_ref, "regex", column="code", pattern="^[A-Z]+$")
        assert regex_case.status is CheckStatus.FAILED
        assert regex_case.observed["non_matching_count"] == 1
        accepted_case = _run(conn, case_ref, "accepted_values", column="code", values=["a"])
        assert accepted_case.status is CheckStatus.FAILED
        assert accepted_case.observed["out_of_set_count"] == 1

        # Date edge cases, zero dates, and tinyint(1) values outside 0/1.
        edge_ref = AssetRef(qualified_name=f"{database}.ds_contract_edge_cases", asset_type="table")
        edge_schema = conn.inspect_schema(edge_ref)
        edge_types = {c.name: c for c in edge_schema.columns}
        assert edge_types["flag"].data_type == "tinyint(1)"
        assert edge_types["flag"].type_category == "integer"
        edge_profile = conn.profile(edge_ref, ProfileOptions(strategy="FULL"))
        edge_cols = {c.name: c for c in edge_profile.table.columns}
        assert edge_cols["flag"].min_value == 0 and edge_cols["flag"].max_value == 2
        assert edge_cols["flag"].mean == pytest.approx(0.75)
        assert edge_cols["flag"].distinct_count == 3
        assert edge_cols["flag"].null_count == 1
        assert sum(b["count"] for b in edge_cols["flag"].histogram or []) == 4
        assert (
            _run(conn, edge_ref, "column_type", column="flag", types=["integer"]).status
            is CheckStatus.PASSED
        )
        date_edge = _run(
            conn,
            edge_ref,
            "date_parseable",
            column="raw_date",
            target="date",
            allow_null=True,
        )
        assert date_edge.status is CheckStatus.FAILED
        assert date_edge.observed["parseable_count"] == 1
        assert date_edge.observed["non_parseable_count"] == 3
        assert date_edge.observed["null_count"] == 1
        ts_edge = _run(
            conn,
            edge_ref,
            "date_parseable",
            column="raw_ts",
            target="timestamp",
            allow_null=True,
        )
        assert ts_edge.status is CheckStatus.FAILED
        assert ts_edge.observed["parseable_count"] == 1
        assert ts_edge.observed["non_parseable_count"] == 3
        assert ts_edge.observed["null_count"] == 1

        missing_col = _run(conn, orders_ref, "not_null", column="does_not_exist")
        assert missing_col.status is CheckStatus.ERROR
        assert missing_col.error_code == "query_failed"
        assert "does_not_exist" in (missing_col.message or "")
        injected = _run(
            conn,
            orders_ref,
            "not_null",
            column="`order_id`; DROP TABLE ds_contract_orders; --",
        )
        assert injected.status is CheckStatus.ERROR and injected.error_code == "query_failed"
        assert conn.profile(orders_ref, ProfileOptions()).table.row_count == 4

        # Read-only session blocks DROP/INSERT/UPDATE even for a role that could write.
        with pytest.raises(ConnectorPermanentError) as exc:
            conn._query_dicts("CREATE TABLE ds_contract_should_fail (id INT)")
        assert "read only" in exc.value.message.lower()
        with pytest.raises(ConnectorPermanentError) as exc:
            conn._query_dicts("INSERT INTO ds_contract_orders (order_id) VALUES (99)")
        assert "read only" in exc.value.message.lower()
        raw = _write_connection()
        try:
            with raw.cursor() as cur:
                cur.execute("SHOW TABLES LIKE 'ds_contract_should_fail'")
                assert cur.fetchall() == ()
                cur.execute("SELECT COUNT(*) FROM ds_contract_orders")
                assert cur.fetchone()[0] == 4
        finally:
            raw.close()

        with pytest.raises(ConnectorPermanentError) as exc:
            conn.inspect_schema(AssetRef(qualified_name="orders", asset_type="table"))
        assert exc.value.code == "invalid_asset"
        with pytest.raises(ConnectorPermanentError) as exc:
            conn.inspect_schema(AssetRef(qualified_name="other.orders", asset_type="table"))
        assert exc.value.code == "invalid_asset"
    finally:
        conn.close()


def test_mysql_auth_error_and_secret_hygiene(mysql_fixture: dict[str, Any]) -> None:
    database = mysql_fixture["database"]
    plaintext = MySQLConnector(
        {
            "host": HOST,
            "port": PORT,
            "database": database,
            "user": USER,
            "sslmode": "disable",
        },
        {"password": PASSWORD},
        allow_private_hosts=True,
    )
    try:
        result = plaintext.test_connection()
        assert result.ok is True, result.message
    finally:
        plaintext.close()
    bad = MySQLConnector(
        {
            "host": HOST,
            "port": PORT,
            "database": database,
            "user": USER,
            "sslmode": "disable",
        },
        {"password": "super-secret-value"},
        allow_private_hosts=True,
    )
    try:
        result = bad.test_connection()
        assert result.ok is False
        assert "super-secret-value" not in result.message
        assert "authentication" in result.message.lower()
    finally:
        bad.close()
    missing_db = MySQLConnector(
        {
            "host": HOST,
            "port": PORT,
            "database": "does_not_exist_mysql_db",
            "user": USER,
            "sslmode": "disable",
        },
        {"password": PASSWORD},
        allow_private_hosts=True,
    )
    try:
        result = missing_db.test_connection()
        assert result.ok is False
        assert PASSWORD not in result.message
        assert "database" in result.message.lower() or "authentication" in result.message.lower()
    finally:
        missing_db.close()
