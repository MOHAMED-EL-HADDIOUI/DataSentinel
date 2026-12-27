from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from tests.integration.conftest import discover_and_run, register_file_source
from tests.integration.helpers import ApiClient, WorkerHarness

pytestmark = pytest.mark.integration

INITIAL_CSV = (
    "id,created_at,label\n"
    "1,2026-12-19T10:00:00,alpha\n"
    "2,2026-12-19T11:00:00,beta\n"
    "3,2026-12-19T12:00:00,gamma\n"
)


def _profile_run(api: ApiClient, worker: WorkerHarness, asset_id: str, body: dict) -> dict:
    resp = api.post(f"/api/v1/assets/{asset_id}/profile-runs", json=body)
    assert resp.status_code == 202, resp.text
    worker.drain()
    run = api.get(f"/api/v1/runs/{resp.json()['run_id']}").json()
    assert run["status"] == "SUCCEEDED", run
    latest = api.get(f"/api/v1/assets/{asset_id}/profile").json()["latest"]
    assert latest is not None
    return latest


def test_incremental_profiling_end_to_end(
    owner: ApiClient, worker: WorkerHarness, files_root: Path
) -> None:
    d = files_root / f"inc-{uuid.uuid4().hex[:8]}"
    d.mkdir(parents=True)
    csv_path = d / "events.csv"
    csv_path.write_text(INITIAL_CSV)
    source = register_file_source(owner, name="files", path=str(d))
    discover_and_run(owner, worker, source["id"])
    asset = next(
        a
        for a in owner.get("/api/v1/assets").json()["items"]
        if a["qualified_name"] == "events.csv"
    )

    # Validation: column required, must exist, must be numeric/temporal.
    missing = owner.post(
        f"/api/v1/assets/{asset['id']}/profile-runs", json={"strategy": "INCREMENTAL"}
    )
    assert missing.status_code == 422
    bogus = owner.post(
        f"/api/v1/assets/{asset['id']}/profile-runs",
        json={"strategy": "INCREMENTAL", "incremental_column": "nope"},
    )
    assert bogus.status_code == 422
    textual = owner.post(
        f"/api/v1/assets/{asset['id']}/profile-runs",
        json={"strategy": "INCREMENTAL", "incremental_column": "label"},
    )
    assert textual.status_code == 422

    first = _profile_run(
        owner,
        worker,
        asset["id"],
        {"strategy": "INCREMENTAL", "incremental_column": "created_at"},
    )
    assert first["strategy"] == "INCREMENTAL"
    assert first["row_count"] == 3
    first_table = first["profile_json"]
    assert first_table["incremental_column"] == "created_at"
    assert first_table["incremental_watermark"].startswith("2026-12-19T12:00:00")

    with csv_path.open("a") as handle:
        handle.write("4,2026-12-19T13:00:00,delta\n")
        handle.write("5,2026-12-19T14:00:00,epsilon\n")

    second = _profile_run(
        owner,
        worker,
        asset["id"],
        {"strategy": "INCREMENTAL", "incremental_column": "created_at"},
    )
    assert second["row_count"] == 2  # worker injected the watermark from run 1
    second_table = second["profile_json"]
    assert second_table["incremental_watermark"].startswith("2026-12-19T14:00:00")
    assert any("Incremental profile" in note for note in second_table["notes"])

    third = _profile_run(
        owner,
        worker,
        asset["id"],
        {"strategy": "INCREMENTAL", "incremental_column": "created_at"},
    )
    assert third["row_count"] == 0
    assert third["profile_json"]["incremental_watermark"].startswith("2026-12-19T14:00:00")

    # FULL still covers the whole table.
    full = _profile_run(owner, worker, asset["id"], {"strategy": "FULL"})
    assert full["strategy"] == "FULL" and full["row_count"] == 5
