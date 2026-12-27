from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path

import pytest

from tests.integration.conftest import discover_and_run
from tests.integration.helpers import ApiClient, WorkerHarness

pytestmark = pytest.mark.integration

YAML = """\
version: 1
asset:
  source: sqlite-db
  name: orders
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
    references_asset: customers
    references_column: id
    allow_null: true
    severity: error
"""


def test_sqlite_source_discovery_profile_and_run(
    owner: ApiClient, worker: WorkerHarness, files_root: Path
) -> None:
    d = files_root / f"sqlite-{uuid.uuid4().hex[:8]}"
    d.mkdir(parents=True)
    db_path = d / "app.db"
    raw = sqlite3.connect(db_path)
    raw.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, full_name TEXT);
        INSERT INTO customers VALUES (1,'Ada'),(2,'Ben');
        CREATE TABLE orders (order_id INTEGER, customer_id INTEGER, status TEXT, total_amount REAL);
        INSERT INTO orders VALUES (1,1,'paid',10.0),(2,999,'unknown',20.0),(NULL,2,'pending',30.0);
        """
    )
    raw.commit()
    raw.close()

    created = owner.post(
        "/api/v1/data-sources",
        json={
            "name": "sqlite-db",
            "type": "sqlite",
            "config_safe": {"path": str(db_path)},
        },
    )
    assert created.status_code == 201, created.text
    source = created.json()
    tested = owner.post(f"/api/v1/data-sources/{source['id']}/test")
    assert tested.status_code == 200 and tested.json()["ok"] is True, tested.text

    discover_and_run(owner, worker, source["id"])
    assets = {
        a["qualified_name"]: a
        for a in owner.get("/api/v1/assets").json()["items"]
        if a["data_source_id"] == source["id"]
    }
    assert set(assets) == {"customers", "orders"}
    orders = assets["orders"]
    detail = owner.get(f"/api/v1/assets/{orders['id']}").json()
    assert detail["asset_type"] == "table"

    profile_resp = owner.post(
        f"/api/v1/assets/{orders['id']}/profile-runs", json={"strategy": "FULL"}
    )
    assert profile_resp.status_code == 202, profile_resp.text
    worker.drain()
    profile = owner.get(f"/api/v1/assets/{orders['id']}/profile").json()["latest"]
    assert profile is not None and profile["row_count"] == 3 and profile["is_exact"] is True

    contract = owner.post(
        "/api/v1/contracts",
        json={"asset_id": orders["id"], "name": "sqlite-orders", "yaml": YAML},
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
