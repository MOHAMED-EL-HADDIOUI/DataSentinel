from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pymysql
import pytest

from tests.integration.conftest import discover_and_run
from tests.integration.helpers import ApiClient, WorkerHarness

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


@pytest.fixture()
def mysql_api_fixture(owner: ApiClient) -> Iterator[dict[str, Any]]:
    try:
        raw = _write_connection()
    except pymysql.MySQLError as exc:  # pragma: no cover - infra dependent
        pytest.skip(f"MySQL test infrastructure is not available: {exc}")
    with raw.cursor() as cur:
        cur.execute("DROP VIEW IF EXISTS ds_api_paid_orders")
        cur.execute("DROP TABLE IF EXISTS ds_api_orders")
        cur.execute("DROP TABLE IF EXISTS ds_api_customers")
        cur.execute(
            "CREATE TABLE ds_api_customers (id INT PRIMARY KEY, full_name VARCHAR(60)) "
            "ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
        )
        cur.execute("INSERT INTO ds_api_customers VALUES (1, 'Ada'), (2, 'Ben')")
        cur.execute(
            "CREATE TABLE ds_api_orders ("
            "order_id INT, customer_id INT, status VARCHAR(20), total_amount DECIMAL(10,2)"
            ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
        )
        cur.execute(
            "INSERT INTO ds_api_orders VALUES "
            "(1, 1, 'paid', 10.0), (2, 999, 'unknown', 20.0), (NULL, 2, 'pending', 30.0)"
        )
        cur.execute(
            "CREATE VIEW ds_api_paid_orders AS SELECT * FROM ds_api_orders WHERE status = 'paid'"
        )
    raw.close()
    yield {"database": DATABASE}
    with _write_connection() as raw, raw.cursor() as cur:
        cur.execute("DROP VIEW IF EXISTS ds_api_paid_orders")
        cur.execute("DROP TABLE IF EXISTS ds_api_orders")
        cur.execute("DROP TABLE IF EXISTS ds_api_customers")


def test_mysql_source_discovery_profile_and_run(
    owner: ApiClient, worker: WorkerHarness, mysql_api_fixture: dict[str, Any]
) -> None:
    database = mysql_api_fixture["database"]
    created = owner.post(
        "/api/v1/data-sources",
        json={
            "name": "mysql-db",
            "type": "mysql",
            "config_safe": {
                "host": HOST,
                "port": PORT,
                "database": database,
                "user": USER,
                "sslmode": "prefer",
            },
            "secret": {"password": PASSWORD},
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert "secret" not in created.text.lower()
    assert "password" not in created.text.lower()
    source = body
    assert source["type"] == "mysql"
    tested = owner.post(f"/api/v1/data-sources/{source['id']}/test")
    assert tested.status_code == 200 and tested.json()["ok"] is True, tested.text
    caps = tested.json()["capabilities"]
    assert caps["source_type"] == "mysql" and caps["read_only_transactions"] is True

    discover_and_run(owner, worker, source["id"])
    assets = {
        a["qualified_name"]: a
        for a in owner.get("/api/v1/assets").json()["items"]
        if a["data_source_id"] == source["id"]
    }
    assert {
        f"{database}.ds_api_customers",
        f"{database}.ds_api_orders",
        f"{database}.ds_api_paid_orders",
    } <= set(assets)
    orders = assets[f"{database}.ds_api_orders"]
    target = owner.get(f"/api/v1/assets/{orders['id']}").json()
    assert target["asset_type"] == "table"

    profile_resp = owner.post(
        f"/api/v1/assets/{orders['id']}/profile-runs", json={"strategy": "FULL"}
    )
    assert profile_resp.status_code == 202, profile_resp.text
    worker.drain()
    profile = owner.get(f"/api/v1/assets/{orders['id']}/profile").json()["latest"]
    assert profile is not None and profile["row_count"] == 3 and profile["is_exact"] is True
    cols = {c["name"]: c for c in profile["profile_json"]["columns"]}
    assert cols["order_id"]["quantiles"]["p50"] == 1.5

    yaml = f"""\
version: 1
asset:
  source: mysql-db
  name: {database}.ds_api_orders
checks:
  - id: orders-not-null
    type: not_null
    column: order_id
    severity: critical
  - id: orders-status-valid
    type: accepted_values
    column: status
    values: [paid, pending]
    severity: error
  - id: orders-customer-ref
    type: referential_integrity
    column: customer_id
    references_asset: {database}.ds_api_customers
    references_column: id
    allow_null: true
    severity: error
"""
    contract = owner.post(
        "/api/v1/contracts",
        json={"asset_id": orders["id"], "name": "mysql-orders", "yaml": yaml},
    )
    assert contract.status_code == 201, contract.text
    accepted = owner.post(f"/api/v1/contracts/{contract.json()['id']}/runs")
    assert accepted.status_code == 202
    worker.drain()
    run = owner.get(f"/api/v1/runs/{accepted.json()['run_id']}").json()
    assert run["status"] == "SUCCEEDED", run
    assert run["summary_json"]["total"] == 3
    results = {
        r["check_key"]: r
        for r in owner.get(f"/api/v1/runs/{accepted.json()['run_id']}/results").json()["items"]
    }
    assert results["orders-not-null"]["status"] == "FAILED"
    assert results["orders-status-valid"]["status"] == "FAILED"
    assert results["orders-customer-ref"]["status"] == "FAILED"
    assert results["orders-customer-ref"]["observed_json"]["orphan_count"] == 1
    incidents = owner.get("/api/v1/incidents", params={"state": "OPEN"}).json()["items"]
    assert {i["check_key"] for i in incidents} >= {
        "orders-not-null",
        "orders-status-valid",
        "orders-customer-ref",
    }
