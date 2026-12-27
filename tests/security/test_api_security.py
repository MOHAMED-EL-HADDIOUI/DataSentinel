from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from datasentinel_api.main import create_app
from tests.integration.conftest import discover_and_run, register_file_source
from tests.integration.helpers import ApiClient, WorkerHarness

pytestmark = [pytest.mark.security, pytest.mark.integration]


def test_sql_injection_payloads_are_bound_not_executed(
    owner: ApiClient, worker: WorkerHarness, files_root: Path
) -> None:
    d = files_root / "sqli"
    d.mkdir(parents=True, exist_ok=True)
    (d / "orders.csv").write_text("order_id,status\n1,paid\n2,x'; DROP TABLE data_assets; --\n")
    source = register_file_source(owner, name="sqli", path=str(d))
    discover_and_run(owner, worker, source["id"])
    asset = next(
        a
        for a in owner.get("/api/v1/assets").json()["items"]
        if a["qualified_name"] == "orders.csv"
    )
    payload = "x'; DROP TABLE data_assets; --"
    yaml_text = f"""\
version: 1
asset: {{source: sqli, name: orders.csv}}
checks:
  - id: inj-accepted
    type: accepted_values
    column: status
    values: ['paid', {json.dumps(payload)}]
    severity: error
  - id: inj-regex
    type: regex
    column: status
    pattern: '^(paid|.*DROP.*)$'
    severity: warning
"""
    created = owner.post(
        "/api/v1/contracts", json={"asset_id": asset["id"], "name": "sqli", "yaml": yaml_text}
    )
    assert created.status_code == 201, created.text
    accepted = owner.post(f"/api/v1/contracts/{created.json()['id']}/runs").json()
    worker.drain()
    results = {
        r["check_key"]: r
        for r in owner.get(f"/api/v1/runs/{accepted['run_id']}/results").json()["items"]
    }
    assert results["inj-accepted"]["status"] == "PASSED"
    assert results["inj-regex"]["status"] == "PASSED"
    # Tables and assets survived; observed output never echoes injected SQL as executed statements.
    assert len(owner.get("/api/v1/assets").json()["items"]) == 1
    assert owner.get(f"/api/v1/runs/{accepted['run_id']}").json()["status"] == "SUCCEEDED"


def test_sql_predicate_injection_rejected_at_contract_boundary(owner: ApiClient) -> None:
    bad = """\
version: 1
asset: {source: files, name: orders.csv}
checks:
  - id: evil
    type: sql_predicate
    predicate: "1=1; DROP TABLE data_assets"
"""
    resp = owner.post("/api/v1/contracts/validate", json={"yaml": bad})
    assert resp.status_code == 200
    report = resp.json()
    assert report["valid"] is False
    assert report["errors"][0]["path"] == "checks[0].predicate"
    assert (
        "separators" in report["errors"][0]["message"]
        or "keyword" in report["errors"][0]["message"]
    )


def test_quoted_column_names_work_without_identifier_injection(
    owner: ApiClient, worker: WorkerHarness, files_root: Path
) -> None:
    d = files_root / "weird-cols"
    d.mkdir(parents=True, exist_ok=True)
    (d / "weird.csv").write_text('id,"weird""name","select"\n1,alpha,x\n2,beta,y\n')
    source = register_file_source(owner, name="weird", path=str(d))
    discover_and_run(owner, worker, source["id"])
    asset = next(
        a for a in owner.get("/api/v1/assets").json()["items"] if a["qualified_name"] == "weird.csv"
    )
    yaml_text = """\
version: 1
asset: {source: weird, name: weird.csv}
checks:
  - id: weird-not-null
    type: not_null
    column: 'weird"name'
  - id: keyword-column
    type: accepted_values
    column: select
    values: [x, y]
"""
    created = owner.post(
        "/api/v1/contracts", json={"asset_id": asset["id"], "name": "weird", "yaml": yaml_text}
    )
    assert created.status_code == 201, created.text
    accepted = owner.post(f"/api/v1/contracts/{created.json()['id']}/runs").json()
    worker.drain()
    run = owner.get(f"/api/v1/runs/{accepted['run_id']}").json()
    assert run["status"] == "SUCCEEDED" and run["summary_json"]["passed"] == 2


def test_source_secrets_never_leak_in_errors_or_audit(
    owner: ApiClient, tc: TestClient, worker: WorkerHarness
) -> None:
    secret_password = "UltraSecret-Password-98765"
    created = owner.post(
        "/api/v1/data-sources",
        json={
            "name": "pg-bad",
            "type": "postgres",
            "config_safe": {
                "host": "127.0.0.1",
                "port": 5432,
                "database": "postgres",
                "user": "datasentinel",
            },
            "secret": {"password": secret_password},
        },
    )
    assert created.status_code == 201
    tested = owner.post(f"/api/v1/data-sources/{created.json()['id']}/test")
    assert tested.status_code == 200
    assert tested.json()["ok"] is False
    assert secret_password not in tested.text
    audit = owner.get("/api/v1/audit-events").text
    assert secret_password not in audit
    assert "secret_encrypted" not in owner.get("/api/v1/data-sources").text
    # Direct API error messages are safe.
    bad = owner.patch(
        f"/api/v1/data-sources/{created.json()['id']}",
        json={"expected_version": 999, "secret": {"password": secret_password}},
    )
    assert bad.status_code == 409 and secret_password not in bad.text


def test_ssrf_blocked_for_webhooks_when_private_hosts_disallowed(test_settings, clean_db) -> None:
    strict = test_settings.model_copy(update={"allow_private_source_hosts": False})
    app = create_app(strict)
    try:
        with TestClient(app) as tc:
            client = ApiClient(tc)
            client.bootstrap()
            for url in (
                "http://127.0.0.1:9099/hook",
                "http://10.0.0.1/hook",
                "http://169.254.169.254/latest",
                "http://[::1]:8080/x",
            ):
                resp = client.post(
                    "/api/v1/notification-channels",
                    json={"name": "ch", "type": "WEBHOOK", "config": {"url": url}},
                )
                assert resp.status_code == 422, (url, resp.text)
            resp = client.post("/api/v1/webhooks/test", json={"url": "http://127.0.0.1:9099/hook"})
            assert resp.status_code == 422
            # Postgres source on loopback cannot be tested either when private hosts are blocked.
            src = client.post(
                "/api/v1/data-sources",
                json={
                    "name": "pg",
                    "type": "postgres",
                    "config_safe": {"host": "127.0.0.1", "database": "x", "user": "u"},
                    "secret": {"password": "p"},
                },
            )
            tested = client.post(f"/api/v1/data-sources/{src.json()['id']}/test")
            assert tested.status_code == 200 and tested.json()["ok"] is False
            assert "blocked" in tested.json()["message"].lower()
    finally:
        app.state.engine.dispose()


def test_cors_headers_and_security_headers(owner: ApiClient, tc: TestClient) -> None:
    preflight = owner.request(
        "OPTIONS",
        "/api/v1/assets",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "X-CSRF-Token",
        },
        csrf=False,
    )
    assert preflight.status_code in {200, 204}
    assert preflight.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert preflight.headers.get("access-control-allow-credentials") == "true"
    # Disallowed origin gets no ACAO header.
    evil = owner.request(
        "GET", "/api/v1/assets", headers={"Origin": "http://evil.example"}, csrf=False
    )
    assert "access-control-allow-origin" not in evil.headers
    resp = owner.get("/api/v1/assets")
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert (
        resp.headers["Content-Security-Policy"]
        == "default-src 'none'; frame-ancestors 'none'; sandbox"
    )
    assert resp.headers["Referrer-Policy"] == "no-referrer"
    assert resp.headers["Cache-Control"] == "no-store"
    assert "X-Request-ID" in resp.headers


def test_metrics_endpoint_protection_and_content(
    owner: ApiClient, tc: TestClient, test_settings, clean_db
) -> None:
    # Development default: metrics available without token.
    resp = owner.get("/system/metrics")
    assert resp.status_code == 200
    assert "datasentinel_api_requests_total" in resp.text
    assert "datasentinel_api_request_duration_seconds" in resp.text
    assert "datasentinel_outbox_dead_letters" in resp.text
    assert "datasentinel_db_pool_connections" in resp.text
    assert "datasentinel_process_cpu_seconds_total" in resp.text
    # When a token is configured, requests must present it.
    app = create_app(test_settings.model_copy(update={"metrics_token": "metrics-secret-token"}))
    try:
        with TestClient(app) as tc2:
            assert tc2.get("/system/metrics").status_code == 404
            wrong = tc2.get("/system/metrics", headers={"X-Metrics-Token": "nope"})
            assert wrong.status_code == 404
            good = tc2.get("/system/metrics", headers={"X-Metrics-Token": "metrics-secret-token"})
            assert good.status_code == 200
            assert "datasentinel_runs_total" in good.text
    finally:
        app.state.engine.dispose()


def test_unauthenticated_endpoints_do_not_leak_data(owner: ApiClient, tc: TestClient) -> None:
    protected = [
        ("GET", "/api/v1/data-sources"),
        ("GET", "/api/v1/assets"),
        ("GET", "/api/v1/contracts"),
        ("GET", "/api/v1/runs"),
        ("GET", "/api/v1/incidents"),
        ("GET", "/api/v1/lineage"),
        ("GET", "/api/v1/overview"),
        ("GET", "/api/v1/notification-channels"),
        ("GET", "/api/v1/api-keys"),
        ("POST", "/api/v1/data-sources"),
        ("POST", "/api/v1/integrations/openlineage/events"),
    ]
    with TestClient(tc.app) as fresh:
        for method, url in protected:
            r = fresh.request(method, url, json={})
            assert r.status_code == 401, (method, url, r.status_code)
            assert r.json()["error"]["code"] == "unauthenticated"
    # OpenAPI/docs only available in non-production envs.
    assert owner.get("/api/openapi.json").status_code == 200
