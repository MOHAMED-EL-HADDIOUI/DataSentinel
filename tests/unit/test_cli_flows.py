from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from datasentinel import cli
from datasentinel.errors import APIConnectionError, APIError, DataSentinelError
from datasentinel.models import (
    Asset,
    ChannelTestResult,
    CheckResult,
    ConnectionTest,
    Contract,
    ContractVersion,
    DeadLetterEvent,
    DeadLetterReplay,
    Incident,
    NotificationChannel,
    NotificationDelivery,
    Page,
    Run,
    RunAccepted,
    Source,
)

pytestmark = pytest.mark.unit

SOURCE = Source(id="s1", name="files", type="csv", status="OK")
ASSET = Asset(id="a1", data_source_id="s1", qualified_name="orders.csv", asset_type="file")
VERSION = ContractVersion(id="v1", contract_id="c1", version=1, spec_json={})
CONTRACT = Contract(
    id="c1",
    asset_id="a1",
    name="orders",
    status="ACTIVE",
    current_version=1,
    current=VERSION,
)
ACCEPTED = RunAccepted(run_id="r1", status="QUEUED")
RUN_OK = Run(
    id="r1",
    kind="VALIDATION",
    trigger_type="MANUAL",
    status="SUCCEEDED",
    attempt_count=1,
    max_attempts=3,
    summary_json={"passed": 2, "failed": 0, "errors": 0},
)
RESULT = CheckResult(
    id="cr1",
    run_id="r1",
    check_key="not_null",
    rule_type="not_null",
    severity="critical",
    status="PASSED",
)
INCIDENT = Incident(
    id="i1",
    asset_id="a1",
    check_key="not_null",
    title="Orders nulls",
    severity="critical",
    state="OPEN",
)
CHANNEL = NotificationChannel(
    id="ch1",
    name="ops-webhook",
    type="WEBHOOK",
    config_safe_json={"url": "http://127.0.0.1:9/hook"},
    enabled=True,
    version=1,
    created_at="2026-12-21T10:00:00Z",
    updated_at="2026-12-21T10:00:00Z",
)
DELIVERY = NotificationDelivery(
    id="d1",
    incident_id="i1",
    channel_id="ch1",
    event_type="OPENED",
    status="FAILED",
    attempt_count=3,
    last_error="HTTP 500",
    created_at="2026-12-21T10:00:00Z",
    sent_at=None,
)
DEAD_LETTER = DeadLetterEvent(
    id="ev1",
    event_type="run.requested",
    aggregate_id="r1",
    attempts=10,
    last_error="ValueError",
    created_at="2026-12-21T10:00:00Z",
    dead_lettered_at="2026-12-21T10:01:00Z",
)


class FakeAuth:
    def __init__(self, owner: FakeClient) -> None:
        self.owner = owner

    def login_with_password(self, email: str, password: str, org: str | None) -> dict[str, Any]:
        return self.owner.login_payload

    def me(self) -> dict[str, Any]:
        if self.owner.error is not None:
            raise self.owner.error
        return self.owner.me_payload


class FakeSources:
    def __init__(self, owner: FakeClient) -> None:
        self.owner = owner
        self.created: list[tuple[str, str, dict[str, Any] | None, dict[str, Any] | None]] = []

    def list(self, limit: int = 50, cursor: str | None = None) -> Page[Source]:
        return Page[Source](items=[SOURCE])

    def create(
        self,
        name: str,
        source_type: str,
        config_safe: dict[str, Any] | None = None,
        secret: dict[str, Any] | None = None,
    ) -> Source:
        self.created.append((name, source_type, config_safe, secret))
        return Source(id="s2", name=name, type=source_type, status="UNTESTED")

    def get(self, source_id: str) -> Source:
        if source_id == SOURCE.id:
            return SOURCE
        raise APIError(404, "not_found", "Source not found")

    def test(self, source_id: str) -> ConnectionTest:
        return ConnectionTest(
            ok=self.owner.connection_ok,
            message="Connected" if self.owner.connection_ok else "Refused",
            latency_ms=4,
        )

    def discover(self, source_id: str) -> RunAccepted:
        return ACCEPTED


class FakeAssets:
    def __init__(self, owner: FakeClient) -> None:
        self.owner = owner
        self.metadata_calls: list[tuple[str, dict[str, Any]]] = []

    def list(self, **params: Any) -> Page[Asset]:
        return Page[Asset](items=[ASSET])

    def get(self, asset_id: str) -> Asset:
        return ASSET

    def find_by_name(self, qualified_name: str, source_name: str | None = None) -> Asset | None:
        if qualified_name == "missing.csv":
            return None
        return ASSET

    def update_metadata(self, asset_id: str, **fields: Any) -> Asset:
        self.metadata_calls.append((asset_id, dict(fields)))
        changes = dict(fields)
        return ASSET.model_copy(update=changes)

    def latest_profile(self, asset_id: str) -> dict[str, Any] | None:
        return {
            "profile_json": {
                "row_count": 2,
                "column_count": 1,
                "columns": [
                    {
                        "name": "id",
                        "data_type": "INT",
                        "null_percentage": 0.0,
                        "distinct_count": 2,
                    }
                ],
            },
            "strategy": "FULL",
            "is_exact": True,
            "duration_ms": 5,
        }

    def start_profile_run(self, asset_id: str, **options: Any) -> RunAccepted:
        return ACCEPTED


class FakeRuns:
    def __init__(self, owner: FakeClient) -> None:
        self.owner = owner

    def get(self, run_id: str) -> Run:
        if self.owner.run is None:
            raise APIError(404, "not_found", "Run not found")
        return self.owner.run

    def wait(self, run_id: str, timeout: float = 120.0, **kwargs: Any) -> Run:
        assert timeout > 0
        return self.owner.run or RUN_OK

    def results(self, run_id: str) -> list[CheckResult]:
        return [RESULT]


class FakeContracts:
    def __init__(self, owner: FakeClient) -> None:
        self.owner = owner

    def start_run(self, contract_id: str) -> RunAccepted:
        return self.owner.accepted or ACCEPTED


class FakeIncidents:
    def __init__(self, owner: FakeClient) -> None:
        self.owner = owner

    def list(self, **params: Any) -> Page[Incident]:
        return Page[Incident](items=[INCIDENT])

    def acknowledge(self, incident_id: str, note: str | None = None) -> Incident:
        return INCIDENT.model_copy(update={"state": "ACKNOWLEDGED"})

    def resolve(self, incident_id: str, note: str) -> Incident:
        return INCIDENT.model_copy(update={"state": "RESOLVED"})


class FakeNotifications:
    def __init__(self, owner: FakeClient) -> None:
        self.owner = owner
        self.created: list[tuple[str, str, dict[str, Any] | None, dict[str, Any] | None]] = []
        self.updates: list[tuple[str, dict[str, Any]]] = []
        self.deleted: list[str] = []
        self.channel = CHANNEL

    def list(self, limit: int = 50, cursor: str | None = None) -> Page[NotificationChannel]:
        return Page[NotificationChannel](items=[self.channel])

    def get(self, channel_id: str) -> NotificationChannel:
        if channel_id == self.channel.id:
            return self.channel
        raise APIError(404, "not_found", "Notification channel not found")

    def create(
        self,
        name: str,
        channel_type: str,
        config: dict[str, Any] | None = None,
        secret: dict[str, Any] | None = None,
    ) -> NotificationChannel:
        self.created.append((name, channel_type, config, secret))
        return self.channel.model_copy(
            update={
                "name": name,
                "type": channel_type,
                "config_safe_json": config or {},
            }
        )

    def update(self, channel_id: str, **fields: Any) -> NotificationChannel:
        self.updates.append((channel_id, dict(fields)))
        return self.channel.model_copy(update=fields)

    def test(self, channel_id: str) -> ChannelTestResult:
        return ChannelTestResult(
            ok=self.owner.connection_ok,
            status_code=200 if self.owner.connection_ok else 500,
            message="Delivered" if self.owner.connection_ok else "Failed",
        )

    def delete(self, channel_id: str) -> None:
        self.deleted.append(channel_id)

    def deliveries(self, limit: int = 50) -> list[NotificationDelivery]:
        return [DELIVERY]

    def retry_delivery(self, delivery_id: str) -> NotificationDelivery:
        self.owner.retried_deliveries.append(delivery_id)
        return DELIVERY.model_copy(
            update={"status": "PENDING", "attempt_count": 0, "last_error": None}
        )


class FakeOperations:
    def __init__(self, owner: FakeClient) -> None:
        self.owner = owner
        self.replayed: list[str] = []

    def dead_letters(self, limit: int = 50, cursor: str | None = None) -> Page[DeadLetterEvent]:
        return Page[DeadLetterEvent](items=[DEAD_LETTER])

    def replay_dead_letter(self, event_id: str) -> DeadLetterReplay:
        self.replayed.append(event_id)
        return DeadLetterReplay(id=event_id, replayed=True)


class FakeLineage:
    def __init__(self, owner: FakeClient) -> None:
        self.owner = owner

    def get(self, asset_id: str) -> dict[str, Any]:
        return {
            "nodes": [
                {
                    "direction": "upstream",
                    "depth": 1,
                    "node_type": "asset",
                    "namespace": "csv://files",
                    "name": "raw.csv",
                }
            ]
        }


class FakeClient:
    def __init__(self) -> None:
        self.login_payload = {
            "user": {"id": "u1", "email": "a@example.com", "display_name": "A"},
            "organization": {"id": "o1", "name": "Org", "slug": "org"},
            "role": "OWNER",
            "csrf_token": "csrf-1",
        }
        self.me_payload = {
            "email": "a@example.com",
            "display_name": "Alice",
            "role": "OWNER",
            "organization": {"name": "Org"},
            "auth_type": "session",
        }
        self.connection_ok = True
        self.run: Run | None = RUN_OK
        self.accepted: RunAccepted | None = None
        self.error: Exception | None = None
        self.auth = FakeAuth(self)
        self.sources = FakeSources(self)
        self.assets = FakeAssets(self)
        self.runs = FakeRuns(self)
        self.contracts = FakeContracts(self)
        self.incidents = FakeIncidents(self)
        self.notifications = FakeNotifications(self)
        self.operations = FakeOperations(self)
        self.lineage = FakeLineage(self)
        self.retried_deliveries: list[str] = []
        self.health_payload: dict[str, Any] = {"status": "ready"}

    def health(self) -> dict[str, Any]:
        if self.error is not None:
            raise self.error
        return self.health_payload

    def close(self) -> None:
        return None

    def __enter__(self) -> FakeClient:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def _run(
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
    *,
    fake: FakeClient | None = None,
    env: dict[str, str] | None = None,
) -> tuple[Any, FakeClient]:
    active = fake or FakeClient()
    monkeypatch.setattr(cli, "_client", lambda ctx, **kwargs: active)
    if "--json" in args and args[0] != "--json":
        args = ["--json", *[a for a in args if a != "--json"]]
    result = CliRunner().invoke(cli.app, args, env=env)
    return result, active


def test_cli_auth_flows_init_login_whoami_doctor(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    captured: list[dict[str, Any]] = []

    class LoginClient(FakeClient):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__()
            captured.append({"args": args, "kwargs": kwargs})
            self._cookies = {"ds_session": "abc"}
            self._csrf = "csrf-9"

        def session_state(self) -> dict[str, Any]:
            return {"cookies": self._cookies, "csrf_token": self._csrf}

        @property
        def client_auth(self) -> Any:
            return self

    login_client = LoginClient()

    class LoginAuth:
        def login(self, email: str, password: str, org: str | None = None) -> dict[str, Any]:
            assert org == "org"
            return login_client.login_payload

    login_client.auth = LoginAuth()  # type: ignore[assignment]
    monkeypatch.setattr(cli, "DataSentinelClient", lambda *a, **k: login_client)

    login = CliRunner().invoke(
        cli.app,
        ["--json", "login", "--email", "a@example.com", "--password", "pw", "--org", "org"],
    )
    assert login.exit_code == 0, login.output
    payload = json.loads(login.output)
    assert payload["role"] == "OWNER"
    config_path = tmp_path / ".datasentinel.json"
    config = json.loads(config_path.read_text())
    assert config["cookies"] == {"ds_session": "abc"}
    assert config["csrf_token"] == "csrf-9"
    assert stat.S_IMODE(config_path.stat().st_mode) == 0o600

    init = CliRunner().invoke(
        cli.app,
        [
            "--json",
            "init",
            "--server",
            "http://api.test",
            "--api-key",
            "ds_key_123",
            "--no-verify",
        ],
    )
    assert init.exit_code == 0, init.output
    assert json.loads(init.output)["authenticated"] is True
    rewritten = json.loads(config_path.read_text())
    assert rewritten["server"] == "http://api.test"
    assert rewritten["api_key"] == "ds_key_123"
    assert "cookies" not in rewritten

    # Verified init calls health and me via the injected client.
    monkeypatch.setattr(cli, "DataSentinelClient", lambda *a, **k: FakeClient())
    verified = CliRunner().invoke(
        cli.app, ["init", "--server", "http://api.test", "--api-key", "ds_key_123"]
    )
    assert verified.exit_code == 0

    whoami, _ = _run(monkeypatch, ["whoami"])
    assert whoami.exit_code == 0
    assert "Alice <a@example.com> role=OWNER org=Org (session)" in whoami.output

    # Doctor with configured API key reports all checks ok.
    doctor, _ = _run(monkeypatch, ["doctor", "--json"])
    assert doctor.exit_code == 0, doctor.output
    data = json.loads(doctor.output)
    assert data["ok"] is True
    assert {c["name"] for c in data["checks"]} == {"config_file", "api_ready", "auth"}

    # Doctor without credentials flags auth as failed (exit 3).
    config_path.unlink()
    unauth = CliRunner().invoke(cli.app, ["doctor"])
    assert unauth.exit_code == 3 and "[FAIL] auth" in unauth.output

    # Doctor catches API connection failures into a failed check.
    failing = FakeClient()
    failing.error = APIConnectionError("connection refused")
    fail_doc, _ = _run(monkeypatch, ["doctor", "--json"], fake=failing)
    assert fail_doc.exit_code == 3
    assert {c["name"] for c in json.loads(fail_doc.output)["checks"]} == {
        "config_file",
        "api_ready",
    }


def test_cli_sources_assets_profile_and_discover(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    result, _ = _run(monkeypatch, ["source", "list", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.output)["items"][0]["id"] == "s1"

    tested, _ = _run(monkeypatch, ["source", "test", "files", "--json"])
    assert tested.exit_code == 0 and json.loads(tested.output)["ok"] is True

    bad_fake = FakeClient()
    bad_fake.connection_ok = False
    failed_test, _ = _run(monkeypatch, ["source", "test", "files"], fake=bad_fake)
    assert failed_test.exit_code == 3 and "FAILED: Refused" in failed_test.output

    queued, _ = _run(monkeypatch, ["discover", "files", "--no-wait", "--json"])
    assert queued.exit_code == 0 and json.loads(queued.output)["run_id"] == "r1"
    discovered, _ = _run(monkeypatch, ["discover", "files", "--json"])
    assert (
        discovered.exit_code == 0 and json.loads(discovered.output)["run"]["status"] == "SUCCEEDED"
    )

    failed_discover = FakeClient()
    failed_discover.run = RUN_OK.model_copy(update={"status": "FAILED"})
    discover_fail, _ = _run(monkeypatch, ["discover", "files"], fake=failed_discover)
    assert discover_fail.exit_code == 3

    assets, _ = _run(monkeypatch, ["assets", "list", "--json"])
    assert assets.exit_code == 0 and json.loads(assets.output)["items"][0]["id"] == "a1"

    profiled, _ = _run(
        monkeypatch,
        [
            "profile",
            "orders.csv",
            "--strategy",
            "SAMPLE",
            "--include-top-values",
            "--wait",
            "--json",
        ],
    )
    assert profiled.exit_code == 0, profiled.output
    prof_data = json.loads(profiled.output)
    assert prof_data["latest"]["strategy"] == "FULL"
    assert prof_data["run"]["id"] == "r1"

    missing_asset = CliRunner().invoke(cli.app, ["profile", "missing.csv"])
    assert missing_asset.exit_code == 2 and "not found" in missing_asset.output

    updated, _ = _run(
        monkeypatch,
        [
            "assets",
            "update",
            "orders.csv",
            "--owner",
            "data-platform",
            "--tags",
            " finance, critical ,",
            "--description",
            "Orders",
            "--json",
        ],
    )
    assert updated.exit_code == 0, updated.output
    update_data = json.loads(updated.output)
    assert update_data["owner"] == "data-platform"
    assert update_data["tags"] == ["finance", "critical"]
    assert update_data["description"] == "Orders"

    partial, partial_fake = _run(
        monkeypatch, ["assets", "update", "orders.csv", "--tags", "finance", "--json"]
    )
    assert partial.exit_code == 0, partial.output
    assert partial_fake.assets.metadata_calls == [("a1", {"tags": ["finance"]})]

    cleared, cleared_fake = _run(
        monkeypatch,
        [
            "assets",
            "update",
            "orders.csv",
            "--clear-owner",
            "--clear-tags",
            "--clear-description",
        ],
    )
    assert cleared.exit_code == 0, cleared.output
    assert cleared_fake.assets.metadata_calls == [
        ("a1", {"owner": None, "tags": [], "description": None})
    ]
    assert "Updated orders.csv" in cleared.output

    conflict = CliRunner().invoke(
        cli.app, ["assets", "update", "orders.csv", "--owner", "x", "--clear-owner"]
    )
    assert conflict.exit_code == 2 and "mutually exclusive" in conflict.output
    no_fields = CliRunner().invoke(cli.app, ["assets", "update", "orders.csv"])
    assert no_fields.exit_code == 2 and "Provide at least one" in no_fields.output
    missing_update, _ = _run(monkeypatch, ["assets", "update", "missing.csv", "--owner", "x"])
    assert missing_update.exit_code == 2 and "not found" in missing_update.output

    failed_profile = FakeClient()
    failed_profile.run = RUN_OK.model_copy(
        update={"status": "FAILED", "error_code": "boom", "error_message": "failed"}
    )
    profile_fail, _ = _run(monkeypatch, ["profile", "orders.csv"], fake=failed_profile)
    assert profile_fail.exit_code == 3


def test_cli_contract_validate_offline_check_and_server_check(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    good = tmp_path / "good.yml"
    good.write_text(
        "version: 1\n"
        "asset: {source: files, name: orders.csv}\n"
        "checks:\n"
        "  - {id: id-not-null, type: not_null, column: id, severity: critical}\n"
    )
    bad = tmp_path / "bad.yml"
    bad.write_text("version: 1\nasset: {source: files, name: x}\nchecks: []\n")

    valid = CliRunner().invoke(cli.app, ["--json", "contract", "validate", str(good)])
    assert valid.exit_code == 0 and json.loads(valid.output)["valid"] is True
    invalid = CliRunner().invoke(cli.app, ["contract", "validate", str(bad)])
    assert invalid.exit_code == 1 and "INVALID" in invalid.output
    invalid_json = CliRunner().invoke(cli.app, ["--json", "contract", "validate", str(bad)])
    assert invalid_json.exit_code == 1 and json.loads(invalid_json.output)["valid"] is False

    csv = tmp_path / "orders.csv"
    csv.write_text("id\n1\n2\n")
    offline = CliRunner().invoke(
        cli.app,
        [
            "--json",
            "check",
            str(good),
            "--offline",
            "--source-type",
            "csv",
            "--source-path",
            str(csv),
        ],
    )
    assert offline.exit_code == 0, offline.output
    report = json.loads(offline.output)
    assert report["mode"] == "offline" and report["summary"]["passed"] == 1

    offline_no_path = CliRunner().invoke(cli.app, ["check", str(good), "--offline"])
    assert offline_no_path.exit_code == 2 and "requires --source-path" in offline_no_path.output
    offline_missing = CliRunner().invoke(
        cli.app,
        [
            "check",
            str(good),
            "--offline",
            "--source-type",
            "csv",
            "--source-path",
            str(tmp_path / "nope.csv"),
        ],
    )
    assert offline_missing.exit_code == 3
    offline_unsupported = CliRunner().invoke(
        cli.app,
        [
            "check",
            str(good),
            "--offline",
            "--source-type",
            "mysql",
            "--source-path",
            str(csv),
        ],
    )
    assert offline_unsupported.exit_code == 2

    from datasentinel import contracts_helpers

    monkeypatch.setattr(
        contracts_helpers,
        "ensure_contract",
        lambda client, text, name: CONTRACT,
    )

    # --no-wait reports the accepted run.
    fake = FakeClient()
    queued, _ = _run(
        monkeypatch, ["check", str(good), "--name", "orders", "--no-wait", "--json"], fake=fake
    )
    assert queued.exit_code == 0 and json.loads(queued.output)["run_id"] == "r1"

    passed, _ = _run(monkeypatch, ["check", str(good), "--name", "orders"], fake=fake)
    assert passed.exit_code == 0 and "Run r1: 2 passed, 0 failed, 0 errors" in passed.output

    failing_run = FakeClient()
    failing_run.run = RUN_OK.model_copy(
        update={"summary_json": {"passed": 1, "failed": 1, "errors": 0}}
    )
    failing, _ = _run(monkeypatch, ["check", str(good), "--name", "orders"], fake=failing_run)
    assert failing.exit_code == 1 and "1 failed" in failing.output

    error_run = FakeClient()
    error_run.run = RUN_OK.model_copy(
        update={
            "status": "FAILED",
            "error_code": "worker_error",
            "error_message": "crashed",
            "summary_json": {},
        }
    )
    crashed, _ = _run(monkeypatch, ["check", str(good), "--name", "orders"], fake=error_run)
    assert crashed.exit_code == 3 and "FAILED (worker_error: crashed)" in crashed.output

    disabled = CONTRACT.model_copy(update={"status": "DISABLED"})
    monkeypatch.setattr(contracts_helpers, "ensure_contract", lambda client, text, name: disabled)
    disabled_result, _ = _run(monkeypatch, ["check", str(good), "--name", "orders"], fake=fake)
    assert disabled_result.exit_code == 2 and "disabled" in disabled_result.output


def test_cli_runs_incidents_lineage_and_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = FakeClient()
    show, _ = _run(monkeypatch, ["run", "show", "r1", "--json"], fake=fake)
    assert show.exit_code == 0
    data = json.loads(show.output)
    assert data["run"]["id"] == "r1" and data["results"][0]["check_key"] == "not_null"

    show_wait, _ = _run(monkeypatch, ["run", "show", "r1", "--wait"], fake=fake)
    assert show_wait.exit_code == 0 and "Run r1 [VALIDATION] SUCCEEDED" in show_wait.output

    error_fake = FakeClient()
    error_fake.run = RUN_OK.model_copy(
        update={
            "status": "FAILED",
            "error_code": "source_error",
            "error_message": "bad query",
        }
    )
    error_fake_run = FakeClient()
    error_fake_run.runs.get = lambda run_id: error_fake.run  # type: ignore[method-assign]
    show_error, _ = _run(monkeypatch, ["run", "show", "r1"], fake=error_fake_run)
    assert show_error.exit_code == 0 and "error: source_error: bad query" in show_error.output

    missing_run = FakeClient()
    missing_run.run = None
    missing_show, _ = _run(monkeypatch, ["run", "show", "r404"], fake=missing_run)
    assert missing_show.exit_code == 2 and "not_found" in missing_show.output

    incidents, _ = _run(monkeypatch, ["incidents", "list", "--state", "OPEN", "--json"])
    assert incidents.exit_code == 0 and json.loads(incidents.output)["items"][0]["id"] == "i1"
    acked, _ = _run(monkeypatch, ["incidents", "ack", "i1", "--note", "on it", "--json"])
    assert acked.exit_code == 0 and json.loads(acked.output)["state"] == "ACKNOWLEDGED"
    resolved, _ = _run(monkeypatch, ["incidents", "resolve", "i1", "--note", "fixed", "--json"])
    assert resolved.exit_code == 0 and json.loads(resolved.output)["state"] == "RESOLVED"

    lineage, _ = _run(monkeypatch, ["lineage", "a1", "--json"])
    assert lineage.exit_code == 0
    assert json.loads(lineage.output)["nodes"][0]["name"] == "raw.csv"
    empty_lineage = FakeClient()
    empty_lineage.lineage.get = lambda asset_id: {"nodes": []}  # type: ignore[method-assign]
    no_lineage, _ = _run(monkeypatch, ["lineage", "a1"], fake=empty_lineage)
    assert no_lineage.exit_code == 0 and "No lineage recorded" in no_lineage.output

    # _handle_exception mappings through whoami.
    cases = [
        (
            APIError(
                422,
                "validation_error",
                "bad",
                field_errors=[{"field": "x"}],
                request_id="req-1",
            ),
            2,
            "--json",
            "validation_error",
        ),
        (APIError(500, "internal", "boom"), 3, "--json", "internal"),
        (APIError(429, "rate_limited", "slow down"), 3, "--json", "rate_limited"),
        (APIConnectionError("offline"), 3, "--json", "offline"),
        (DataSentinelError("bad config"), 2, "--json", "bad config"),
    ]
    for exc, expected_code, flag, needle in cases:
        failing = FakeClient()
        failing.error = exc
        res, _ = _run(monkeypatch, [flag, "whoami"] if flag else ["whoami"], fake=failing)
        assert res.exit_code == expected_code, (exc, res.output)
        assert needle in res.output
    unexpected = FakeClient()
    unexpected.error = RuntimeError("unexpected")
    crashed, _ = _run(monkeypatch, ["whoami"], fake=unexpected)
    assert crashed.exit_code == 1 and isinstance(crashed.exception, RuntimeError)

    # Missing config JSON surfaces a clean configuration error.
    bad_config_dir = tmp_path / "badcfg"
    bad_config_dir.mkdir()
    (bad_config_dir / ".datasentinel.json").write_text("{not json")
    monkeypatch.chdir(bad_config_dir)
    broken = CliRunner().invoke(cli.app, ["whoami"])
    assert broken.exit_code != 0


def test_cli_notification_channels_and_secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    listing, _ = _run(monkeypatch, ["notifications", "list", "--json"])
    assert listing.exit_code == 0, listing.output
    assert json.loads(listing.output)["items"][0]["id"] == "ch1"
    plain_listing, _ = _run(monkeypatch, ["notifications", "list"])
    assert plain_listing.exit_code == 0 and "ops-webhook" in plain_listing.output
    shown, _ = _run(monkeypatch, ["notifications", "show", "ops-webhook"])
    assert shown.exit_code == 0 and "destination: http://127.0.0.1:9/hook" in shown.output

    added, fake = _run(
        monkeypatch,
        [
            "notifications",
            "add",
            "ops-slack",
            "--type",
            "slack",
            "--url",
            "http://127.0.0.1:9/slack",
            "--secret-env",
            "DS_SLACK_SECRET",
        ],
        env={"DS_SLACK_SECRET": "slack-signing"},
    )
    assert added.exit_code == 0, added.output
    assert fake.notifications.created == [
        (
            "ops-slack",
            "SLACK",
            {"url": "http://127.0.0.1:9/slack"},
            {"signing_secret": "slack-signing"},
        )
    ]

    email_added, email_fake = _run(
        monkeypatch,
        [
            "notifications",
            "add",
            "ops-email",
            "--type",
            "EMAIL",
            "--recipients",
            "ops@example.com, oncall@example.com",
        ],
    )
    assert email_added.exit_code == 0, email_added.output
    assert email_fake.notifications.created[0][2] == {
        "recipients": ["ops@example.com", "oncall@example.com"]
    }
    assert email_fake.notifications.created[0][3] is None

    pd_added, pd_fake = _run(
        monkeypatch,
        [
            "notifications",
            "add",
            "ops-pd",
            "--type",
            "PAGERDUTY",
            "--events-url",
            "http://127.0.0.1:9/pd",
            "--secret-env",
            "DS_PD_KEY",
        ],
        env={"DS_PD_KEY": "routing-123"},
    )
    assert pd_added.exit_code == 0, pd_added.output
    assert pd_fake.notifications.created == [
        (
            "ops-pd",
            "PAGERDUTY",
            {"events_url": "http://127.0.0.1:9/pd"},
            {"routing_key": "routing-123"},
        )
    ]

    updated, update_fake = _run(
        monkeypatch,
        [
            "notifications",
            "update",
            "ops-webhook",
            "--name",
            "renamed",
            "--disable",
            "--url",
            "http://127.0.0.1:9/hook-v2",
            "--secret-env",
            "DS_ROTATE",
        ],
        env={"DS_ROTATE": "rotated"},
    )
    assert updated.exit_code == 0, updated.output
    assert update_fake.notifications.updates == [
        (
            "ch1",
            {
                "expected_version": 1,
                "name": "renamed",
                "enabled": False,
                "config": {"url": "http://127.0.0.1:9/hook-v2"},
                "secret": {"signing_secret": "rotated"},
            },
        )
    ]
    cleared, clear_fake = _run(
        monkeypatch,
        ["notifications", "update", "ops-webhook", "--enable", "--clear-secret"],
    )
    assert cleared.exit_code == 0, cleared.output
    assert clear_fake.notifications.updates[-1] == (
        "ch1",
        {"expected_version": 1, "enabled": True, "secret": None},
    )

    # Type-specific update validation and env errors.
    pd_fake = FakeClient()
    pd_fake.notifications.channel = CHANNEL.model_copy(
        update={"id": "ch2", "name": "pd", "type": "PAGERDUTY", "config_safe_json": {}}
    )
    pd_update, pd_update_fake = _run(
        monkeypatch,
        [
            "notifications",
            "update",
            "pd",
            "--events-url",
            "http://127.0.0.1:9/pd-v2",
            "--secret-env",
            "DS_PD_ROTATE",
        ],
        fake=pd_fake,
        env={"DS_PD_ROTATE": "routing-456"},
    )
    assert pd_update.exit_code == 0, pd_update.output
    assert pd_update_fake.notifications.updates[-1] == (
        "ch2",
        {
            "expected_version": 1,
            "config": {"events_url": "http://127.0.0.1:9/pd-v2"},
            "secret": {"routing_key": "routing-456"},
        },
    )
    pd_clear, _ = _run(
        monkeypatch,
        ["notifications", "update", "pd", "--clear-events-url"],
        fake=pd_fake,
    )
    assert pd_clear.exit_code == 0 and pd_fake.notifications.updates[-1] == (
        "ch2",
        {"expected_version": 1, "config": {}},
    )
    pd_clear_secret, _ = _run(
        monkeypatch,
        ["notifications", "update", "pd", "--clear-secret"],
        fake=pd_fake,
    )
    assert pd_clear_secret.exit_code == 2 and "--clear-secret" in pd_clear_secret.output

    cases: list[tuple[list[str], dict[str, str] | None, str]] = [
        (["notifications", "add", "x", "--type", "slack"], None, "--url"),
        (
            [
                "notifications",
                "add",
                "x",
                "--type",
                "slack",
                "--url",
                "http://x",
                "--secret-env",
                "MISSING_SECRET",
            ],
            None,
            "MISSING_SECRET",
        ),
        (
            [
                "notifications",
                "add",
                "x",
                "--type",
                "WEBHOOK",
                "--url",
                "http://x",
                "--secret-env",
                "EMPTY_SECRET",
            ],
            {"EMPTY_SECRET": "  "},
            "EMPTY_SECRET",
        ),
        (["notifications", "add", "x", "--type", "EMAIL"], None, "--recipients"),
        (
            [
                "notifications",
                "add",
                "x",
                "--type",
                "EMAIL",
                "--recipients",
                "a@b.com",
                "--url",
                "http://x",
            ],
            None,
            "only accept",
        ),
        (["notifications", "add", "x", "--type", "PAGERDUTY"], None, "--secret-env"),
        (["notifications", "add", "x", "--type", "BOGUS"], None, "Unsupported --type"),
        (
            ["notifications", "add", "x", "--type", "EMAIL", "--recipients", " , "],
            None,
            "at least one",
        ),
        (["notifications", "update", "ops-webhook"], None, "Provide at least one"),
        (
            ["notifications", "update", "ops-webhook", "--enable", "--disable"],
            None,
            "mutually exclusive",
        ),
        (
            ["notifications", "update", "ops-webhook", "--secret-env", "A", "--clear-secret"],
            None,
            "mutually exclusive",
        ),
        (
            [
                "notifications",
                "update",
                "ops-webhook",
                "--events-url",
                "http://x",
                "--clear-events-url",
            ],
            None,
            "mutually exclusive",
        ),
        (
            ["notifications", "update", "ops-webhook", "--recipients", "a@b.com"],
            None,
            "EMAIL channels",
        ),
        (["notifications", "update", "ops-webhook", "--events-url", "http://x"], None, "PAGERDUTY"),
        (["notifications", "update", "missing", "--enable"], None, "not found"),
        (["notifications", "show", "missing"], None, "not found"),
    ]
    for args, env, needle in cases:
        res, _ = _run(monkeypatch, args, env=env)
        assert res.exit_code == 2, (args, res.output)
        assert needle in res.output, (args, res.output)

    tested, _ = _run(monkeypatch, ["notifications", "test", "ops-webhook"])
    assert tested.exit_code == 0 and "OK: Delivered" in tested.output
    tested_json, _ = _run(monkeypatch, ["notifications", "test", "ops-webhook", "--json"])
    assert tested_json.exit_code == 0 and json.loads(tested_json.output)["ok"] is True
    failed_fake = FakeClient()
    failed_fake.connection_ok = False
    failed, _ = _run(monkeypatch, ["notifications", "test", "ops-webhook"], fake=failed_fake)
    assert failed.exit_code == 3 and "FAILED: Failed (HTTP 500)" in failed.output

    deleted, delete_fake = _run(monkeypatch, ["notifications", "delete", "ops-webhook"])
    assert deleted.exit_code == 0 and "ops-webhook" in deleted.output
    assert delete_fake.notifications.deleted == ["ch1"]
    deleted_json, delete_fake_json = _run(
        monkeypatch, ["notifications", "delete", "ops-webhook", "--json"]
    )
    assert deleted_json.exit_code == 0
    assert json.loads(deleted_json.output) == {
        "deleted": True,
        "id": "ch1",
        "name": "ops-webhook",
    }
    assert delete_fake_json.notifications.deleted == ["ch1"]

    deliveries, _delivery_fake = _run(monkeypatch, ["notifications", "deliveries", "--json"])
    assert deliveries.exit_code == 0, deliveries.output
    assert json.loads(deliveries.output)["items"][0]["id"] == "d1"
    plain_deliveries, _ = _run(monkeypatch, ["notifications", "deliveries"])
    assert plain_deliveries.exit_code == 0 and "FAILED" in plain_deliveries.output
    retried, retry_fake = _run(monkeypatch, ["notifications", "retry-delivery", "d1", "--json"])
    assert retried.exit_code == 0, retried.output
    assert retry_fake.retried_deliveries == ["d1"]
    assert json.loads(retried.output)["status"] == "PENDING"

    dead_letters, _dlq_fake = _run(monkeypatch, ["operations", "dead-letters", "--json"])
    assert dead_letters.exit_code == 0, dead_letters.output
    assert json.loads(dead_letters.output)["items"][0]["id"] == "ev1"
    plain_dlq, _ = _run(monkeypatch, ["operations", "dead-letters"])
    assert plain_dlq.exit_code == 0 and "run.requested" in plain_dlq.output
    replayed, replay_fake = _run(monkeypatch, ["operations", "replay-dead-letter", "ev1", "--json"])
    assert replayed.exit_code == 0, replayed.output
    assert replay_fake.operations.replayed == ["ev1"]
    assert json.loads(replayed.output) == {"id": "ev1", "replayed": True}


def test_cli_source_add_validation_and_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    result, fake = _run(
        monkeypatch,
        [
            "source",
            "add",
            "pg",
            "--type",
            "postgres",
            "--host",
            "db.internal",
            "--database",
            "analytics",
            "--user",
            "reader",
            "--password-env",
            "DS_PG_PW",
        ],
        env={"DS_PG_PW": "pw"},
    )
    assert result.exit_code == 0, result.output
    assert fake.sources.created[0] == (
        "pg",
        "postgres",
        {
            "host": "db.internal",
            "port": 5432,
            "database": "analytics",
            "user": "reader",
            "sslmode": "prefer",
        },
        {"password": "pw"},
    )

    no_pw_env = CliRunner().invoke(
        cli.app,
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
            "--password-env",
            "MISSING_PG_PW",
        ],
    )
    assert no_pw_env.exit_code == 2 and "MISSING_PG_PW" in no_pw_env.output

    missing_pg = CliRunner().invoke(cli.app, ["source", "add", "pg", "--type", "postgres"])
    assert missing_pg.exit_code == 2

    no_bucket = CliRunner().invoke(
        cli.app,
        [
            "source",
            "add",
            "lake",
            "--type",
            "s3",
            "--access-key-id-env",
            "A",
            "--secret-access-key-env",
            "B",
        ],
    )
    assert no_bucket.exit_code == 2 and "--bucket" in no_bucket.output

    no_creds = CliRunner().invoke(
        cli.app, ["source", "add", "lake", "--type", "s3", "--bucket", "b"]
    )
    assert no_creds.exit_code == 2 and "require credentials" in no_creds.output

    missing_token = CliRunner().invoke(
        cli.app,
        [
            "source",
            "add",
            "lake",
            "--type",
            "s3",
            "--bucket",
            "b",
            "--access-key-id-env",
            "DS_A",
            "--secret-access-key-env",
            "DS_B",
            "--session-token-env",
            "DS_MISSING_TOKEN",
        ],
        env={"DS_A": "k", "DS_B": "s"},
    )
    assert missing_token.exit_code == 2 and "DS_MISSING_TOKEN" in missing_token.output

    missing_secret_env = CliRunner().invoke(
        cli.app,
        [
            "source",
            "add",
            "lake",
            "--type",
            "s3",
            "--bucket",
            "b",
            "--access-key-id-env",
            "DS_A",
            "--secret-access-key-env",
            "DS_MISSING_SECRET",
        ],
        env={"DS_A": "k"},
    )
    assert missing_secret_env.exit_code == 2 and "DS_MISSING_SECRET" in missing_secret_env.output

    monkeypatch.setattr(os, "environ", dict(os.environ))
    source_add = CliRunner().invoke(
        cli.app,
        [
            "--json",
            "source",
            "add",
            "lake",
            "--type",
            "s3",
            "--bucket",
            "b",
            "--access-key-id-env",
            "DS_A",
            "--secret-access-key-env",
            "DS_B",
        ],
        env={"DS_A": "k", "DS_B": "s", "DATASENTINEL_API_KEY": "ds_key"},
    )
    assert source_add.exit_code == 0, source_add.output


def test_cli_main_hoists_json_and_help() -> None:
    calls: list[list[str]] = []

    def fake_app() -> None:
        calls.append(list(cli.sys.argv))

    original_app = cli.app
    original_argv = cli.sys.argv
    try:
        cli.app = fake_app  # type: ignore[assignment]
        cli.sys.argv = ["datasentinel", "source", "list", "--json"]
        cli.main()
    finally:
        cli.app = original_app
        cli.sys.argv = original_argv
    assert calls == [["datasentinel", "--json", "source", "list"]]

    help_result = CliRunner().invoke(cli.app, ["--help"])
    assert help_result.exit_code == 0
    for command in (
        "source",
        "assets",
        "contract",
        "run",
        "incidents",
        "notifications",
        "profile",
        "lineage",
    ):
        assert command in help_result.output
