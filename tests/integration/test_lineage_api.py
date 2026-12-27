from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.integration.conftest import discover_and_run, register_file_source
from tests.integration.helpers import ApiClient, WorkerHarness

pytestmark = pytest.mark.integration


def test_lineage_endpoints_are_bounded_and_mark_truncation(
    owner: ApiClient, worker: WorkerHarness
) -> None:
    assets = _setup_assets(owner, worker)
    accepted = owner.post("/api/v1/integrations/openlineage/events", json=_event())
    assert accepted.status_code == 200, accepted.text

    graph = owner.get("/api/v1/lineage", params={"limit": 2}).json()
    assert graph["truncated"] is True
    assert len(graph["nodes"]) == 2
    assert len(graph["edges"]) <= 4
    full = owner.get("/api/v1/lineage").json()
    assert full["truncated"] is False
    assert len(full["nodes"]) == 4 and len(full["edges"]) == 3

    asset_graph = owner.get(
        f"/api/v1/lineage/{assets['orders.csv']['id']}", params={"limit": 1}
    ).json()
    assert asset_graph["truncated"] is True
    assert len(asset_graph["nodes"]) <= 2
    assert owner.get("/api/v1/lineage", params={"limit": 5001}).status_code == 422


def _event(run_id: str = "run-1", event_type: str = "COMPLETE") -> dict[str, Any]:
    return {
        "eventType": event_type,
        "eventTime": "2026-12-20T10:00:00Z",
        "run": {"runId": run_id},
        "job": {"namespace": "demo://pipeline", "name": "nightly_revenue"},
        "inputs": [
            {"namespace": "csv://files", "name": "orders.csv"},
            {"namespace": "csv://files", "name": "customers.csv"},
        ],
        "outputs": [{"namespace": "duckdb://analytics", "name": "main.daily_revenue"}],
        "producer": "https://datasentinel.example/test",
    }


def _setup_assets(api: ApiClient, worker: WorkerHarness) -> dict[str, dict]:
    source = register_file_source(api, name="files")
    discover_and_run(api, worker, source["id"])
    return {a["qualified_name"]: a for a in api.get("/api/v1/assets").json()["items"]}


def test_openlineage_ingestion_idempotency_and_asset_lineage(
    owner: ApiClient, worker: WorkerHarness
) -> None:
    assets = _setup_assets(owner, worker)
    assert set(assets) == {"orders.csv", "customers.csv"}

    # Before any events, the asset lineage is just the asset node itself.
    before = owner.get(f"/api/v1/lineage/{assets['orders.csv']['id']}").json()
    assert [n["direction"] for n in before["nodes"]] == ["target"]
    assert before["edges"] == []

    accepted = owner.post("/api/v1/integrations/openlineage/events", json=_event())
    assert accepted.status_code == 200, accepted.text
    result = accepted.json()
    assert result["accepted"] is True and result["run_id"] == "run-1"
    assert result["inputs"] == 2 and result["outputs"] == 1 and result["edges_touched"] == 3

    lineage = owner.get(f"/api/v1/lineage/{assets['orders.csv']['id']}").json()
    nodes = {n["name"]: n for n in lineage["nodes"]}
    assert nodes["orders.csv"]["direction"] == "target" and nodes["orders.csv"]["depth"] == 0
    assert nodes["orders.csv"]["asset_id"] == assets["orders.csv"]["id"]
    assert (
        nodes["nightly_revenue"]["direction"] == "downstream"
        and nodes["nightly_revenue"]["node_type"] == "JOB"
    )
    assert nodes["nightly_revenue"]["depth"] == 1
    assert (
        nodes["main.daily_revenue"]["direction"] == "downstream"
        and nodes["main.daily_revenue"]["depth"] == 2
    )
    assert "customers.csv" not in nodes  # sibling input is not upstream/downstream of orders
    assert len(lineage["edges"]) == 2
    edge_pairs = {(e["source"], e["target"]) for e in lineage["edges"]}
    orders_node = nodes["orders.csv"]["id"]
    job_node = nodes["nightly_revenue"]["id"]
    out_node = nodes["main.daily_revenue"]["id"]
    assert edge_pairs == {(orders_node, job_node), (job_node, out_node)}
    assert all(e["last_run_id"] == "run-1" for e in lineage["edges"])
    # Tabular fallback mirrors the graph nodes.
    assert [t["name"] for t in lineage["table"]] == [n["name"] for n in lineage["nodes"]]

    # Customers asset has the same job downstream.
    customers_lineage = owner.get(f"/api/v1/lineage/{assets['customers.csv']['id']}").json()
    assert {n["name"]: n["direction"] for n in customers_lineage["nodes"]} == {
        "customers.csv": "target",
        "nightly_revenue": "downstream",
        "main.daily_revenue": "downstream",
    }

    # Re-ingesting the same event is idempotent: no duplicate nodes or edges.
    again = owner.post("/api/v1/integrations/openlineage/events", json=_event())
    assert again.status_code == 200
    graph = owner.get("/api/v1/lineage").json()
    assert len(graph["edges"]) == 3  # orders->job, customers->job, job->daily_revenue
    assert len({(n["namespace"], n["name"]) for n in graph["nodes"]}) == len(graph["nodes"]) == 4

    # A later run updates last_run_id / observed_at on the same edges.
    later = owner.post(
        "/api/v1/integrations/openlineage/events",
        json={
            **_event(run_id="run-2", event_type="START"),
            "eventTime": "2026-12-21T10:00:00+00:00",
        },
    )
    assert later.status_code == 200
    lineage2 = owner.get(f"/api/v1/lineage/{assets['orders.csv']['id']}").json()
    assert all(e["last_run_id"] == "run-2" for e in lineage2["edges"])
    assert len(owner.get("/api/v1/lineage").json()["edges"]) == 3

    # Unknown asset -> 404.
    assert owner.get("/api/v1/lineage/00000000-0000-0000-0000-000000000000").status_code == 404


@pytest.mark.parametrize(
    "mutate, expected_fragment",
    [
        (lambda e: {**e, "eventType": "TELEPORT"}, "eventType"),
        (lambda e: {k: v for k, v in e.items() if k != "job"}, "job"),
        (lambda e: {**e, "eventTime": "not-a-time"}, "eventTime"),
        (lambda e: {**e, "eventTime": "2026-12-20T10:00:00"}, "timezone"),
        (lambda e: {**e, "inputs": [{"namespace": "ns"}]}, "inputs.0.name"),
    ],
)
def test_openlineage_validation_errors(owner: ApiClient, mutate, expected_fragment: str) -> None:
    resp = owner.post("/api/v1/integrations/openlineage/events", json=mutate(_event()))
    assert resp.status_code == 422
    error = resp.json()["error"]
    assert error["code"] == "validation_error"
    assert expected_fragment in error["message"]


def test_openlineage_requires_permission(owner: ApiClient) -> None:
    owner.post(
        "/api/v1/members",
        json={
            "email": "viewer@example.com",
            "display_name": "Viewer",
            "password": "viewer-password-1",
            "role": "VIEWER",
        },
    )
    with TestClient(owner.tc.app) as viewer_tc:
        viewer = ApiClient(viewer_tc)
        viewer.login("viewer@example.com", "viewer-password-1")
        denied = viewer.post("/api/v1/integrations/openlineage/events", json=_event())
        assert denied.status_code == 403
        assert viewer.get("/api/v1/lineage").status_code == 200


def test_dbt_artifact_ingestion(owner: ApiClient) -> None:
    manifest = {
        "nodes": {
            "model.pkg.stg_orders": {
                "resource_type": "model",
                "database": "analytics",
                "schema": "staging",
                "name": "stg_orders",
                "alias": "stg_orders",
                "depends_on": {"nodes": ["source.pkg.raw.orders"]},
            },
            "model.pkg.fct_orders": {
                "resource_type": "model",
                "database": "analytics",
                "schema": "marts",
                "name": "fct_orders",
                "alias": "fct_orders",
                "depends_on": {"nodes": ["model.pkg.stg_orders"]},
            },
            "test.pkg.not_null": {
                "resource_type": "test",
                "database": "analytics",
                "schema": "marts",
                "name": "not_null",
                "depends_on": {"nodes": ["model.pkg.fct_orders"]},
            },
        },
        "sources": {
            "source.pkg.raw.orders": {
                "resource_type": "source",
                "database": "analytics",
                "schema": "raw",
                "name": "orders",
                "identifier": "raw_orders",
            }
        },
    }
    run_results = {
        "results": [
            {"unique_id": "model.pkg.stg_orders", "status": "success", "execution_time": 1.2},
            {"unique_id": "test.pkg.not_null", "status": "fail", "failures": 3},
        ]
    }
    resp = owner.post(
        "/api/v1/integrations/dbt/artifacts",
        json={"manifest": manifest, "run_results": run_results},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["accepted"] is True and body["nodes"] == 3 and body["edges"] == 2
    assert body["run_results"] == {"success": 1, "fail": 1}
    # The failing dbt test becomes a check result on a completed validation run
    # (no workspace asset matches analytics.marts.fct_orders, so no incident opens).
    assert body["test_results"] == {"total": 1, "passed": 0, "failed": 1, "errors": 0, "skipped": 0}
    ingested_run = owner.get(f"/api/v1/runs/{body['run_id']}").json()
    assert ingested_run["status"] == "SUCCEEDED" and ingested_run["kind"] == "VALIDATION"
    assert ingested_run["trigger_type"] == "API" and ingested_run["asset_id"] is None
    assert (
        ingested_run["summary_json"]["failed"] == 1
        and ingested_run["summary_json"]["source"] == "dbt"
    )
    ingested_results = owner.get(f"/api/v1/runs/{body['run_id']}/results").json()["items"]
    assert len(ingested_results) == 1
    assert (
        ingested_results[0]["rule_type"] == "dbt_test" and ingested_results[0]["status"] == "FAILED"
    )
    assert ingested_results[0]["check_key"] == "test.pkg.not_null"
    assert ingested_results[0]["observed_json"]["failures"] == 3
    graph = owner.get("/api/v1/lineage").json()
    dbt_nodes = {(n["namespace"], n["name"]) for n in graph["nodes"]}
    assert dbt_nodes == {
        ("dbt://analytics", "raw.raw_orders"),
        ("dbt://analytics", "staging.stg_orders"),
        ("dbt://analytics", "marts.fct_orders"),
    }
    assert len(graph["edges"]) == 2
    # Re-ingesting does not duplicate nodes/edges.
    owner.post("/api/v1/integrations/dbt/artifacts", json={"manifest": manifest})
    graph2 = owner.get("/api/v1/lineage").json()
    assert len(graph2["nodes"]) == 3 and len(graph2["edges"]) == 2
    # Invalid artifacts produce validation errors.
    bad = owner.post("/api/v1/integrations/dbt/artifacts", json={"manifest": {"nodes": "oops"}})
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "validation_error"
    actions = {a["action"] for a in owner.get("/api/v1/audit-events").json()["items"]}
    assert "lineage.dbt_ingested" in actions and "lineage.event_ingested" not in actions


def test_dbt_test_results_update_incidents_and_auto_resolve(
    owner: ApiClient, worker: WorkerHarness
) -> None:
    from tests.integration.conftest import SAMPLE_DIR

    source = register_file_source(owner, name="files", path=str(SAMPLE_DIR))
    discover_and_run(owner, worker, source["id"])
    asset = next(
        a
        for a in owner.get("/api/v1/assets").json()["items"]
        if a["qualified_name"] == "customers.csv"
    )

    manifest = {
        "nodes": {
            "model.demo.customers": {
                "resource_type": "model",
                "database": "demo",
                "schema": "",
                "name": "customers",
                "alias": "customers.csv",
            },
            "test.demo.not_null_customers_email": {
                "resource_type": "test",
                "database": "demo",
                "schema": "",
                "name": "not_null_customers_email",
                "depends_on": {"nodes": ["model.demo.customers"]},
                "test_metadata": {"name": "not_null", "kwargs": {"column_name": "email"}},
                "config": {"severity": "ERROR"},
            },
        },
        "sources": {},
    }
    failing_results = {
        "results": [
            {"unique_id": "model.demo.customers", "status": "success", "execution_time": 1.0},
            {
                "unique_id": "test.demo.not_null_customers_email",
                "status": "fail",
                "failures": 4,
                "execution_time": 0.2,
                "message": "4 rows have null email",
            },
        ]
    }
    first = owner.post(
        "/api/v1/integrations/dbt/artifacts",
        json={"manifest": manifest, "run_results": failing_results},
    )
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["test_results"] == {"total": 1, "passed": 0, "failed": 1, "errors": 0, "skipped": 0}
    run_id = body["run_id"]
    run = owner.get(f"/api/v1/runs/{run_id}").json()
    assert run["asset_id"] == asset["id"] and run["status"] == "SUCCEEDED"
    incidents = owner.get("/api/v1/incidents", params={"state": "OPEN"}).json()["items"]
    assert len(incidents) == 1
    incident = incidents[0]
    assert incident["check_key"] == "test.demo.not_null_customers_email"
    assert incident["severity"] == "ERROR" and incident["asset_id"] == asset["id"]
    assert incident["title"] == "dbt test not_null failed on customers.csv"
    assert incident["observed_json"]["failures"] == 4 and incident["current_run_id"] == run_id
    assert owner.get(f"/api/v1/assets/{asset['id']}").json()["health_status"] == "CRITICAL"

    # Re-ingesting a still-failing test recurs on the same incident (no duplicate).
    second = owner.post(
        "/api/v1/integrations/dbt/artifacts",
        json={"manifest": manifest, "run_results": failing_results},
    ).json()
    incidents2 = owner.get("/api/v1/incidents", params={"state": "OPEN"}).json()["items"]
    assert len(incidents2) == 1 and incidents2[0]["id"] == incident["id"]
    assert incidents2[0]["event_count"] == 2 and incidents2[0]["current_run_id"] == second["run_id"]
    detail = owner.get(f"/api/v1/incidents/{incident['id']}").json()
    assert [e["event_type"] for e in detail["events"]] == ["OPENED", "RECURRED"]
    assert detail["events"][0]["payload_safe_json"]["source"] == "dbt"

    # Passing test results auto-resolve the incident and restore asset health.
    passing_results = {
        "results": [
            {
                "unique_id": "test.demo.not_null_customers_email",
                "status": "pass",
                "failures": 0,
                "execution_time": 0.15,
            },
        ]
    }
    third = owner.post(
        "/api/v1/integrations/dbt/artifacts",
        json={"manifest": manifest, "run_results": passing_results},
    ).json()
    assert third["test_results"] == {
        "total": 1,
        "passed": 1,
        "failed": 0,
        "errors": 0,
        "skipped": 0,
    }
    resolved = owner.get(f"/api/v1/incidents/{incident['id']}").json()
    assert resolved["incident"]["state"] == "RESOLVED"
    assert "dbt test passed" in (resolved["incident"]["resolution_note"] or "")
    assert resolved["events"][-1]["event_type"] == "AUTO_RESOLVED"
    assert owner.get(f"/api/v1/assets/{asset['id']}").json()["health_status"] == "HEALTHY"
    # Lineage nodes for the dbt model were created alongside the test run.
    graph = owner.get("/api/v1/lineage").json()
    assert any(
        n["name"] == "customers.csv" and n["namespace"] == "dbt://demo" for n in graph["nodes"]
    )
