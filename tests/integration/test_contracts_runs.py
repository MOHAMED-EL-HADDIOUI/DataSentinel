from __future__ import annotations

from pathlib import Path

import pytest

from tests.integration.conftest import discover_and_run, register_file_source
from tests.integration.helpers import ApiClient, WorkerHarness

pytestmark = pytest.mark.integration

ORDERS_YAML = """\
version: 1
asset:
  source: files
  name: orders.csv
  owner: data-platform
  tags: [finance]
schedule:
  mode: orchestrator
checks:
  - id: id-not-null
    type: not_null
    column: order_id
    severity: critical
  - id: id-unique
    type: unique
    columns: [order_id]
    severity: critical
  - id: status-valid
    type: accepted_values
    column: status
    values: [pending, paid, cancelled]
    severity: error
  - id: amount-positive
    type: min_value
    column: amount
    min: 0
    severity: error
  - id: rows-enough
    type: row_count
    min_rows: 1
    severity: warning
"""


def _orders_dataset(root: Path, name: str = "orders") -> Path:
    import uuid

    d = root / f"{name}-{uuid.uuid4().hex[:8]}"
    d.mkdir(parents=True)
    (d / "orders.csv").write_text(
        "order_id,status,amount\n1,paid,10.5\n2,pending,20.0\n3,cancelled,5.25\n4,paid,7.0\n"
    )
    return d


def _setup_asset(
    api: ApiClient,
    worker: WorkerHarness,
    root: Path,
    *,
    name: str = "files",
    dirname: str = "orders",
) -> tuple[dict, dict]:
    d = _orders_dataset(root, dirname)
    source = register_file_source(api, name=name, path=str(d))
    discover_and_run(api, worker, source["id"])
    asset = next(
        a for a in api.get("/api/v1/assets").json()["items"] if a["qualified_name"] == "orders.csv"
    )
    return source, asset


def test_contract_validation_endpoint_reports_line_errors(owner: ApiClient) -> None:
    ok = owner.post("/api/v1/contracts/validate", json={"yaml": ORDERS_YAML})
    assert ok.status_code == 200
    assert ok.json()["valid"] is True and ok.json()["errors"] == []
    assert ok.json()["spec"]["checks"][0]["id"] == "id-not-null"

    bad_yaml = "version: 1\nasset: {source: files, name: orders.csv}\nchecks:\n  - id: bad\n    type: not_null\n    column: a\n    severity: blocker\n"
    bad = owner.post("/api/v1/contracts/validate", json={"yaml": bad_yaml})
    assert bad.status_code == 200
    report = bad.json()
    assert report["valid"] is False
    assert report["errors"][0]["path"] == "checks[0].severity"
    assert report["errors"][0]["line"] == 7
    # Exactly one of yaml/spec is required.
    neither = owner.post("/api/v1/contracts/validate", json={})
    assert neither.status_code == 422
    spec_form = owner.post(
        "/api/v1/contracts/validate",
        json={
            "spec": {
                "version": 1,
                "asset": {"source": "files", "name": "orders.csv"},
                "checks": [{"id": "c1", "type": "not_null", "column": "a"}],
            }
        },
    )
    assert spec_form.status_code == 200 and spec_form.json()["valid"] is True


def test_contract_lifecycle_versioning_and_status(
    owner: ApiClient, worker: WorkerHarness, files_root: Path
) -> None:
    _source, asset = _setup_asset(owner, worker, files_root)

    # Asset mismatch is rejected with field-level errors.
    wrong = ORDERS_YAML.replace("name: orders.csv", "name: other.csv")
    mismatch = owner.post(
        "/api/v1/contracts", json={"asset_id": asset["id"], "name": "orders", "yaml": wrong}
    )
    assert mismatch.status_code == 422
    err = mismatch.json()["error"]
    assert err["code"] == "invalid_contract"
    assert err["field_errors"][0]["path"] == "asset.name"

    # Invalid YAML on create is rejected with line/field details.
    bad = owner.post(
        "/api/v1/contracts",
        json={
            "asset_id": asset["id"],
            "name": "orders",
            "yaml": ORDERS_YAML.replace("type: not_null", "type: teleport"),
        },
    )
    assert bad.status_code == 422
    assert bad.json()["error"]["field_errors"][0]["path"] == "checks[0].type"

    created = owner.post(
        "/api/v1/contracts", json={"asset_id": asset["id"], "name": "orders", "yaml": ORDERS_YAML}
    )
    assert created.status_code == 201, created.text
    contract = created.json()
    assert contract["current_version"] == 1 and contract["status"] == "ACTIVE"
    assert contract["current"]["version"] == 1
    assert len(contract["current"]["checks"]) == 5
    # Contract metadata updates the asset owner/tags.
    asset_after = owner.get(f"/api/v1/assets/{asset['id']}").json()
    assert asset_after["owner"] == "data-platform" and asset_after["tags"] == ["finance"]

    dup = owner.post(
        "/api/v1/contracts", json={"asset_id": asset["id"], "name": "orders", "yaml": ORDERS_YAML}
    )
    assert dup.status_code == 409
    listed = owner.get("/api/v1/contracts", params={"asset_id": asset["id"]}).json()["items"]
    assert len(listed) == 1

    # Updating creates a new immutable version; v1 remains readable.
    v2_yaml = ORDERS_YAML.replace("min_rows: 1", "min_rows: 2").replace(
        "severity: warning", "severity: error"
    )
    updated = owner.put(f"/api/v1/contracts/{contract['id']}", json={"yaml": v2_yaml})
    assert updated.status_code == 200
    body = updated.json()
    assert body["current_version"] == 2
    assert body["current"]["version"] == 2
    assert body["current"]["spec_json"]["checks"][4]["min_rows"] == 2
    versions = owner.get(f"/api/v1/contracts/{contract['id']}/versions").json()["items"]
    assert [v["version"] for v in versions] == [2, 1]
    assert versions[1]["spec_json"]["checks"][4]["min_rows"] == 1
    # Draft validation for an existing contract also checks asset consistency.
    invalid_for_contract = owner.post(
        f"/api/v1/contracts/{contract['id']}/validate", json={"yaml": wrong}
    )
    assert invalid_for_contract.status_code == 200 and invalid_for_contract.json()["valid"] is False

    # Disabled contracts cannot be run.
    disabled = owner.post(f"/api/v1/contracts/{contract['id']}/status", json={"status": "DISABLED"})
    assert disabled.status_code == 200 and disabled.json()["status"] == "DISABLED"
    blocked = owner.post(f"/api/v1/contracts/{contract['id']}/runs")
    assert blocked.status_code == 409
    again = owner.post(f"/api/v1/contracts/{contract['id']}/status", json={"status": "ACTIVE"})
    assert again.status_code == 200 and again.json()["status"] == "ACTIVE"
    assert owner.get(f"/api/v1/contracts/{contract['id']}").json()["status"] == "ACTIVE"
    # Audit trail includes contract actions.
    actions = {a["action"] for a in owner.get("/api/v1/audit-events").json()["items"]}
    assert {"contract.created", "contract.version_created", "contract.status_changed"} <= actions


def test_validation_run_execution_results_and_idempotency(
    owner: ApiClient, worker: WorkerHarness, files_root: Path
) -> None:
    _source, asset = _setup_asset(owner, worker, files_root)
    contract = owner.post(
        "/api/v1/contracts", json={"asset_id": asset["id"], "name": "orders", "yaml": ORDERS_YAML}
    ).json()

    first = owner.post(
        f"/api/v1/contracts/{contract['id']}/runs", headers={"Idempotency-Key": "run-key-1"}
    )
    assert first.status_code == 202
    accepted = first.json()
    assert accepted["status"] == "QUEUED" and accepted["idempotent_replay"] is False
    replay = owner.post(
        f"/api/v1/contracts/{contract['id']}/runs", headers={"Idempotency-Key": "run-key-1"}
    )
    assert replay.status_code == 202
    assert (
        replay.json()["run_id"] == accepted["run_id"] and replay.json()["idempotent_replay"] is True
    )
    assert replay.headers.get("Idempotent-Replayed") == "true"
    # A queued run appears in list; a second run without key is distinct.
    other = owner.post(f"/api/v1/contracts/{contract['id']}/runs")
    assert other.json()["run_id"] != accepted["run_id"]
    # Cancel the second run while queued: it must stay cancelled even after worker drains outbox.
    cancelled = owner.post(f"/api/v1/runs/{other.json()['run_id']}/cancel")
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "CANCELLED"

    processed = worker.drain()
    assert processed["runs"] >= 2
    run = owner.get(f"/api/v1/runs/{accepted['run_id']}").json()
    assert run["status"] == "SUCCEEDED" and run["attempt_count"] == 0
    assert run["summary_json"]["total"] == 5
    assert run["summary_json"]["passed"] == 5 and run["summary_json"]["failed"] == 0
    assert run["started_at"] and run["finished_at"]
    results = owner.get(f"/api/v1/runs/{accepted['run_id']}/results").json()["items"]
    assert len(results) == 5
    assert all(r["status"] == "PASSED" for r in results)
    assert {r["check_key"] for r in results} == {
        "id-not-null",
        "id-unique",
        "status-valid",
        "amount-positive",
        "rows-enough",
    }
    assert all(r["observed_json"] and r["expected_json"] and r["duration_ms"] >= 0 for r in results)

    # Cancelled run was never executed: no results and stays CANCELLED.
    cancelled_run = owner.get(f"/api/v1/runs/{other.json()['run_id']}").json()
    assert cancelled_run["status"] == "CANCELLED"
    assert cancelled_run["finished_at"] is not None
    assert owner.get(f"/api/v1/runs/{other.json()['run_id']}/results").json()["items"] == []
    # Executing a finished run again is idempotent.
    assert worker.execute_run(accepted["run_id"]) == "SUCCEEDED"
    assert worker.execute_run(other.json()["run_id"]) == "CANCELLED"
    # Cancelling a finished run conflicts.
    assert owner.post(f"/api/v1/runs/{accepted['run_id']}/cancel").status_code == 409

    # Run listing filters.
    runs = owner.get("/api/v1/runs", params={"kind": "VALIDATION", "asset_id": asset["id"]}).json()[
        "items"
    ]
    assert len(runs) == 2
    assert (
        owner.get("/api/v1/runs", params={"status": "SUCCEEDED"}).json()["items"][0]["id"]
        == accepted["run_id"]
    )


def test_all_rule_categories_end_to_end(
    owner: ApiClient, worker: WorkerHarness, files_root: Path
) -> None:
    d = files_root / "matrix"
    d.mkdir(parents=True)
    (d / "data.csv").write_text(
        "id,code,status,price,created_at\n"
        "1,AB-1,active,10.0,2026-12-19T10:00:00+00:00\n"
        "2,CD-2,active,20.0,2026-12-19T11:00:00+00:00\n"
        "3,EF-3,inactive,30.0,2026-12-19T12:00:00+00:00\n"
    )
    source = register_file_source(owner, name="matrix", path=str(d))
    discover_and_run(owner, worker, source["id"])
    asset = owner.get("/api/v1/assets").json()["items"][0]
    yaml_text = """\
version: 1
asset: {source: matrix, name: data.csv}
checks:
  - {id: c01, type: not_null, column: id}
  - {id: c02, type: null_percentage, column: id, max_percentage: 0}
  - {id: c03, type: unique, columns: [id]}
  - {id: c04, type: duplicate_rows, columns: [status], max_count: 1}
  - {id: c05, type: min_value, column: price, min: 10}
  - {id: c06, type: max_value, column: price, max: 30}
  - {id: c07, type: range, column: price, min: 10, max: 30, max_inclusive: false}
  - {id: c08, type: accepted_values, column: status, values: [active, inactive]}
  - {id: c09, type: regex, column: code, pattern: '^[A-Z]{2}-[0-9]$'}
  - {id: c10, type: string_length, column: status, min_length: 6, max_length: 8}
  - {id: c11, type: row_count, min_rows: 3, max_rows: 3}
  - {id: c12, type: freshness, column: created_at, max_delay: 1000d}
  - {id: c13, type: column_exists, column: price}
  - {id: c14, type: column_type, column: id, types: [integer]}
  - {id: c15, type: column_set, mode: allowlist, columns: [id, code, status, price, created_at]}
  - {id: c16, type: column_nullability, column: id, nullable: true}
  - id: c17
    type: sql_predicate
    predicate: '"price" >= 10 AND "status" IN (''active'', ''inactive'')'
"""
    contract = owner.post(
        "/api/v1/contracts", json={"asset_id": asset["id"], "name": "matrix", "yaml": yaml_text}
    ).json()
    accepted = owner.post(f"/api/v1/contracts/{contract['id']}/runs").json()
    worker.drain()
    run = owner.get(f"/api/v1/runs/{accepted['run_id']}").json()
    assert run["status"] == "SUCCEEDED"
    assert run["summary_json"]["total"] == 17
    assert run["summary_json"]["errors"] == 0
    results = {
        r["check_key"]: r
        for r in owner.get(f"/api/v1/runs/{accepted['run_id']}/results").json()["items"]
    }
    passed = {k for k, v in results.items() if v["status"] == "PASSED"}
    failed = {k for k, v in results.items() if v["status"] == "FAILED"}
    assert failed == {"c07"}, results["c07"]
    assert passed == {f"c{i:02d}" for i in range(1, 18) if i != 7}
    # Asset health reflects the failed WARNING/ERROR incident.
    assert owner.get(f"/api/v1/assets/{asset['id']}").json()["health_status"] == "CRITICAL"


def test_anomaly_checks_warmup_detection_and_incidents(
    owner: ApiClient, worker: WorkerHarness, files_root: Path
) -> None:
    d = files_root / "anomaly"
    d.mkdir(parents=True)
    csv = d / "metrics.csv"

    def write_rows(n: int) -> None:
        lines = ["id,value"] + [f"{i},{i * 2}" for i in range(1, n + 1)]
        csv.write_text("\n".join(lines) + "\n")

    counts = [10, 12, 11, 10, 12, 11]
    write_rows(counts[0])
    source = register_file_source(owner, name="anomaly-files", path=str(d))
    discover_and_run(owner, worker, source["id"])
    asset = next(
        a
        for a in owner.get("/api/v1/assets").json()["items"]
        if a["qualified_name"] == "metrics.csv"
    )
    yaml_text = """\
version: 1
asset: {source: anomaly-files, name: metrics.csv}
checks:
  - id: volume-anomaly
    type: row_count_anomaly
    severity: error
    baseline:
      strategy: rolling_median_mad
      lookback_runs: 14
      min_history: 4
      sensitivity: 3.5
  - id: id-not-null
    type: not_null
    column: id
    severity: error
"""
    contract = owner.post(
        "/api/v1/contracts", json={"asset_id": asset["id"], "name": "anomaly", "yaml": yaml_text}
    ).json()
    run_ids = []
    for i, count in enumerate(counts):
        write_rows(count)
        accepted = owner.post(f"/api/v1/contracts/{contract['id']}/runs").json()
        worker.drain()
        run_ids.append(accepted["run_id"])
        results = {
            r["check_key"]: r
            for r in owner.get(f"/api/v1/runs/{accepted['run_id']}/results").json()["items"]
        }
        anomaly = results["volume-anomaly"]
        assert anomaly["status"] == "PASSED", (i, anomaly)
        if i < 4:
            assert anomaly["observed_json"]["warmup"] is True
            assert anomaly["observed_json"]["history_available"] == i
            assert anomaly["expected_json"]["warmup_remaining"] == 4 - i
        else:
            assert anomaly["observed_json"]["warmup"] is False
            assert anomaly["observed_json"]["window_size"] == i
    assert owner.get("/api/v1/incidents").json()["items"] == []
    baselines = owner.get(f"/api/v1/assets/{asset['id']}/baselines").json()["items"]
    assert [b["metric_key"] for b in baselines] == ["row_count"]
    assert baselines[0]["snapshot_json"]["window_size"] == 5

    # Inject a volume spike: 60 rows vs baseline ~11 -> anomaly -> incident.
    write_rows(60)
    accepted = owner.post(f"/api/v1/contracts/{contract['id']}/runs").json()
    worker.drain()
    results = {
        r["check_key"]: r
        for r in owner.get(f"/api/v1/runs/{accepted['run_id']}/results").json()["items"]
    }
    anomaly = results["volume-anomaly"]
    assert anomaly["status"] == "FAILED"
    assert anomaly["observed_json"]["is_anomaly"] is True
    assert anomaly["observed_json"]["direction"] == "high"
    assert anomaly["observed_json"]["value"] == 60.0
    assert anomaly["observed_json"]["baseline"] == 11.0
    assert anomaly["observed_json"]["baseline_version"]
    assert anomaly["observed_json"]["window_size"] == 6
    incidents = owner.get("/api/v1/incidents").json()["items"]
    assert len(incidents) == 1
    assert incidents[0]["check_key"] == "volume-anomaly" and incidents[0]["state"] == "OPEN"
    assert (
        incidents[0]["severity"] == "ERROR" and incidents[0]["current_run_id"] == accepted["run_id"]
    )
    assert incidents[0]["observed_json"]["value"] == 60.0
    assert owner.get(f"/api/v1/assets/{asset['id']}").json()["health_status"] == "CRITICAL"

    # Recovery: back to ~12 rows -> check passes and incident auto-resolves.
    write_rows(12)
    accepted = owner.post(f"/api/v1/contracts/{contract['id']}/runs").json()
    worker.drain()
    results = {
        r["check_key"]: r
        for r in owner.get(f"/api/v1/runs/{accepted['run_id']}/results").json()["items"]
    }
    assert results["volume-anomaly"]["status"] == "PASSED"
    incident = owner.get(f"/api/v1/incidents/{incidents[0]['id']}").json()["incident"]
    assert incident["state"] == "RESOLVED"
    assert "Auto-resolved" in incident["resolution_note"]
    assert owner.get(f"/api/v1/assets/{asset['id']}").json()["health_status"] == "HEALTHY"
