from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from datasentinel.cli import app
from datasentinel.offline import run_offline_checks

pytestmark = pytest.mark.unit

CONTRACT = """\
version: 1
asset: {source: sqlite, name: orders}
checks:
  - {id: id-not-null, type: not_null, column: order_id, severity: critical}
  - {id: id-unique, type: unique, columns: [order_id], severity: critical}
  - {id: status-valid, type: accepted_values, column: status, values: [paid, pending]}
  - {id: amount-positive, type: min_value, column: amount, min: 0}
  - {id: created-date, type: date_parseable, column: created_on, target: date}
"""


def _write_sqlite(path: Path, rows: list[tuple[int, str, float, str]]) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "CREATE TABLE orders ("
            "order_id INTEGER NOT NULL, status TEXT, amount REAL, created_on TEXT)"
        )
        conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)", rows)
        conn.commit()
    finally:
        conn.close()


def test_offline_checks_run_against_sqlite(tmp_path: Path) -> None:
    clean = tmp_path / "clean.db"
    _write_sqlite(
        clean,
        [(1, "paid", 10.5, "2026-01-02"), (2, "pending", 20.0, "2026-02-03")],
    )
    report = run_offline_checks(CONTRACT, source_type="sqlite", source_path=str(clean))
    assert report["ok"] is True
    assert report["summary"]["passed"] == 5
    assert report["summary"]["failed"] == 0

    dirty = tmp_path / "dirty.db"
    _write_sqlite(
        dirty,
        [(1, "paid", 10.5, "2026-01-02"), (1, "unknown", -5.0, "not-a-date")],
    )
    failed = run_offline_checks(CONTRACT, source_type="sqlite", source_path=str(dirty))
    assert failed["ok"] is False
    statuses = {r["check_key"]: r["status"] for r in failed["results"]}
    assert statuses["id-unique"] == "FAILED"
    assert statuses["status-valid"] == "FAILED"
    assert statuses["amount-positive"] == "FAILED"
    assert statuses["created-date"] == "FAILED"


def test_offline_checks_reject_unsupported_source_type(tmp_path: Path) -> None:
    db = tmp_path / "empty.db"
    _write_sqlite(db, [])
    with pytest.raises(ValueError, match="sqlite"):
        run_offline_checks(CONTRACT, source_type="mysql", source_path=str(db))


class _FakeSources:
    def __init__(self) -> None:
        self.created: list[tuple[Any, ...]] = []

    def create(
        self,
        name: str,
        source_type: str,
        config_safe: dict[str, Any] | None = None,
        secret: dict[str, Any] | None = None,
    ) -> SimpleNamespace:
        self.created.append((name, source_type, config_safe, secret))
        return SimpleNamespace(
            id="src-1",
            name=name,
            type=source_type,
            status="UNTESTED",
            model_dump=lambda mode=None: {
                "id": "src-1",
                "name": name,
                "type": source_type,
                "status": "UNTESTED",
            },
        )


class _FakeAssets:
    def __init__(self) -> None:
        self.profile_calls: list[tuple[str, dict[str, Any]]] = []

    def find_by_name(self, qualified_name: str, source_name: str | None = None) -> Any:
        self.qualified_name = qualified_name
        self.source_name = source_name
        return SimpleNamespace(id="asset-1", qualified_name=qualified_name)

    def start_profile_run(self, asset_id: str, **options: Any) -> SimpleNamespace:
        self.profile_calls.append((asset_id, options))
        return SimpleNamespace(
            run_id="run-1",
            status="QUEUED",
            model_dump=lambda mode=None: {"run_id": "run-1", "status": "QUEUED"},
        )


class _FakeClient:
    def __init__(self) -> None:
        self.sources = _FakeSources()
        self.assets = _FakeAssets()

    def __enter__(self) -> _FakeClient:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def _invoke(
    monkeypatch: pytest.MonkeyPatch, args: list[str], env: dict[str, str] | None = None
) -> Any:
    from datasentinel import cli

    fake = _FakeClient()
    monkeypatch.setattr(cli, "_client", lambda ctx: fake)
    result = CliRunner().invoke(app, args, env=env)
    return result, fake


def test_cli_source_add_s3_reads_secrets_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    result, fake = _invoke(
        monkeypatch,
        [
            "--json",
            "source",
            "add",
            "lake",
            "--type",
            "s3",
            "--bucket",
            "analytics-lake",
            "--prefix",
            "curated/orders/",
            "--region",
            "eu-west-1",
            "--endpoint-url",
            "https://s3.example.com",
            "--access-key-id-env",
            "DS_TEST_KEY_ID",
            "--secret-access-key-env",
            "DS_TEST_SECRET",
            "--session-token-env",
            "DS_TEST_TOKEN",
        ],
        env={
            "DS_TEST_KEY_ID": "test-access-key",
            "DS_TEST_SECRET": "test-secret-value",
            "DS_TEST_TOKEN": "test-session-token",
        },
    )
    assert result.exit_code == 0, result.output
    assert len(fake.sources.created) == 1
    name, source_type, config_safe, secret = fake.sources.created[0]
    assert (name, source_type) == ("lake", "s3")
    assert config_safe == {
        "bucket": "analytics-lake",
        "prefix": "curated/orders/",
        "region": "eu-west-1",
        "endpoint_url": "https://s3.example.com",
    }
    assert secret == {
        "access_key_id": "test-access-key",
        "secret_access_key": "test-secret-value",
        "session_token": "test-session-token",
    }
    payload = json.loads(result.output)
    assert "test-secret-value" not in json.dumps(payload)
    assert "test-access-key" not in json.dumps(payload)


def test_cli_source_add_mysql_uses_3306_and_ssl_ca(monkeypatch: pytest.MonkeyPatch) -> None:
    result, fake = _invoke(
        monkeypatch,
        [
            "--json",
            "source",
            "add",
            "mysql-db",
            "--type",
            "mysql",
            "--host",
            "mysql.internal",
            "--database",
            "analytics",
            "--user",
            "reader",
            "--sslmode",
            "verify-ca",
            "--ssl-ca",
            "/etc/ssl/certs/mysql-ca.pem",
            "--password-env",
            "DS_MYSQL_PW",
        ],
        env={"DS_MYSQL_PW": "mysql-pw"},
    )
    assert result.exit_code == 0, result.output
    name, source_type, config_safe, secret = fake.sources.created[0]
    assert (name, source_type) == ("mysql-db", "mysql")
    assert config_safe == {
        "host": "mysql.internal",
        "port": 3306,
        "database": "analytics",
        "user": "reader",
        "sslmode": "verify-ca",
        "ssl_ca": "/etc/ssl/certs/mysql-ca.pem",
    }
    assert secret == {"password": "mysql-pw"}
    assert "mysql-pw" not in result.output

    missing = CliRunner().invoke(app, ["source", "add", "mysql-db", "--type", "mysql"])
    assert missing.exit_code == 2
    bad_ca = CliRunner().invoke(
        app,
        [
            "source",
            "add",
            "pg",
            "--type",
            "postgres",
            "--host",
            "h",
            "--database",
            "d",
            "--user",
            "u",
            "--ssl-ca",
            "/tmp/ca.pem",
        ],
    )
    assert bad_ca.exit_code == 2 and "--ssl-ca is only supported for mysql" in bad_ca.output


def test_cli_source_add_sqlite_and_argument_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    result, fake = _invoke(
        monkeypatch,
        ["source", "add", "app-db", "--type", "sqlite", "--path", "examples/app.db"],
    )
    assert result.exit_code == 0, result.output
    assert fake.sources.created[0] == (
        "app-db",
        "sqlite",
        {"path": "examples/app.db"},
        None,
    )

    missing_path = CliRunner().invoke(app, ["source", "add", "app-db", "--type", "sqlite"])
    assert missing_path.exit_code == 2 and "require --path" in missing_path.output

    paired = CliRunner().invoke(
        app,
        [
            "source",
            "add",
            "lake",
            "--type",
            "s3",
            "--bucket",
            "b",
            "--access-key-id-env",
            "ONLY_ONE",
        ],
    )
    assert paired.exit_code == 2

    unset_env = CliRunner().invoke(
        app,
        [
            "source",
            "add",
            "lake",
            "--type",
            "s3",
            "--bucket",
            "b",
            "--access-key-id-env",
            "DS_MISSING_KEY",
            "--secret-access-key-env",
            "DS_MISSING_SECRET",
        ],
    )
    assert unset_env.exit_code == 2 and "DS_MISSING_KEY" in unset_env.output

    unsupported = CliRunner().invoke(app, ["source", "add", "x", "--type", "oracle"])
    assert unsupported.exit_code == 2 and "Unsupported --type" in unsupported.output


def test_cli_profile_passes_incremental_and_column_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, fake = _invoke(
        monkeypatch,
        [
            "profile",
            "orders",
            "--source",
            "files",
            "--strategy",
            "INCREMENTAL",
            "--incremental-column",
            "updated_at",
            "--excluded-column",
            "raw_payload",
            "--excluded-column",
            "debug_blob",
            "--include-top-values",
            "--top-values-limit",
            "9",
            "--no-wait",
        ],
    )
    assert result.exit_code == 0, result.output
    asset_id, options = fake.assets.profile_calls[0]
    assert asset_id == "asset-1"
    assert options == {
        "strategy": "INCREMENTAL",
        "sample_percent": 10.0,
        "timeout_seconds": 60.0,
        "include_top_values": True,
        "top_values_limit": 9,
        "excluded_columns": ["raw_payload", "debug_blob"],
        "incremental_column": "updated_at",
    }
    assert "Profile queued: run run-1" in result.output
