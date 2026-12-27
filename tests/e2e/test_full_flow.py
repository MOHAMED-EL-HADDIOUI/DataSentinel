"""Critical-path E2E flow from the specification (steps 1-10)."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import pytest

from tests.integration.conftest import discover_and_run
from tests.integration.helpers import ApiClient, WorkerHarness

pytestmark = [pytest.mark.e2e, pytest.mark.integration]

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "examples" / "contracts" / "warehouse_orders.yml"


def _demo_source_available() -> bool:
    try:
        with psycopg.connect(
            host="localhost",
            user="datasentinel",
            password="datasentinel",
            dbname="demo_source",
            connect_timeout=2,
        ):
            return True
    except psycopg.Error:
        return False


@pytest.fixture()
def warehouse_source(owner: ApiClient, worker: WorkerHarness) -> dict:
    if not _demo_source_available():
        pytest.skip("demo_source database not loaded (run scripts/load_demo_postgres.py)")
    resp = owner.post(
        "/api/v1/data-sources",
        json={
            "name": "warehouse",
            "type": "postgres",
            "config_safe": {
                "host": "localhost",
                "port": 5432,
                "database": "demo_source",
                "user": "datasentinel",
                "sslmode": "prefer",
            },
            "secret": {"password": "datasentinel"},
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_full_data_quality_flow(
    owner: ApiClient, worker: WorkerHarness, warehouse_source: dict
) -> None:
    api = owner
    # 1. Local workspace is bootstrapped and authenticated.
    assert api.get("/api/v1/auth/me").json()["role"] == "OWNER"

    # 2. Register a PostgreSQL source and test the connection.
    source = warehouse_source
    tested = api.post(f"/api/v1/data-sources/{source['id']}/test")
    assert tested.status_code == 200 and tested.json()["ok"] is True
    assert "PostgreSQL" in (tested.json()["server_version"] or "")

    # 3. Discover assets asynchronously through the durable outbox.
    accepted = api.post(f"/api/v1/data-sources/{source['id']}/discover")
    assert accepted.status_code == 202
    worker.drain()
    discovery = api.get(f"/api/v1/runs/{accepted.json()['run_id']}").json()
    assert discovery["status"] == "SUCCEEDED" and discovery["summary_json"]["created"] == 3
    assets = api.get("/api/v1/assets", params={"source_id": source["id"]}).json()["items"]
    by_name = {a["qualified_name"]: a for a in assets}
    assert set(by_name) == {"analytics.orders", "analytics.paid_orders", "public.customers"}
    assert by_name["analytics.paid_orders"]["asset_type"] == "view"
    orders = by_name["analytics.orders"]
    assert orders["health_status"] == "UNKNOWN"

    # 4. Profile an asset (full) and inspect schema + profile history.
    profile_accepted = api.post(
        f"/api/v1/assets/{orders['id']}/profile-runs", json={"strategy": "FULL"}
    )
    assert profile_accepted.status_code == 202
    worker.drain()
    profile = api.get(f"/api/v1/assets/{orders['id']}/profile").json()["latest"]
    assert profile["strategy"] == "FULL" and profile["is_exact"] is True
    assert profile["row_count"] == 599 and profile["column_count"] == 7
    cols = {c["name"]: c for c in profile["profile_json"]["columns"]}
    assert cols["order_id"]["type_category"] == "integer"
    assert cols["total_amount"]["null_percentage"] == 0.0
    assert cols["total_amount"]["min_value"] == -12.5
    assert cols["status"]["distinct_count"] == 6
    schema = api.get(f"/api/v1/assets/{orders['id']}/schema-history").json()["items"]
    assert len(schema) == 1 and schema[0]["fingerprint"] == orders["schema_fingerprint"]
    assert [c["name"] for c in schema[0]["schema_json"]["columns"]] == [
        "order_id",
        "customer_id",
        "status",
        "total_amount",
        "currency",
        "created_at",
        "shipped_at",
    ]

    # 5-6. Create and validate a YAML contract, then execute its checks.
    yaml_text = CONTRACT.read_text()
    validation = api.post("/api/v1/contracts/validate", json={"yaml": yaml_text})
    assert validation.status_code == 200 and validation.json()["valid"] is True
    contract_resp = api.post(
        "/api/v1/contracts",
        json={"asset_id": orders["id"], "name": "warehouse-orders", "yaml": yaml_text},
    )
    assert contract_resp.status_code == 201, contract_resp.text
    contract = contract_resp.json()
    assert (
        contract["current_version"] == 1
        and contract["current"]["spec_json"]["asset"]["owner"] == "data-platform"
    )
    run_accepted = api.post(f"/api/v1/contracts/{contract['id']}/runs")
    assert run_accepted.status_code == 202
    worker.drain()
    run = api.get(f"/api/v1/runs/{run_accepted.json()['run_id']}").json()
    assert run["status"] == "SUCCEEDED"
    assert run["summary_json"]["total"] == 8
    assert run["summary_json"]["passed"] == 6 and run["summary_json"]["failed"] == 2
    results = {
        r["check_key"]: r for r in api.get(f"/api/v1/runs/{run['id']}/results").json()["items"]
    }
    assert results["wh-orders-id-unique"]["status"] == "PASSED"
    assert results["wh-orders-status-valid"]["status"] == "FAILED"
    assert results["wh-orders-status-valid"]["observed_json"]["out_of_set_count"] == 1
    assert results["wh-orders-total-positive"]["status"] == "FAILED"
    assert results["wh-orders-total-positive"]["observed_json"]["min_value"] == -12.5
    assert results["wh-orders-id-type"]["observed_json"]["type_category"] == "integer"
    assert results["wh-orders-schema-allowlist"]["status"] == "PASSED"

    # 7. Observe failed checks and resulting incidents.
    incidents = api.get("/api/v1/incidents", params={"state": "OPEN"}).json()["items"]
    assert {i["check_key"] for i in incidents} == {
        "wh-orders-status-valid",
        "wh-orders-total-positive",
    }
    assert all(i["severity"] == "ERROR" and i["current_run_id"] == run["id"] for i in incidents)
    assert api.get(f"/api/v1/assets/{orders['id']}").json()["health_status"] == "CRITICAL"

    # 8. Acknowledge one incident and resolve both with notes.
    target = next(i for i in incidents if i["check_key"] == "wh-orders-status-valid")
    acked = api.post(
        f"/api/v1/incidents/{target['id']}/acknowledge", json={"note": "triaging upstream export"}
    )
    assert acked.status_code == 200 and acked.json()["state"] == "ACKNOWLEDGED"
    for inc in incidents:
        resolved = api.post(
            f"/api/v1/incidents/{inc['id']}/resolve", json={"note": "Bad rows quarantined upstream"}
        )
        assert resolved.status_code == 200 and resolved.json()["state"] == "RESOLVED"
    assert api.get(f"/api/v1/assets/{orders['id']}").json()["health_status"] == "HEALTHY"
    detail = api.get(f"/api/v1/incidents/{target['id']}").json()
    assert [e["event_type"] for e in detail["events"]] == ["OPENED", "ACKNOWLEDGED", "RESOLVED"]
    assert detail["asset"]["id"] == orders["id"] and detail["current_run"]["id"] == run["id"]

    # 9. View run history and lineage context.
    history = api.get("/api/v1/runs", params={"asset_id": orders["id"]}).json()["items"]
    kinds = {r["kind"] for r in history}
    assert {"PROFILE", "VALIDATION"} <= kinds
    event = {
        "eventType": "COMPLETE",
        "eventTime": datetime.now(UTC).isoformat(),
        "run": {"runId": "nightly-revenue-001"},
        "job": {"namespace": "airflow://warehouse", "name": "nightly_revenue"},
        "inputs": [
            {"namespace": "postgres://warehouse", "name": "analytics.orders"},
            {"namespace": "postgres://warehouse", "name": "public.customers"},
        ],
        "outputs": [{"namespace": "postgres://warehouse", "name": "analytics.daily_revenue"}],
    }
    ingested = api.post("/api/v1/integrations/openlineage/events", json=event)
    assert ingested.status_code == 200 and ingested.json()["edges_touched"] == 3
    lineage = api.get(f"/api/v1/lineage/{orders['id']}").json()
    assert {n["name"]: n["direction"] for n in lineage["nodes"]} == {
        "analytics.orders": "target",
        "nightly_revenue": "downstream",
        "analytics.daily_revenue": "downstream",
    }

    # 10. Overview reflects real persisted state.
    overview = api.get("/api/v1/overview").json()
    assert overview["assets"]["total"] == 3 and overview["assets"]["healthy"] == 1
    assert overview["incidents"]["open_total"] == 0 and overview["incidents"]["resolved_7d"] == 2
    assert overview["sources_count"] == 1 and overview["contracts_count"] == 1
    assert len(overview["recent_runs"]) >= 3
    timeline = overview["check_timeline"]
    assert len(timeline) == 14 and timeline[-1]["failed"] == 2 and timeline[-1]["passed"] == 6


def test_disabled_contract_and_profile_errors_are_safe(
    owner: ApiClient, worker: WorkerHarness, warehouse_source: dict
) -> None:
    api = owner
    discover_and_run(api, worker, warehouse_source["id"])
    orders = next(
        a
        for a in api.get("/api/v1/assets").json()["items"]
        if a["qualified_name"] == "analytics.orders"
    )
    # A contract that targets a column which does not exist yields an ERROR check result (not a crash).
    yaml_text = """\
version: 1
asset: {source: warehouse, name: analytics.orders}
checks:
  - id: missing-column-check
    type: not_null
    column: no_such_column
    severity: error
  - id: fine-check
    type: row_count
    min_rows: 1
"""
    contract = api.post(
        "/api/v1/contracts",
        json={"asset_id": orders["id"], "name": "broken-check", "yaml": yaml_text},
    ).json()
    accepted = api.post(f"/api/v1/contracts/{contract['id']}/runs").json()
    worker.drain()
    run = api.get(f"/api/v1/runs/{accepted['run_id']}").json()
    assert run["status"] == "SUCCEEDED"
    assert run["summary_json"]["errors"] == 1 and run["summary_json"]["passed"] == 1
    results = {
        r["check_key"]: r
        for r in api.get(f"/api/v1/runs/{accepted['run_id']}/results").json()["items"]
    }
    assert results["missing-column-check"]["status"] == "ERROR"
    assert results["missing-column-check"]["error_code"] == "query_failed"
    assert "no_such_column" in results["missing-column-check"]["message"]
    assert api.get("/api/v1/incidents").json()["items"] == []
    assert api.get(f"/api/v1/assets/{orders['id']}").json()["health_status"] == "WARNING"
    time.sleep(0.01)
