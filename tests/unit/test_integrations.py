from __future__ import annotations

import pytest
from datasentinel_integrations_dbt import (
    DbtArtifactError,
    parse_manifest_lineage,
    parse_run_results,
)
from datasentinel_integrations_openlineage import (
    OpenLineageValidationError,
    parse_openlineage_event,
)

pytestmark = pytest.mark.unit

OL_EVENT = {
    "eventType": "COMPLETE",
    "eventTime": "2026-12-20T10:00:00Z",
    "run": {"runId": "run-123"},
    "job": {"namespace": "airflow", "name": "nightly"},
    "inputs": [{"namespace": "postgres://warehouse", "name": "analytics.orders"}],
    "outputs": [{"namespace": "postgres://warehouse", "name": "analytics.daily"}],
}


def test_openlineage_valid_event() -> None:
    ev = parse_openlineage_event(OL_EVENT)
    assert ev.event_type == "COMPLETE"
    assert ev.run_id == "run-123"
    assert ev.job.namespace == "airflow" and ev.job.name == "nightly"
    assert [d.name for d in ev.inputs] == ["analytics.orders"]
    assert [d.name for d in ev.outputs] == ["analytics.daily"]
    assert ev.event_time.tzinfo is not None
    # Unknown facets/extra fields are tolerated (OpenLineage extensibility).
    extended = {
        **OL_EVENT,
        "schemaURL": "https://openlineage.io/spec/2-0-2/RunEvent.json",
        "custom": 1,
    }
    extended["inputs"] = [{"namespace": "ns", "name": "ds", "facets": {"schema": {"fields": []}}}]
    assert parse_openlineage_event(extended).inputs[0].name == "ds"


@pytest.mark.parametrize(
    "payload, field",
    [
        ({**OL_EVENT, "eventType": "TELEPORT"}, "eventType"),
        ({**OL_EVENT, "eventTime": "yesterday"}, "eventTime"),
        ({**OL_EVENT, "eventTime": "2026-12-20T10:00:00"}, "eventTime"),  # naive timestamp
        ({**OL_EVENT, "run": {}}, "run.runId"),
        ({**OL_EVENT, "job": {"namespace": "", "name": "x"}}, "job.namespace"),
        ({**OL_EVENT, "inputs": [{"namespace": "ns"}]}, "inputs.0.name"),
        ({k: v for k, v in OL_EVENT.items() if k != "job"}, "job"),
    ],
)
def test_openlineage_invalid_events_return_field_errors(payload: dict, field: str) -> None:
    with pytest.raises(OpenLineageValidationError) as exc:
        parse_openlineage_event(payload)
    paths = [e["path"] for e in exc.value.errors]
    assert any(p == field or p.startswith(field) for p in paths), paths


def test_dbt_manifest_lineage() -> None:
    manifest = {
        "nodes": {
            "model.pkg.stg_orders": {
                "resource_type": "model",
                "database": "analytics",
                "schema": "staging",
                "name": "stg_orders",
                "alias": "stg_orders",
                "depends_on": {"nodes": ["source.pkg.raw.orders"]},
                "config": {"materialized": "view"},
            },
            "model.pkg.orders": {
                "resource_type": "model",
                "database": "analytics",
                "schema": "marts",
                "name": "orders",
                "alias": "fct_orders",
                "depends_on": {"nodes": ["model.pkg.stg_orders"]},
                "config": {"materialized": "table"},
            },
            "test.pkg.not_null_orders": {
                "resource_type": "test",
                "database": "analytics",
                "schema": "marts",
                "name": "not_null_orders",
                "depends_on": {"nodes": ["model.pkg.orders"]},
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
    lineage = parse_manifest_lineage(manifest)
    names = {(n.namespace, n.name) for n in lineage.nodes}
    assert ("dbt://analytics", "raw.raw_orders") in names
    assert ("dbt://analytics", "staging.stg_orders") in names
    assert ("dbt://analytics", "marts.fct_orders") in names
    assert all(n.resource_type != "test" for n in lineage.nodes)
    edges = {(e.upstream_id, e.downstream_id) for e in lineage.edges}
    assert ("source.pkg.raw.orders", "model.pkg.stg_orders") in edges
    assert ("model.pkg.stg_orders", "model.pkg.orders") in edges
    assert len(edges) == 2
    assert parse_manifest_lineage(manifest) == lineage  # deterministic order
    assert parse_manifest_lineage({}) == parse_manifest_lineage({})  # empty ok


def test_dbt_invalid_manifest_and_run_results() -> None:
    with pytest.raises(DbtArtifactError):
        parse_manifest_lineage({"nodes": "not-a-dict"})  # type: ignore[arg-type]
    with pytest.raises(DbtArtifactError):
        parse_run_results({"results": "nope"})  # type: ignore[arg-type]
    summary = parse_run_results(
        {
            "results": [
                {"unique_id": "model.pkg.orders", "status": "success", "execution_time": 1.5},
                {
                    "unique_id": "test.pkg.not_null",
                    "status": "fail",
                    "failures": 2,
                    "message": "2 rows failed",
                },
                {"unique_id": "test.pkg.unique", "status": "success"},
            ]
        }
    )
    assert summary.counts == {"success": 2, "fail": 1}
    assert summary.results[1].failures == 2


def test_dbt_test_result_parsing_and_status_mapping() -> None:
    from datasentinel_integrations_dbt import parse_manifest_tests, parse_test_results

    manifest = {
        "nodes": {
            "model.demo.orders": {
                "resource_type": "model",
                "database": "analytics",
                "schema": "analytics",
                "name": "orders",
                "alias": "orders",
            },
            "model.demo.stg": {
                "resource_type": "model",
                "database": "analytics",
                "schema": "staging",
                "name": "stg",
                "alias": "stg",
            },
            "test.demo.not_null_orders_status.abc": {
                "resource_type": "test",
                "database": "analytics",
                "schema": "analytics",
                "name": "not_null_orders_status",
                "depends_on": {"nodes": ["model.demo.orders"]},
                "test_metadata": {"name": "not_null", "kwargs": {"column_name": "status"}},
                "config": {"severity": "ERROR"},
            },
            "test.demo.warn_orders_amount.def": {
                "resource_type": "test",
                "database": "analytics",
                "schema": "analytics",
                "name": "warn_orders_amount",
                "depends_on": {"nodes": ["model.demo.orders"]},
                "config": {"severity": "WARN"},
            },
            "test.demo.missing_asset.ghi": {
                "resource_type": "test",
                "database": "analytics",
                "schema": "marts",
                "name": "orphan_test",
                "depends_on": {"nodes": ["model.demo.unknown"]},
            },
            "test.demo." + "x" * 70: {
                "resource_type": "test",
                "database": "analytics",
                "schema": "marts",
                "name": "long_id_test",
                "depends_on": {"nodes": ["model.demo.stg"]},
            },
        },
        "sources": {},
    }
    tests = parse_manifest_tests(manifest)
    info = tests["test.demo.not_null_orders_status.abc"]
    assert info.name == "not_null"
    assert info.column == "status" and info.attached_node == "model.demo.orders"
    assert info.attached_dataset == "analytics.orders" and info.severity == "ERROR"
    assert tests["test.demo.warn_orders_amount.def"].severity == "WARNING"
    assert tests["test.demo.missing_asset.ghi"].attached_dataset is None

    run_results = {
        "results": [
            {"unique_id": "model.demo.orders", "status": "success", "execution_time": 3.0},
            {
                "unique_id": "test.demo.not_null_orders_status.abc",
                "status": "fail",
                "failures": 2,
                "execution_time": 0.125,
                "message": "2 rows failed",
            },
            {
                "unique_id": "test.demo.warn_orders_amount.def",
                "status": "warn",
                "failures": 1,
                "execution_time": 0.05,
            },
            {
                "unique_id": "test.demo.missing_asset.ghi",
                "status": "error",
                "execution_time": 0.01,
                "message": "Database error",
            },
            {"unique_id": "test.demo.long.never", "status": "skipped"},
        ]
    }
    results = parse_test_results(manifest, run_results)
    by_id = {r.unique_id: r for r in results}
    assert "model.demo.orders" not in by_id  # non-test results are ignored
    failed = by_id["test.demo.not_null_orders_status.abc"]
    assert failed.status == "FAILED" and failed.raw_status == "fail"
    assert failed.failures == 2 and failed.execution_time_ms == 125
    assert (
        failed.attached_dataset == "analytics.orders"
        and failed.attached_namespace == "dbt://analytics"
    )
    assert failed.column == "status" and failed.severity == "ERROR"
    warn = by_id["test.demo.warn_orders_amount.def"]
    assert warn.status == "PASSED" and warn.severity == "WARNING"  # dbt warn does not fail
    error = by_id["test.demo.missing_asset.ghi"]
    assert (
        error.status == "ERROR" and error.attached_dataset is None and error.attached_node is None
    )
    skipped = by_id["test.demo.long.never"]
    assert skipped.status == "SKIPPED"
    # deterministic order & duplicate unique_ids ignored
    assert parse_test_results(manifest, run_results) == results
    dup = parse_test_results(
        manifest, {"results": run_results["results"] + [run_results["results"][1]]}
    )
    assert len(dup) == len(results)
    # Too-long unique ids map to a stable <=64 char key.
    from datasentinel_application.dbt_ingest import dbt_check_key

    long_id = "test.demo." + "y" * 80
    key = dbt_check_key(long_id)
    assert len(key) <= 64 and key == dbt_check_key(long_id) and key != dbt_check_key(long_id + "z")
    assert dbt_check_key("test.demo.short") == "test.demo.short"
