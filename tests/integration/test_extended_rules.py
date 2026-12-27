from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from tests.integration.conftest import discover_and_run, register_file_source
from tests.integration.helpers import ApiClient, WorkerHarness

pytestmark = pytest.mark.integration


def _new_dir(root: Path) -> Path:
    d = root / f"ext-{uuid.uuid4().hex[:8]}"
    d.mkdir(parents=True)
    return d


def test_date_parseable_and_referential_integrity_end_to_end(
    owner: ApiClient, worker: WorkerHarness, files_root: Path
) -> None:
    d = _new_dir(files_root)
    (d / "parents.csv").write_text("id,code\n1,A\n2,B\n")
    (d / "children.csv").write_text(
        "id,parent_id,amount,event_date\n"
        "1,1,10.5,2026-12-10\n"
        "2,2,20.5,2026-12-11\n"
        "3,999,30.5,bad-date\n"
        "4,,40.5,2026-12-13\n"
    )
    source = register_file_source(owner, name="ext-files", path=str(d))
    discover_and_run(owner, worker, source["id"])
    children = next(
        a
        for a in owner.get("/api/v1/assets").json()["items"]
        if a["qualified_name"] == "children.csv"
    )

    yaml_text = """\
version: 1
asset: {source: ext-files, name: children.csv}
checks:
  - id: dates-valid
    type: date_parseable
    column: event_date
    target: date
    allow_null: true
    severity: error
  - id: ref-orphans
    type: referential_integrity
    column: parent_id
    references_asset: parents.csv
    references_column: id
    allow_null: true
    severity: error
  - id: ref-strict-null
    type: referential_integrity
    column: parent_id
    references_asset: parents.csv
    references_column: id
    allow_null: false
    severity: warning
"""
    contract = owner.post(
        "/api/v1/contracts", json={"asset_id": children["id"], "name": "ext", "yaml": yaml_text}
    )
    assert contract.status_code == 201, contract.text
    accepted = owner.post(f"/api/v1/contracts/{contract.json()['id']}/runs").json()
    worker.drain()
    run = owner.get(f"/api/v1/runs/{accepted['run_id']}").json()
    assert run["status"] == "SUCCEEDED"
    assert run["summary_json"]["total"] == 3 and run["summary_json"]["errors"] == 0
    results = {
        r["check_key"]: r
        for r in owner.get(f"/api/v1/runs/{accepted['run_id']}/results").json()["items"]
    }
    assert results["dates-valid"]["status"] == "FAILED"
    assert results["dates-valid"]["observed_json"]["non_parseable_count"] == 1
    assert results["dates-valid"]["observed_json"]["invalid_count"] == 1
    assert results["ref-orphans"]["status"] == "FAILED"
    assert results["ref-orphans"]["observed_json"]["orphan_count"] == 1
    assert results["ref-orphans"]["observed_json"]["references_asset"] == "parents.csv"
    assert results["ref-orphans"]["observed_json"]["invalid_count"] == 1
    assert results["ref-strict-null"]["status"] == "FAILED"
    assert results["ref-strict-null"]["observed_json"]["invalid_count"] == 2
    incidents = owner.get("/api/v1/incidents", params={"state": "OPEN"}).json()["items"]
    assert {i["check_key"] for i in incidents} == {"dates-valid", "ref-orphans", "ref-strict-null"}
    incident_by_key = {i["check_key"]: i["id"] for i in incidents}
    assert owner.get(f"/api/v1/assets/{children['id']}").json()["health_status"] == "CRITICAL"

    # Fix the data: orphans and invalid dates disappear; passing checks auto-resolve incidents.
    (d / "children.csv").write_text(
        "id,parent_id,amount,event_date\n"
        "1,1,10.5,2026-12-10\n"
        "2,2,20.5,2026-12-11\n"
        "3,1,30.5,2026-12-12\n"
        "4,,40.5,2026-12-13\n"
    )
    accepted2 = owner.post(f"/api/v1/contracts/{contract.json()['id']}/runs").json()
    worker.drain()
    run2 = owner.get(f"/api/v1/runs/{accepted2['run_id']}").json()
    assert (
        run2["summary_json"]["failed"] == 1
    )  # only ref-strict-null (null not allowed) still fails
    assert run2["summary_json"]["passed"] == 2
    for resolved_key in ("dates-valid", "ref-orphans"):
        detail = owner.get(f"/api/v1/incidents/{incident_by_key[resolved_key]}").json()["incident"]
        assert detail["state"] == "RESOLVED"
    still_open = owner.get(f"/api/v1/incidents/{incident_by_key['ref-strict-null']}").json()[
        "incident"
    ]
    assert still_open["state"] == "OPEN"
    assert owner.get(f"/api/v1/assets/{children['id']}").json()["health_status"] == "WARNING"

    # Missing reference asset -> ERROR result, run still succeeds.
    missing_yaml = yaml_text.replace(
        "references_asset: parents.csv", "references_asset: does_not_exist.csv"
    )
    contract2 = owner.post(
        "/api/v1/contracts",
        json={"asset_id": children["id"], "name": "ext-missing", "yaml": missing_yaml},
    ).json()
    accepted3 = owner.post(f"/api/v1/contracts/{contract2['id']}/runs").json()
    worker.drain()
    res3 = {
        r["check_key"]: r
        for r in owner.get(f"/api/v1/runs/{accepted3['run_id']}/results").json()["items"]
    }
    assert res3["ref-orphans"]["status"] == "ERROR"
    assert res3["ref-orphans"]["error_code"] == "reference_not_found"
    assert "does_not_exist.csv" in res3["ref-orphans"]["message"]

    # Reference asset that exists only in another source -> ERROR reference_cross_source.
    other_dir = _new_dir(files_root)
    (other_dir / "parents.csv").write_text("id,code\n1,A\n")
    other_source = register_file_source(owner, name="ext-other", path=str(other_dir))
    discover_and_run(owner, worker, other_source["id"])
    cross_dir = _new_dir(files_root)
    (cross_dir / "children.csv").write_text("id,parent_id\n1,1\n2,2\n")
    cross_source = register_file_source(owner, name="ext-cross", path=str(cross_dir))
    discover_and_run(owner, worker, cross_source["id"])
    cross_asset = next(
        a
        for a in owner.get("/api/v1/assets").json()["items"]
        if a["qualified_name"] == "children.csv" and a["data_source_id"] == cross_source["id"]
    )
    cross_yaml = """\
version: 1
asset: {source: ext-cross, name: children.csv}
checks:
  - id: ref-cross
    type: referential_integrity
    column: parent_id
    references_asset: parents.csv
    references_column: id
    allow_null: true
"""
    contract3 = owner.post(
        "/api/v1/contracts",
        json={"asset_id": cross_asset["id"], "name": "cross", "yaml": cross_yaml},
    ).json()
    accepted4 = owner.post(f"/api/v1/contracts/{contract3['id']}/runs").json()
    worker.drain()
    res4 = {
        r["check_key"]: r
        for r in owner.get(f"/api/v1/runs/{accepted4['run_id']}/results").json()["items"]
    }
    assert res4["ref-cross"]["status"] == "ERROR"
    assert res4["ref-cross"]["error_code"] == "reference_cross_source"
    # The referenced asset from the other source works when the asset exists in the same source.
    (cross_dir / "parents.csv").write_text("id,code\n1,A\n2,B\n")
    discover_and_run(owner, worker, cross_source["id"])
    accepted5 = owner.post(f"/api/v1/contracts/{contract3['id']}/runs").json()
    worker.drain()
    res5 = {
        r["check_key"]: r
        for r in owner.get(f"/api/v1/runs/{accepted5['run_id']}/results").json()["items"]
    }
    assert res5["ref-cross"]["status"] == "PASSED"
    assert res5["ref-cross"]["observed_json"]["non_null_count"] == 2


def test_distribution_drift_warmup_detection_and_recovery(
    owner: ApiClient, worker: WorkerHarness, files_root: Path
) -> None:
    d = _new_dir(files_root)
    csv = d / "measurements.csv"

    def write_uniform() -> None:
        lines = ["id,amount"] + [f"{i},{i}.0" for i in range(100)]
        csv.write_text("\n".join(lines) + "\n")

    def write_skewed() -> None:
        amounts: list[float] = [1.0] * 60 + [25.0] * 10 + [45.0] * 10 + [75.0] * 10 + [95.0] * 10
        lines = ["id,amount"] + [f"{i},{a}" for i, a in enumerate(amounts)]
        csv.write_text("\n".join(lines) + "\n")

    write_uniform()
    source = register_file_source(owner, name="drift-files", path=str(d))
    discover_and_run(owner, worker, source["id"])
    asset = next(
        a
        for a in owner.get("/api/v1/assets").json()["items"]
        if a["qualified_name"] == "measurements.csv"
    )
    yaml_text = """\
version: 1
asset: {source: drift-files, name: measurements.csv}
checks:
  - id: amount-distribution
    type: distribution_drift
    column: amount
    method: psi
    threshold: 0.2
    bins: 10
    severity: error
  - id: id-not-null
    type: not_null
    column: id
    severity: error
"""
    contract = owner.post(
        "/api/v1/contracts", json={"asset_id": asset["id"], "name": "drift", "yaml": yaml_text}
    ).json()

    def run_contract() -> tuple[str, dict]:
        accepted = owner.post(f"/api/v1/contracts/{contract['id']}/runs").json()
        worker.drain()
        results = {
            r["check_key"]: r
            for r in owner.get(f"/api/v1/runs/{accepted['run_id']}/results").json()["items"]
        }
        return accepted["run_id"], results

    # Run 1: warm-up stores the baseline histogram and passes.
    _, r1 = run_contract()
    d1 = r1["amount-distribution"]
    assert d1["status"] == "PASSED"
    assert d1["observed_json"]["warmup"] is True
    assert d1["observed_json"]["is_drift"] is False
    assert d1["observed_json"]["bins"] == 10
    assert sum(d1["observed_json"]["counts"]) == 100
    assert len(d1["observed_json"]["counts"]) == 10 and set(d1["observed_json"]["counts"]) == {10}
    baselines = owner.get(f"/api/v1/assets/{asset['id']}/baselines").json()["items"]
    assert any(b["metric_key"] == "histogram:amount" for b in baselines)
    assert owner.get("/api/v1/incidents").json()["items"] == []

    # Run 2: identical distribution -> no drift, bins locked to the baseline bounds.
    _, r2 = run_contract()
    d2 = r2["amount-distribution"]
    assert d2["status"] == "PASSED"
    assert d2["observed_json"]["warmup"] is False
    assert d2["observed_json"]["is_drift"] is False
    assert d2["observed_json"]["psi"] == 0.0
    assert d2["observed_json"]["lo"] == 0.0 and d2["observed_json"]["hi"] == 99.0

    # Run 3: skewed distribution -> drift detected, incident opens, asset critical.
    write_skewed()
    run3_id, r3 = run_contract()
    d3 = r3["amount-distribution"]
    assert d3["status"] == "FAILED"
    assert d3["observed_json"]["warmup"] is False and d3["observed_json"]["is_drift"] is True
    assert d3["observed_json"]["psi"] > 0.2
    assert d3["observed_json"]["lo"] == 0.0 and d3["observed_json"]["hi"] == 99.0
    assert d3["observed_json"]["baseline_counts"] == [10] * 10
    assert sum(d3["observed_json"]["counts"]) == 100
    assert d3["message"].startswith("Distribution drift detected")
    incidents = owner.get("/api/v1/incidents", params={"state": "OPEN"}).json()["items"]
    assert len(incidents) == 1 and incidents[0]["check_key"] == "amount-distribution"
    assert incidents[0]["current_run_id"] == run3_id
    assert owner.get(f"/api/v1/assets/{asset['id']}").json()["health_status"] == "CRITICAL"
    baselines = owner.get(f"/api/v1/assets/{asset['id']}/baselines").json()["items"]
    hist_baseline = next(b for b in baselines if b["metric_key"] == "histogram:amount")
    assert hist_baseline["strategy"] == "distribution_drift"
    assert hist_baseline["snapshot_json"]["psi"] > 0.2

    # Run 4: data restored -> distribution matches baseline again, incident auto-resolves.
    write_uniform()
    _, r4 = run_contract()
    d4 = r4["amount-distribution"]
    assert d4["status"] == "PASSED" and d4["observed_json"]["is_drift"] is False
    assert d4["observed_json"]["psi"] < 0.01
    incident = owner.get(f"/api/v1/incidents/{incidents[0]['id']}").json()["incident"]
    assert incident["state"] == "RESOLVED" and "Auto-resolved" in (
        incident["resolution_note"] or ""
    )
    assert owner.get(f"/api/v1/assets/{asset['id']}").json()["health_status"] == "HEALTHY"
