from __future__ import annotations

from pathlib import Path

import pytest
from datasentinel_connectors_base import (
    AssetRef,
    CompiledCheck,
    ConnectorNotFoundError,
    ConnectorPermanentError,
    ConnectorUnsafeError,
    ExecutionOptions,
    ProfileOptions,
)
from datasentinel_connectors_duckdb import DuckDBConnector
from datasentinel_connectors_files import FilesConnector
from datasentinel_domain.enums import CheckStatus, SourceType

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "examples" / "sample-data"


def _check(rule: str, **params) -> CompiledCheck:
    return CompiledCheck(check_key=f"test-{rule}", rule_type=rule, params=params)


def _run(conn, ref, rule: str, **params):
    return conn.execute_check(ref, _check(rule, **params), ExecutionOptions(timeout_seconds=20))


@pytest.fixture()
def csv_dir(tmp_path: Path) -> Path:
    (tmp_path / "items.csv").write_text(
        "id,name,price,status,code,created_at\n"
        "1,alpha,10.5,active,AB-1,2026-12-19T10:00:00+00:00\n"
        "2,beta,20.0,active,CD-2,2026-12-19T11:00:00+00:00\n"
        "3,gamma,30.25,inactive,EF-3,2026-12-19T12:00:00+00:00\n"
    )
    (tmp_path / "ignored.txt").write_text("not a csv")
    return tmp_path


def test_files_csv_capabilities_and_connection(csv_dir: Path) -> None:
    conn = FilesConnector({"path": str(csv_dir)}, [csv_dir], "csv")
    caps = conn.get_capabilities()
    assert caps.source_type is SourceType.CSV
    assert caps.sql_pushdown is True and caps.schema_inspection is True
    assert set(caps.profile_strategies) == {"FULL", "SAMPLE"}
    assert "not_null" in caps.check_rules and "freshness" in caps.check_rules
    result = conn.test_connection()
    assert result.ok is True and "1 readable CSV" in result.message
    conn.close()


def test_files_discovery_is_idempotent_and_reads_schema(csv_dir: Path) -> None:
    conn = FilesConnector({"path": str(csv_dir)}, [csv_dir], "csv")
    first = conn.discover_assets()
    second = conn.discover_assets()
    assert [a.qualified_name for a in first] == ["items.csv"]
    assert [a.qualified_name for a in second] == ["items.csv"]
    snap = first[0].schema_snapshot
    assert snap is not None
    assert [c.name for c in snap.columns] == ["id", "name", "price", "status", "code", "created_at"]
    cats = {c.name: c.type_category for c in snap.columns}
    assert (
        cats["id"] == "integer" and cats["price"] == "float" and cats["created_at"] == "timestamp"
    )
    assert cats["name"] == "string"
    conn.close()


def test_files_profile_full_and_sample(csv_dir: Path) -> None:
    conn = FilesConnector({"path": str(csv_dir)}, [csv_dir], "csv")
    ref = AssetRef(qualified_name="items.csv", asset_type="file")
    full = conn.profile(ref, ProfileOptions(strategy="FULL"))
    table = full.table
    assert table.is_exact is True and table.strategy == "FULL" and table.row_count == 3
    assert table.column_count == 6 and table.sample_percent is None
    cols = {c.name: c for c in table.columns}
    assert (
        cols["id"].min_value == 1 and cols["id"].max_value == 3 and cols["id"].distinct_count == 3
    )
    assert cols["id"].mean == pytest.approx(2.0)
    assert cols["id"].stddev == pytest.approx(1.0)
    assert cols["id"].quantiles["p50"] == pytest.approx(2.0)
    assert cols["id"].null_percentage == 0.0
    assert cols["price"].mean == pytest.approx(20.25)
    assert len(cols["price"].histogram or []) == 10
    assert sum(b["count"] for b in cols["price"].histogram or []) == 3
    assert cols["status"].min_value == "active" and cols["status"].max_value == "inactive"
    assert cols["name"].min_length == 4 and cols["name"].max_length == 5
    assert cols["name"].avg_length == pytest.approx(14 / 3, abs=0.01)
    assert cols["code"].top_values is None  # opt-in only
    assert table.size_bytes == (csv_dir / "items.csv").stat().st_size

    # Opt-in top values + excluded columns.
    opted = conn.profile(
        ref,
        ProfileOptions(
            strategy="FULL", include_top_values=True, top_values_limit=2, excluded_columns=["code"]
        ),
    )
    opted_cols = {c.name: c for c in opted.table.columns}
    assert "code" not in opted_cols
    assert opted_cols["status"].top_values is not None
    assert len(opted_cols["status"].top_values or []) == 2

    # Sampled profile is explicitly approximate.
    sampled = conn.profile(ref, ProfileOptions(strategy="SAMPLE", sample_percent=100.0))
    assert sampled.table.is_exact is False and sampled.table.strategy == "SAMPLE"
    assert sampled.table.sample_percent == 100.0
    assert any("approximate" in note.lower() for note in sampled.table.notes)
    conn.close()


def test_files_checks_full_rule_matrix(csv_dir: Path) -> None:
    conn = FilesConnector({"path": str(csv_dir)}, [csv_dir], "csv")
    ref = AssetRef(qualified_name="items.csv", asset_type="file")

    def status(rule: str, **params) -> CheckStatus:
        return _run(conn, ref, rule, **params).status

    assert status("not_null", column="id") is CheckStatus.PASSED
    assert status("null_percentage", column="id", max_percentage=0.0) is CheckStatus.PASSED
    assert status("unique", columns=["id"]) is CheckStatus.PASSED
    assert status("unique", columns=["status"]) is CheckStatus.FAILED
    assert status("duplicate_rows", columns=["status"], max_count=1) is CheckStatus.PASSED
    assert status("duplicate_rows", columns=["status"], max_count=0) is CheckStatus.FAILED
    assert status("min_value", column="price", min=0) is CheckStatus.PASSED
    assert status("min_value", column="price", min=15) is CheckStatus.FAILED
    assert status("max_value", column="price", max=25) is CheckStatus.FAILED
    assert status("range", column="price", min=10, max=31) is CheckStatus.PASSED
    assert (
        status("range", column="price", min=10, max=30.25, max_inclusive=False)
        is CheckStatus.FAILED
    )
    assert (
        status("accepted_values", column="status", values=["active", "inactive"])
        is CheckStatus.PASSED
    )
    assert status("accepted_values", column="status", values=["active"]) is CheckStatus.FAILED
    assert status("regex", column="code", pattern=r"^[A-Z]{2}-\d$") is CheckStatus.PASSED
    assert status("regex", column="code", pattern=r"^[A-Z]{3}") is CheckStatus.FAILED
    assert status("string_length", column="name", min_length=4, max_length=5) is CheckStatus.PASSED
    assert status("string_length", column="name", max_length=4) is CheckStatus.FAILED
    assert status("row_count", min_rows=3, max_rows=3) is CheckStatus.PASSED
    assert status("row_count", min_rows=4) is CheckStatus.FAILED
    assert status("freshness", column="created_at", max_delay="400d") is CheckStatus.PASSED
    assert status("freshness", column="created_at", max_delay="1s") is CheckStatus.FAILED
    assert (
        status("sql_predicate", predicate="price > 0 AND status = 'active' OR price > 25")
        is CheckStatus.PASSED
    )
    assert status("sql_predicate", predicate="price < 15") is CheckStatus.FAILED
    # Schema rules
    assert status("column_exists", column="price") is CheckStatus.PASSED
    assert status("column_exists", column="missing_col") is CheckStatus.FAILED
    assert status("column_type", column="id", types=["integer"]) is CheckStatus.PASSED
    assert status("column_type", column="id", types=["string"]) is CheckStatus.FAILED
    assert (
        status(
            "column_set",
            mode="allowlist",
            columns=["id", "name", "price", "status", "code", "created_at"],
        )
        is CheckStatus.PASSED
    )
    assert status("column_set", mode="allowlist", columns=["id", "name"]) is CheckStatus.FAILED
    assert status("column_set", mode="denylist", columns=["secret"]) is CheckStatus.PASSED
    assert status("column_nullability", column="id", nullable=True) is CheckStatus.PASSED

    # Error paths: missing column -> ERROR outcome with safe message, not an exception.
    missing = _run(conn, ref, "not_null", column="does_not_exist")
    assert missing.status is CheckStatus.ERROR and missing.error_code == "query_failed"
    assert "does_not_exist" in (missing.message or "")

    # Anomaly rules return raw metric observations for the engine.
    anomaly = _run(conn, ref, "row_count_anomaly", baseline={"min_history": 2})
    assert anomaly.status is CheckStatus.PASSED and anomaly.observed["value"] == 3
    assert anomaly.observed["metric"] == "row_count"
    conn.close()


def test_files_parquet_and_jsonl_connectors() -> None:
    parquet = FilesConnector({"path": str(SAMPLE)}, [SAMPLE], "parquet")
    caps = parquet.get_capabilities()
    assert caps.source_type is SourceType.PARQUET
    assets = parquet.discover_assets()
    assert [a.qualified_name for a in assets] == ["events.parquet"]
    ref = AssetRef(qualified_name="events.parquet", asset_type="file")
    result = parquet.profile(ref, ProfileOptions(strategy="SAMPLE", sample_percent=10.0))
    assert result.table.strategy == "SAMPLE" and result.table.is_exact is False
    assert result.table.row_count > 0
    assert _run(parquet, ref, "unique", columns=["event_id"]).status is CheckStatus.PASSED
    parquet.close()

    jsonl = FilesConnector({"path": str(SAMPLE)}, [SAMPLE], "jsonl")
    assert jsonl.get_capabilities().source_type is SourceType.JSONL
    assert [a.qualified_name for a in jsonl.discover_assets()] == ["clicks.jsonl"]
    jref = AssetRef(qualified_name="clicks.jsonl", asset_type="file")
    assert (
        _run(
            jsonl,
            jref,
            "accepted_values",
            column="page",
            values=["/", "/pricing", "/docs", "/blog", "/login"],
        ).status
        is CheckStatus.PASSED
    )
    assert (
        _run(jsonl, jref, "range", column="session_seconds", min=1, max=3600).status
        is CheckStatus.PASSED
    )
    jsonl.close()


def test_files_path_and_type_safety(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.csv").write_text("a\n1\n")
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    (allowed / "ok.csv").write_text("a\n1\n")
    # Path outside allowed roots is rejected at construction.
    with pytest.raises(ConnectorUnsafeError):
        FilesConnector({"path": str(outside)}, [allowed], "csv")
    # Symlink escaping the allowed root is never discovered and cannot be addressed.
    link = allowed / "escape.csv"
    link.symlink_to(outside / "secret.csv")
    conn = FilesConnector({"path": str(allowed)}, [allowed], "csv")
    names = [a.qualified_name for a in conn.discover_assets()]
    assert names == ["ok.csv"]
    for bad in (
        "../outside/secret.csv",
        "/etc/passwd",
        "escape.csv",
        "missing.csv",
        "ok.csv/../../x.csv",
    ):
        with pytest.raises(ConnectorNotFoundError):
            conn.inspect_schema(AssetRef(qualified_name=bad, asset_type="file"))
    # Wrong extension for the source type.
    (allowed / "data.txt").write_text("x")
    with pytest.raises(ConnectorPermanentError):
        FilesConnector({"path": str(allowed / "data.txt")}, [allowed], "csv")
    # Directory with no matching files fails test_connection cleanly.
    empty = tmp_path / "empty"
    empty.mkdir()
    empty_conn = FilesConnector({"path": str(empty)}, [tmp_path], "parquet")
    result = empty_conn.test_connection()
    assert result.ok is False
    with pytest.raises(ConnectorNotFoundError):
        empty_conn.discover_assets()
    conn.close()
    empty_conn.close()


def test_duckdb_database_connector(tmp_path: Path) -> None:
    db_path = tmp_path / "analytics.duckdb"
    import duckdb

    raw = duckdb.connect(str(db_path))
    raw.execute("CREATE TABLE main.metrics (id INTEGER, value DOUBLE, label VARCHAR)")
    raw.execute("INSERT INTO main.metrics VALUES (1, 1.5, 'a'), (2, 2.5, 'b'), (3, 2.5, 'b')")
    raw.execute("CREATE VIEW main.metrics_view AS SELECT * FROM main.metrics")
    raw.close()

    # Outside allowed root rejected.
    with pytest.raises(ConnectorUnsafeError):
        DuckDBConnector({"path": str(db_path)}, [tmp_path / "other"])
    conn = DuckDBConnector({"path": str(db_path)}, [tmp_path])
    assert conn.get_capabilities().source_type is SourceType.DUCKDB
    result = conn.test_connection()
    assert result.ok is True and (result.server_version or "").startswith("v")
    assets = conn.discover_assets()
    assert {(a.qualified_name, a.asset_type) for a in assets} == {
        ("main.metrics", "table"),
        ("main.metrics_view", "view"),
    }
    ref = AssetRef(qualified_name="main.metrics", asset_type="table")
    profile = conn.profile(ref, ProfileOptions(strategy="FULL"))
    assert profile.table.row_count == 3 and profile.table.column_count == 3
    cols = {c.name: c for c in profile.table.columns}
    assert cols["value"].mean == pytest.approx(2.1666667, abs=1e-4)
    assert _run(conn, ref, "unique", columns=["id"]).status is CheckStatus.PASSED
    assert (
        _run(conn, ref, "accepted_values", column="label", values=["a", "b"]).status
        is CheckStatus.PASSED
    )
    with pytest.raises(ConnectorNotFoundError):
        conn.inspect_schema(AssetRef(qualified_name="main.nope", asset_type="table"))
    # Identifier injection in qualified name stays quoted and is not executed.
    injected = conn.execute_check(
        AssetRef(qualified_name='main."metrics"; DROP TABLE main.metrics; --', asset_type="table"),
        _check("row_count", min_rows=1),
        ExecutionOptions(),
    )
    assert injected.status is CheckStatus.ERROR
    assert conn.profile(ref, ProfileOptions()).table.row_count == 3
    conn.close()


def test_duckdb_rejects_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConnectorNotFoundError):
        DuckDBConnector({"path": str(tmp_path / "missing.duckdb")}, [tmp_path])


@pytest.mark.integration
def test_postgres_connector_against_live_database() -> None:
    import psycopg
    from datasentinel_connectors_postgres import PostgresConnector

    config = {
        "host": "localhost",
        "port": 5432,
        "database": "demo_source",
        "user": "datasentinel",
        "sslmode": "prefer",
    }
    secret = {"password": "datasentinel"}
    try:
        with psycopg.connect(
            host="localhost",
            user="datasentinel",
            password="datasentinel",
            dbname="demo_source",
            connect_timeout=2,
        ):
            pass
    except psycopg.Error:
        pytest.skip("demo_source database not available (run scripts/load_demo_postgres.py)")
    conn = PostgresConnector(config, secret, allow_private_hosts=True)
    try:
        caps = conn.get_capabilities()
        assert caps.source_type is SourceType.POSTGRES
        test = conn.test_connection()
        assert test.ok is True and "PostgreSQL" in (test.server_version or "")
        assets = conn.discover_assets()
        qualified = {a.qualified_name: a.asset_type for a in assets}
        assert qualified.get("analytics.orders") == "table"
        assert qualified.get("analytics.paid_orders") == "view"
        ref = AssetRef(qualified_name="public.customers", asset_type="table")
        schema = conn.inspect_schema(ref)
        assert {c.name for c in schema.columns} == {"customer_id", "country", "lifetime_value"}
        cols = {c.name: c for c in schema.columns}
        assert cols["customer_id"].is_nullable is False
        assert cols["customer_id"].type_category == "integer"
        assert cols["lifetime_value"].type_category == "decimal"
        full = conn.profile(ref, ProfileOptions(strategy="FULL"))
        assert full.table.is_exact is True and full.table.row_count == 80
        assert full.table.size_bytes is not None and full.table.size_bytes > 0
        sampled = conn.profile(ref, ProfileOptions(strategy="SAMPLE", sample_percent=50.0))
        assert sampled.table.is_exact is False and sampled.table.strategy == "SAMPLE"
        assert sampled.table.row_count <= 80

        orders = AssetRef(qualified_name="analytics.orders", asset_type="table")
        assert _run(conn, orders, "unique", columns=["order_id"]).status is CheckStatus.PASSED
        av = _run(
            conn,
            orders,
            "accepted_values",
            column="status",
            values=["pending", "paid", "shipped", "delivered", "cancelled"],
        )
        assert av.status is CheckStatus.FAILED and av.observed["out_of_set_count"] == 1
        assert (
            _run(conn, orders, "min_value", column="total_amount", min=0).status
            is CheckStatus.FAILED
        )
        assert (
            _run(conn, orders, "regex", column="currency", pattern="^[A-Z]{3}$").status
            is CheckStatus.PASSED
        )
        fr = _run(conn, orders, "freshness", column="created_at", max_delay="7d")
        assert fr.status in {CheckStatus.PASSED, CheckStatus.FAILED}  # depends on sample data age
        assert (
            _run(
                conn,
                orders,
                "column_set",
                mode="allowlist",
                columns=[
                    "order_id",
                    "customer_id",
                    "status",
                    "total_amount",
                    "currency",
                    "created_at",
                    "shipped_at",
                ],
            ).status
            is CheckStatus.PASSED
        )

        # Extended rules against live PostgreSQL.
        dt = _run(
            conn,
            orders,
            "date_parseable",
            column="created_at",
            target="timestamp",
            allow_null=False,
        )
        assert dt.status is CheckStatus.PASSED
        dt_bad = _run(
            conn, orders, "date_parseable", column="status", target="date", allow_null=False
        )
        assert dt_bad.status is CheckStatus.FAILED and dt_bad.observed["non_parseable_count"] > 0
        ref_ok = _run(
            conn,
            orders,
            "referential_integrity",
            column="customer_id",
            references_asset="public.customers",
            references_column="customer_id",
            allow_null=True,
        )
        assert ref_ok.status is CheckStatus.PASSED and ref_ok.observed["orphan_count"] == 0
        customers_ref = AssetRef(qualified_name="public.customers", asset_type="table")
        drift = _run(
            conn,
            customers_ref,
            "distribution_drift",
            column="lifetime_value",
            bins=5,
            min=0,
            max=5000,
        )
        assert drift.status is CheckStatus.PASSED and drift.observed["lo"] == 0.0
        assert sum(drift.observed["counts"]) == 80 and drift.observed["bins"] == 5
        short_col = _run(conn, orders, "distribution_drift", column="currency", bins=5)
        assert (
            short_col.status is CheckStatus.ERROR and short_col.error_code == "invalid_comparison"
        )

        # The session must be read-only even though the role could write.
        with pytest.raises(psycopg.Error) as exc:
            conn._query_dicts("CREATE TABLE analytics.should_fail (id int)")
        assert "read-only" in str(exc.value).lower() or "read only" in str(exc.value).lower()

        # Unsupported / invalid asset names fail safely.
        with pytest.raises(ConnectorNotFoundError):
            conn.inspect_schema(AssetRef(qualified_name="analytics.missing", asset_type="table"))
    finally:
        conn.close()


def test_postgres_ssrf_policy() -> None:
    from datasentinel_connectors_base.errors import ConnectorPermanentError
    from datasentinel_connectors_postgres import PostgresConnector, validate_source_host

    with pytest.raises(ConnectorUnsafeError):
        validate_source_host("169.254.169.254", 5432, allow_private_hosts=True)
    with pytest.raises(ConnectorUnsafeError):
        validate_source_host("127.0.0.1", 5432, allow_private_hosts=False)
    with pytest.raises(ConnectorUnsafeError):
        validate_source_host("10.1.2.3", 5432, allow_private_hosts=False)
    assert validate_source_host("127.0.0.1", 5432, allow_private_hosts=True) == "127.0.0.1"
    with pytest.raises(ConnectorPermanentError):
        validate_source_host("does-not-exist.invalid", 5432, allow_private_hosts=True)
    with pytest.raises(ConnectorPermanentError) as exc:
        PostgresConnector(
            {"host": "postgresql://user:pw@host/db", "database": "d", "user": "u"},
            {},
            allow_private_hosts=True,
        )
    assert "host" in exc.value.message.lower()
    # Port outside 1-65535 fails config validation with a safe message.
    with pytest.raises(ConnectorPermanentError):
        PostgresConnector(
            {"host": "localhost", "database": "x", "user": "u", "port": 99999},
            {},
            allow_private_hosts=True,
        )
    # Wrong password / missing DB never leaks the password in the error message.
    bad = PostgresConnector(
        {
            "host": "localhost",
            "database": "does_not_exist_db",
            "user": "datasentinel",
            "connect_timeout_seconds": 3,
        },
        {"password": "super-secret-value"},
        allow_private_hosts=True,
    )
    result = bad.test_connection()
    assert result.ok is False
    assert "super-secret-value" not in result.message
    bad.close()


def test_extended_rules_files_connector(tmp_path: Path) -> None:
    (tmp_path / "parents.csv").write_text("id,code\n1,A\n2,B\n")
    (tmp_path / "children.csv").write_text(
        "id,parent_id,amount,event_date\n"
        "1,1,10.5,2026-12-10\n"
        "2,2,20.5,2026-12-11\n"
        "3,999,30.5,bad-date\n"
        "4,,40.5,2026-12-13\n"
        "5,1,50.5,\n"
    )
    conn = FilesConnector({"path": str(tmp_path)}, [tmp_path], "csv")
    ref = AssetRef(qualified_name="children.csv", asset_type="file")
    try:
        caps = conn.get_capabilities()
        assert {"date_parseable", "distribution_drift", "referential_integrity"} <= set(
            caps.check_rules
        )
        assert conn.from_clause_for("parents.csv").startswith("read_csv_auto(")

        # date_parseable: 1 bad value, 1 NULL.
        d_ok = _run(
            conn, ref, "date_parseable", column="event_date", target="date", allow_null=True
        )
        assert d_ok.status is CheckStatus.FAILED
        assert d_ok.observed["non_parseable_count"] == 1 and d_ok.observed["null_count"] == 1
        assert d_ok.observed["invalid_count"] == 1
        d_strict = _run(
            conn, ref, "date_parseable", column="event_date", target="date", allow_null=False
        )
        assert d_strict.observed["invalid_count"] == 2
        d_ts = _run(
            conn, ref, "date_parseable", column="event_date", target="timestamp", allow_null=True
        )
        assert d_ts.observed["non_parseable_count"] == 1

        # referential_integrity: parent 999 is an orphan, one NULL.
        r_ok = _run(
            conn,
            ref,
            "referential_integrity",
            column="parent_id",
            references_asset="parents.csv",
            references_column="id",
            allow_null=True,
        )
        assert r_ok.status is CheckStatus.FAILED
        assert r_ok.observed["orphan_count"] == 1 and r_ok.observed["null_count"] == 1
        assert r_ok.observed["invalid_count"] == 1
        r_strict = _run(
            conn,
            ref,
            "referential_integrity",
            column="parent_id",
            references_asset="parents.csv",
            references_column="id",
            allow_null=False,
        )
        assert r_strict.observed["invalid_count"] == 2
        missing_ref = _run(
            conn,
            ref,
            "referential_integrity",
            column="parent_id",
            references_asset="missing.csv",
            references_column="id",
            allow_null=True,
        )
        assert (
            missing_ref.status is CheckStatus.ERROR
            and missing_ref.error_code == "reference_not_found"
        )
        escape_ref = _run(
            conn,
            ref,
            "referential_integrity",
            column="parent_id",
            references_asset="../outside.csv",
            references_column="id",
            allow_null=True,
        )
        assert (
            escape_ref.status is CheckStatus.ERROR
            and escape_ref.error_code == "reference_not_found"
        )

        # distribution_drift intermediate outcomes: auto range and explicit bounds.
        drift = _run(conn, ref, "distribution_drift", column="amount", bins=5)
        assert drift.status is CheckStatus.PASSED
        assert drift.observed["lo"] == 10.5 and drift.observed["hi"] == 50.5
        assert sum(drift.observed["counts"]) == 5 and drift.observed["bins"] == 5
        drift_fixed = _run(conn, ref, "distribution_drift", column="amount", bins=4, min=0, max=100)
        assert drift_fixed.observed["lo"] == 0.0 and drift_fixed.observed["hi"] == 100.0
        assert drift_fixed.observed["counts"] == [2, 2, 1, 0]
        drift_locked = _run(
            conn,
            ref,
            "distribution_drift",
            column="amount",
            bins=4,
            baseline_bounds={"lo": 0.0, "hi": 100.0},
        )
        assert drift_locked.observed["lo"] == 0.0 and drift_locked.observed["counts"] == [
            2,
            2,
            1,
            0,
        ]
        non_numeric = _run(conn, ref, "distribution_drift", column="event_date")
        assert (
            non_numeric.status is CheckStatus.ERROR
            and non_numeric.error_code == "invalid_comparison"
        )
    finally:
        conn.close()


def test_files_polars_engine_matches_duckdb_profile(tmp_path: Path) -> None:
    import polars as pl

    rng = range(1, 121)
    frame = pl.DataFrame(
        {
            "id": list(rng),
            "amount": [None if i % 17 == 0 else round((i * 37) % 250 / 3.0, 3) for i in rng],
            "label": [None if i % 11 == 0 else f"cat-{i % 5}" * (1 + i % 3) for i in rng],
            "active": [i % 2 == 0 for i in rng],
            "event_date": [f"2026-12-{(i % 28) + 1:02d}" for i in rng],
        }
    )
    parquet = tmp_path / "events.parquet"
    frame.write_parquet(parquet)
    frame.write_csv(tmp_path / "events.csv")

    for file_type, name in (("parquet", "events.parquet"), ("csv", "events.csv")):
        ideal = FilesConnector({"path": str(tmp_path)}, [tmp_path], file_type)
        polars_conn = FilesConnector(
            {"path": str(tmp_path), "engine": "polars"}, [tmp_path], file_type
        )
        ref = AssetRef(qualified_name=name, asset_type="file")
        options = ProfileOptions(strategy="FULL", include_top_values=True, top_values_limit=3)
        try:
            ideal_profile = ideal.profile(ref, options).table
            polars_profile = polars_conn.profile(ref, options).table
        finally:
            ideal.close()
            polars_conn.close()

        assert polars_profile.connector == f"files:{file_type}:polars"
        assert ideal_profile.row_count == polars_profile.row_count == 120
        assert ideal_profile.schema_fingerprint == polars_profile.schema_fingerprint
        assert [c.name for c in ideal_profile.columns] == [c.name for c in polars_profile.columns]
        by_name = {c.name: c for c in polars_profile.columns}
        for want, got in zip(ideal_profile.columns, polars_profile.columns, strict=True):
            assert got.null_count == want.null_count
            assert got.null_percentage == want.null_percentage
            assert got.distinct_count == want.distinct_count
            assert got.min_value == want.min_value and got.max_value == want.max_value
            if want.mean is not None:
                assert got.mean == pytest.approx(want.mean, rel=1e-6, abs=1e-6)
                assert got.stddev == pytest.approx(want.stddev, rel=1e-6, abs=1e-6)
            assert set(got.quantiles) == set(want.quantiles)
            for q, value in want.quantiles.items():
                assert got.quantiles[q] == pytest.approx(value, rel=1e-6, abs=1e-6)
            assert got.min_length == want.min_length and got.max_length == want.max_length
            if want.avg_length is not None:
                assert got.avg_length == pytest.approx(want.avg_length, rel=1e-3)
            assert got.top_values == want.top_values
            if want.histogram is not None:
                assert got.histogram is not None and len(got.histogram) == len(want.histogram)
                for hb_want, hb_got in zip(want.histogram, got.histogram, strict=True):
                    assert hb_got["count"] == hb_want["count"]
                    assert hb_got["lower"] == pytest.approx(hb_want["lower"], rel=1e-6)
                    assert hb_got["upper"] == pytest.approx(hb_want["upper"], rel=1e-6)
        # Length stats for strings and boolean text min/max.
        assert by_name["label"].min_length is not None
        assert by_name["active"].min_value in {"false", "true"}
        # Excluded columns and sampled profiles stay approximate.
        sampled = FilesConnector({"path": str(tmp_path), "engine": "polars"}, [tmp_path], file_type)
        try:
            res = sampled.profile(
                ref,
                ProfileOptions(strategy="SAMPLE", sample_percent=50.0, excluded_columns=["label"]),
            )
            assert res.table.is_exact is False and res.table.strategy == "SAMPLE"
            assert res.table.sample_percent == 50.0
            assert any("approximate" in note for note in res.table.notes)
            assert "label" not in {c.name for c in res.table.columns}
            assert res.table.row_count <= 120 and res.table.row_count > 0
        finally:
            sampled.close()

    # Polars engine rejects unsupported file types.
    with pytest.raises(ConnectorPermanentError, match="CSV and Parquet"):
        FilesConnector({"path": str(tmp_path), "engine": "polars"}, [tmp_path], "jsonl")
    with pytest.raises(ConnectorPermanentError, match="engine"):
        FilesConnector({"path": str(tmp_path), "engine": "spark"}, [tmp_path], "csv")


def test_sqlite_connector_discovery_profile_and_checks(tmp_path: Path) -> None:
    import sqlite3

    from datasentinel_connectors_sqlite import SQLiteConnector

    db_path = tmp_path / "app.db"
    raw = sqlite3.connect(db_path)
    raw.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, signup_date TEXT, lifetime_value REAL);
        INSERT INTO customers VALUES (1,'2025-01-02',100.0),(2,'2025-02-03',200.0),(3,'bad',NULL);
        CREATE TABLE orders (
            order_id INTEGER, customer_id INTEGER, status TEXT,
            total_amount REAL, created_at TEXT
        );
        INSERT INTO orders VALUES
          (1,1,'paid',10.5,'2026-12-19T10:00:00'),
          (2,2,'paid',20.0,'2026-12-19T11:00:00'),
          (3,999,'unknown',30.25,'not-a-date'),
          (4,NULL,'pending',40.0,'2026-12-19');
        CREATE VIEW paid_orders AS SELECT * FROM orders WHERE status = 'paid';
        """
    )
    raw.commit()
    raw.close()

    conn = SQLiteConnector({"path": str(db_path)}, [tmp_path])
    try:
        caps = conn.get_capabilities()
        assert caps.source_type is SourceType.SQLITE
        assert caps.read_only_transactions is True and caps.sql_pushdown is True
        assert {"date_parseable", "referential_integrity", "distribution_drift"} <= set(
            caps.check_rules
        )
        test_result = conn.test_connection()
        assert test_result.ok is True and test_result.server_version

        discovered = conn.discover_assets()
        names = {a.qualified_name: a.asset_type for a in discovered}
        assert names == {"customers": "table", "orders": "table", "paid_orders": "view"}
        orders_snapshot = next(
            a.schema_snapshot for a in discovered if a.qualified_name == "orders"
        )
        assert orders_snapshot is not None
        cats = {c.name: c.type_category for c in orders_snapshot.columns}
        assert cats["total_amount"] == "float" and cats["order_id"] == "integer"
        assert cats["status"] == "string"

        ref = AssetRef(qualified_name="orders", asset_type="table")
        full = conn.profile(ref, ProfileOptions(strategy="FULL"))
        assert full.table.row_count == 4 and full.table.is_exact is True
        cols = {c.name: c for c in full.table.columns}
        assert cols["order_id"].min_value == 1 and cols["order_id"].max_value == 4
        assert cols["order_id"].mean == pytest.approx(2.5)
        assert cols["order_id"].stddev == pytest.approx(1.2909944487358056)
        assert cols["order_id"].quantiles["p50"] == pytest.approx(2.5)
        assert cols["total_amount"].mean == pytest.approx(25.1875)
        assert sum(b["count"] for b in cols["total_amount"].histogram or []) == 4
        assert cols["status"].min_length == 4 and cols["status"].max_length == 7

        sampled = conn.profile(ref, ProfileOptions(strategy="SAMPLE", sample_percent=100.0))
        assert sampled.table.is_exact is False
        assert any("approximate" in n for n in sampled.table.notes)

        assert _run(conn, ref, "not_null", column="order_id").status is CheckStatus.PASSED
        assert _run(conn, ref, "unique", columns=["order_id"]).status is CheckStatus.PASSED

        parsed = _run(
            conn, ref, "date_parseable", column="created_at", target="timestamp", allow_null=True
        )
        assert parsed.status is CheckStatus.FAILED
        assert parsed.observed["non_parseable_count"] == 1
        assert parsed.observed["invalid_count"] == 1
        date_only = _run(
            conn, ref, "date_parseable", column="created_at", target="date", allow_null=True
        )
        assert date_only.observed["parseable_count"] == 1

        referential = _run(
            conn,
            ref,
            "referential_integrity",
            column="customer_id",
            references_asset="customers",
            references_column="id",
            allow_null=True,
        )
        assert referential.status is CheckStatus.FAILED
        assert referential.observed["orphan_count"] == 1
        assert referential.observed["null_count"] == 1

        drift = _run(conn, ref, "distribution_drift", column="total_amount", bins=4, min=0, max=100)
        assert drift.status is CheckStatus.PASSED
        assert drift.observed["counts"] == [2, 2, 0, 0]

        regex_result = _run(
            conn, ref, "regex", column="status", pattern="^(paid|pending)$", allow_null=False
        )
        assert regex_result.status is CheckStatus.FAILED
        assert regex_result.observed["non_matching_count"] == 1

        bad_column = _run(conn, ref, "not_null", column="missing_col")
        assert bad_column.status is CheckStatus.ERROR
        assert bad_column.error_code == "query_failed"

        missing_ref = _run(
            conn,
            ref,
            "referential_integrity",
            column="customer_id",
            references_asset="nope",
            references_column="id",
            allow_null=True,
        )
        assert missing_ref.status is CheckStatus.ERROR
        assert missing_ref.error_code == "reference_not_found"
    finally:
        conn.close()

    # Path confinement: files outside allowed roots are rejected.
    with pytest.raises(ConnectorUnsafeError, match="outside the directories allowed"):
        SQLiteConnector({"path": str(db_path)}, [tmp_path / "elsewhere"])
    with pytest.raises(ConnectorNotFoundError):
        SQLiteConnector({"path": str(tmp_path / "missing.db")}, [tmp_path])


def test_files_incremental_profiling_window_and_watermark(tmp_path: Path) -> None:
    csv_path = tmp_path / "events.csv"
    csv_path.write_text(
        "id,created_at,label\n"
        "1,2026-12-19T10:00:00,alpha\n"
        "2,2026-12-19T11:00:00,beta\n"
        "3,2026-12-19T12:00:00,gamma\n"
    )
    conn = FilesConnector({"path": str(tmp_path)}, [tmp_path], "csv")
    ref = AssetRef(qualified_name="events.csv", asset_type="file")
    try:
        first = conn.profile(
            ref,
            ProfileOptions(strategy="INCREMENTAL", incremental_column="created_at"),
        )
        assert first.table.strategy == "INCREMENTAL"
        assert first.table.is_exact is True
        assert first.table.row_count == 3
        assert first.table.incremental_watermark is not None
        assert first.table.incremental_watermark.startswith("2026-12-19T12:00:00")

        # Append newer rows plus one late-arriving older row.
        with csv_path.open("a") as handle:
            handle.write("4,2026-12-19T09:00:00,late-old\n")
            handle.write("5,2026-12-19T13:00:00,delta\n")
            handle.write("6,2026-12-19T14:00:00,epsilon\n")

        second = conn.profile(
            ref,
            ProfileOptions(
                strategy="INCREMENTAL",
                incremental_column="created_at",
                incremental_since=first.table.incremental_watermark,
            ),
        )
        assert second.table.row_count == 2  # only the two newer rows
        assert second.table.incremental_watermark is not None
        assert second.table.incremental_watermark.startswith("2026-12-19T14:00:00")
        cols = {c.name: c for c in second.table.columns}
        assert cols["id"].min_value == 5 and cols["id"].max_value == 6

        third = conn.profile(
            ref,
            ProfileOptions(
                strategy="INCREMENTAL",
                incremental_column="created_at",
                incremental_since=second.table.incremental_watermark,
            ),
        )
        assert third.table.row_count == 0
        assert third.table.incremental_watermark is not None
        assert third.table.incremental_watermark.startswith("2026-12-19T14:00:00")

        # Numeric incremental column on the string column is rejected.
        with pytest.raises(ConnectorPermanentError, match="numeric, date, or timestamp"):
            conn.profile(
                ref,
                ProfileOptions(
                    strategy="INCREMENTAL", incremental_column="label", incremental_since="x"
                ),
            )
        with pytest.raises(ConnectorPermanentError, match="does not exist"):
            conn.profile(
                ref,
                ProfileOptions(
                    strategy="INCREMENTAL", incremental_column="missing", incremental_since="1"
                ),
            )
    finally:
        conn.close()

    # INCREMENTAL without a column is invalid at the options layer.
    with pytest.raises(Exception, match="incremental_column"):
        ProfileOptions(strategy="INCREMENTAL")
