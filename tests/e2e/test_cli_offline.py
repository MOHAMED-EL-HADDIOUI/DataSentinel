from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CLI = [sys.executable, "-m", "datasentinel"]

pytestmark = pytest.mark.e2e


def _run(*args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run([*CLI, *args], cwd=str(cwd), capture_output=True, text=True, timeout=60)


def test_contract_validate_offline_exit_codes(tmp_path: Path) -> None:
    ok = _run("contract", "validate", "examples/contracts/orders.yml", "--json")
    assert ok.returncode == 0, ok.stderr
    payload = json.loads(ok.stdout)
    assert payload["valid"] is True and payload["errors"] == []
    assert len(payload["spec"]["checks"]) == 12

    bad_file = tmp_path / "bad.yml"
    bad_file.write_text(
        "version: 1\nasset: {source: files, name: orders.csv}\nchecks:\n  - id: xx\n    type: not_null\n    column: a\n    severity: blocker\n"
    )
    bad = _run("contract", "validate", str(bad_file), "--json")
    assert bad.returncode == 1
    data = json.loads(bad.stdout)
    assert data["valid"] is False
    assert data["errors"][0]["path"] == "checks[0].severity"
    assert data["errors"][0]["line"] == 7
    human = _run("contract", "validate", str(bad_file))
    assert human.returncode == 1 and "INVALID" in human.stdout and "line 7" in human.stdout


def test_offline_check_passes_and_fails_with_exit_codes(tmp_path: Path) -> None:
    clean_dir = tmp_path / "clean"
    clean_dir.mkdir()
    (clean_dir / "orders.csv").write_text(
        "order_id,status,amount\n1,paid,10.5\n2,pending,20.0\n3,paid,5.0\n"
    )
    contract = tmp_path / "contract.yml"
    contract.write_text(
        "version: 1\n"
        "asset: {source: files, name: orders.csv}\n"
        "checks:\n"
        "  - {id: id-not-null, type: not_null, column: order_id, severity: critical}\n"
        "  - {id: id-unique, type: unique, columns: [order_id], severity: critical}\n"
        "  - {id: status-valid, type: accepted_values, column: status, values: [paid, pending]}\n"
        "  - {id: amount-positive, type: min_value, column: amount, min: 0}\n"
        "  - id: volume-anomaly\n"
        "    type: row_count_anomaly\n"
        "    baseline: {min_history: 4, lookback_runs: 10, sensitivity: 3.5}\n"
    )
    ok = _run(
        "check",
        str(contract),
        "--offline",
        "--source-type",
        "csv",
        "--source-path",
        str(clean_dir / "orders.csv"),
        "--json",
    )
    assert ok.returncode == 0, ok.stdout + ok.stderr
    report = json.loads(ok.stdout)
    assert report["mode"] == "offline" and report["ok"] is True
    assert report["summary"]["passed"] == 4 and report["summary"]["failed"] == 0
    assert report["summary"]["skipped"] == 1  # anomaly checks need server-side history
    statuses = {r["check_key"]: r["status"] for r in report["results"]}
    assert statuses["volume-anomaly"] == "SKIPPED"
    assert "DataSentinel server" in next(
        r["message"] for r in report["results"] if r["check_key"] == "volume-anomaly"
    )

    # Dirty data -> failing checks -> exit code 1.
    dirty_dir = tmp_path / "dirty"
    dirty_dir.mkdir()
    (dirty_dir / "orders.csv").write_text(
        "order_id,status,amount\n1,paid,10.5\n1,refunded,-3.0\n,paid,2.0\n"
    )
    bad = _run(
        "check",
        str(contract),
        "--offline",
        "--source-type",
        "csv",
        "--source-path",
        str(dirty_dir / "orders.csv"),
        "--json",
    )
    assert bad.returncode == 1
    data = json.loads(bad.stdout)
    assert data["ok"] is False
    assert data["summary"]["failed"] == 4
    failed = {r["check_key"] for r in data["results"] if r["status"] == "FAILED"}
    assert failed == {"id-not-null", "id-unique", "status-valid", "amount-positive"}

    # Usage / configuration errors -> exit code 2.
    usage = _run("check", str(contract), "--offline", "--source-type", "csv")
    assert usage.returncode == 2
    bad_type = _run(
        "check",
        str(contract),
        "--offline",
        "--source-type",
        "mysql",
        "--source-path",
        str(clean_dir / "orders.csv"),
    )
    assert bad_type.returncode == 2
    # Missing source path -> infrastructure/connection error code 3 (nothing to scan).
    missing = _run(
        "check",
        str(contract),
        "--offline",
        "--source-type",
        "csv",
        "--source-path",
        str(tmp_path / "nope.csv"),
    )
    assert missing.returncode == 3
    assert "error:" in missing.stderr


def test_offline_check_parquet_and_duckdb() -> None:
    parquet_contract = ROOT / "examples" / "contracts" / "events.yml"
    res = _run(
        "check",
        str(parquet_contract),
        "--offline",
        "--source-type",
        "parquet",
        "--source-path",
        str(ROOT / "examples" / "sample-data" / "events.parquet"),
        "--json",
    )
    assert res.returncode == 0, res.stderr + res.stdout
    data = json.loads(res.stdout)
    assert data["summary"]["failed"] == 0 and data["summary"]["passed"] == 6

    duck_contract = ROOT / "examples" / "contracts" / "daily_revenue.yml"
    res2 = _run(
        "check",
        str(duck_contract),
        "--offline",
        "--source-type",
        "duckdb",
        "--source-path",
        str(ROOT / "examples" / "sample-data" / "analytics.duckdb"),
        "--json",
    )
    assert res2.returncode == 0, res2.stderr + res2.stdout
    data2 = json.loads(res2.stdout)
    assert data2["summary"]["passed"] == 6 and data2["summary"]["skipped"] == 1


def test_cli_server_commands_fail_cleanly_without_server(tmp_path: Path) -> None:
    # No config in tmp_path and unreachable server -> exit code 3 (infrastructure) for doctor.
    env_cmd = [*CLI, "--json", "--server", "http://127.0.0.1:1", "doctor"]
    res = subprocess.run(env_cmd, cwd=str(tmp_path), capture_output=True, text=True, timeout=60)
    assert res.returncode == 3
    data = json.loads(res.stdout)
    assert data["ok"] is False
    assert any(c["name"] == "api_ready" and c["ok"] is False for c in data["checks"])
    # Authenticated command without credentials -> configuration error code 2.
    unauth = subprocess.run(
        [*CLI, "--server", "http://127.0.0.1:1", "source", "list"],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert unauth.returncode == 2
    assert "Not authenticated" in unauth.stderr


def test_offline_check_against_sqlite_database(tmp_path: Path) -> None:
    import sqlite3

    db = tmp_path / "orders.db"
    conn = sqlite3.connect(db)
    try:
        conn.execute(
            "CREATE TABLE orders ("
            "order_id INTEGER NOT NULL, status TEXT, amount REAL, created_on TEXT)"
        )
        conn.executemany(
            "INSERT INTO orders VALUES (?, ?, ?, ?)",
            [(1, "paid", 10.5, "2026-01-02"), (2, "pending", 20.0, "2026-02-03")],
        )
        conn.commit()
    finally:
        conn.close()
    contract = tmp_path / "orders.yml"
    contract.write_text(
        "version: 1\n"
        "asset: {source: sqlite, name: orders}\n"
        "checks:\n"
        "  - {id: id-not-null, type: not_null, column: order_id, severity: critical}\n"
        "  - {id: status-valid, type: accepted_values, column: status, values: [paid, pending]}\n"
        "  - {id: amount-positive, type: min_value, column: amount, min: 0}\n"
        "  - {id: created-date, type: date_parseable, column: created_on, target: date}\n"
    )
    ok = _run(
        "check",
        str(contract),
        "--offline",
        "--source-type",
        "sqlite",
        "--source-path",
        str(db),
        "--json",
    )
    assert ok.returncode == 0, ok.stdout + ok.stderr
    report = json.loads(ok.stdout)
    assert report["source_type"] == "sqlite"
    assert report["summary"]["passed"] == 4 and report["ok"] is True
