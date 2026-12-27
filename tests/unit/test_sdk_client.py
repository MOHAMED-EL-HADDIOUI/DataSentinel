from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from datasentinel.client import DataSentinelClient
from datasentinel.errors import APIConnectionError, APIError, DataSentinelError

pytestmark = pytest.mark.unit

SOURCE = {
    "id": "s1",
    "name": "files",
    "type": "csv",
    "config_safe_json": {"path": "examples"},
    "status": "OK",
}
ASSET = {
    "id": "a1",
    "data_source_id": "s1",
    "qualified_name": "orders.csv",
    "asset_type": "file",
    "health_status": "HEALTHY",
}
VERSION = {
    "id": "v1",
    "contract_id": "c1",
    "version": 1,
    "spec_json": {"version": 1},
    "checks": [],
}
CONTRACT = {
    "id": "c1",
    "asset_id": "a1",
    "name": "orders",
    "status": "ACTIVE",
    "current_version": 1,
    "current": VERSION,
}
ACCEPTED = {"run_id": "r1", "status": "QUEUED"}
RUN_QUEUED = {
    "id": "r1",
    "kind": "VALIDATION",
    "trigger_type": "MANUAL",
    "status": "QUEUED",
    "attempt_count": 0,
    "max_attempts": 3,
    "summary_json": {},
}
RUN_DONE = {
    **RUN_QUEUED,
    "status": "SUCCEEDED",
    "attempt_count": 1,
    "summary_json": {"passed": 2, "failed": 0, "errors": 0},
}
CHECK_RESULT = {
    "id": "cr1",
    "run_id": "r1",
    "check_key": "not_null",
    "rule_type": "not_null",
    "severity": "critical",
    "status": "PASSED",
}
INCIDENT = {
    "id": "i1",
    "asset_id": "a1",
    "check_key": "not_null",
    "title": "Orders nulls",
    "severity": "critical",
    "state": "OPEN",
}


def _make(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    api_key: str | None = None,
    cookies: dict[str, str] | None = None,
    csrf_token: str | None = None,
) -> tuple[DataSentinelClient, httpx.Client]:
    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = DataSentinelClient(
        "http://api.test/",
        api_key=api_key,
        cookies=cookies,
        csrf_token=csrf_token,
        http_client=http,
    )
    return client, http


def _responder(
    routes: dict[tuple[str, str], Any],
) -> tuple[Callable[[httpx.Request], httpx.Response], list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        key = (request.method, request.url.path)
        if key not in routes:
            return httpx.Response(404, json={"error": {"code": "not_found", "message": key[1]}})
        value = routes[key]
        if isinstance(value, httpx.Response):
            return value
        return httpx.Response(200, json=value) if value is not None else httpx.Response(204)

    return handler, seen


def test_request_auth_csrf_headers_and_retry_semantics(monkeypatch) -> None:
    calls: list[httpx.Request] = []
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ConnectError("boom", request=request)
        if len(calls) == 2:
            return httpx.Response(503, json={"error": {"code": "busy", "message": "retry"}})
        return httpx.Response(200, json={"status": "ok"})

    monkeypatch.setattr("datasentinel.client.time.sleep", sleeps.append)
    client, _http = _make(
        handler,
        api_key="ds_test_key",
        csrf_token="csrf-1",
        cookies={"ds_session": "cookie-1"},
    )
    assert client._http.cookies.get("ds_session") == "cookie-1"
    assert client.session_state() == {
        "cookies": {"ds_session": "cookie-1"},
        "csrf_token": "csrf-1",
    }
    assert client.health() == {"status": "ok"}
    assert len(calls) == 3
    assert sleeps == [0.25, 0.5]
    assert calls[2].headers["Authorization"] == "Bearer ds_test_key"
    assert "X-CSRF-Token" not in calls[2].headers

    # Mutating requests send CSRF and never retry.
    seen: list[httpx.Request] = []

    def fail_500(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(500, json={"error": {"code": "internal", "message": "nope"}})

    client2, _ = _make(fail_500, api_key="k", csrf_token="csrf-2")
    with pytest.raises(APIError) as excinfo:
        client2._request("POST", "/api/v1/data-sources", json={"name": "x"})
    assert excinfo.value.status_code == 500 and excinfo.value.code == "internal"
    assert len(seen) == 1
    assert seen[0].headers["X-CSRF-Token"] == "csrf-2"


def test_request_errors_empty_responses_and_non_json_errors(monkeypatch) -> None:
    monkeypatch.setattr("datasentinel.client.time.sleep", lambda _s: None)

    def always_fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    client, _ = _make(always_fail, api_key="k")
    with pytest.raises(APIConnectionError, match="Could not reach DataSentinel API"):
        client._request("GET", "/health/ready")

    def error_envelope(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            422,
            json={
                "error": {
                    "code": "validation_error",
                    "message": "bad input",
                    "field_errors": [{"field": "name", "message": "required"}],
                    "request_id": "req-1",
                }
            },
        )

    client, _ = _make(error_envelope)
    with pytest.raises(APIError) as excinfo:
        client._request("POST", "/api/v1/data-sources", json={})
    err = excinfo.value
    assert (err.status_code, err.code, err.message) == (422, "validation_error", "bad input")
    assert err.field_errors == [{"field": "name", "message": "required"}]
    assert err.request_id == "req-1"
    assert "validation_error: bad input" in str(err)

    def plain_error(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="forbidden")

    client, _ = _make(plain_error)
    with pytest.raises(APIError) as excinfo:
        client._request("GET", "/forbidden")
    assert excinfo.value.code == "http_error"
    assert excinfo.value.message == "Request failed with HTTP 403"

    handler, seen = _responder(
        {
            ("POST", "/empty"): None,
            ("GET", "/custom"): {"ok": True},
        }
    )
    client, _ = _make(handler)
    assert client._request("POST", "/empty") is None
    assert client._request("GET", "/custom", headers={"X-Extra": "1"}, params={"a": 1}) == {
        "ok": True
    }
    assert seen[-1].headers["X-Extra"] == "1"
    assert seen[-1].url.params["a"] == "1"


def test_auth_sources_assets_and_top_level_methods() -> None:
    created_source = {**SOURCE, "id": "s2", "name": "lake"}
    auth_payload = {
        "csrf_token": "csrf-login",
        "user": {"id": "u1", "email": "a@example.com", "display_name": "A"},
        "organization": {"id": "o1", "name": "Org", "slug": "org"},
        "role": "OWNER",
        "access_token": None,
    }
    routes: dict[tuple[str, str], Any] = {
        ("GET", "/health/ready"): {"status": "ready"},
        ("GET", "/api/v1/overview"): {"assets": 1},
        ("GET", "/api/v1/organizations"): [{"id": "o1", "name": "Org", "slug": "org"}],
        ("GET", "/api/v1/auth/bootstrap-status"): {"bootstrap_required": False},
        ("POST", "/api/v1/auth/bootstrap"): auth_payload,
        ("POST", "/api/v1/auth/login"): auth_payload,
        ("POST", "/api/v1/auth/logout"): None,
        ("GET", "/api/v1/auth/me"): {"email": "a@example.com", "role": "OWNER"},
        ("PATCH", "/api/v1/auth/me"): {
            "email": "a@example.com",
            "display_name": "New Name",
            "role": "OWNER",
        },
        ("POST", "/api/v1/auth/change-password"): None,
        ("GET", "/api/v1/data-sources"): {"items": [SOURCE], "next_cursor": "c2"},
        ("POST", "/api/v1/data-sources"): created_source,
        ("GET", "/api/v1/data-sources/s1"): SOURCE,
        ("POST", "/api/v1/data-sources/s1/test"): {
            "ok": True,
            "message": "Connected",
            "latency_ms": 3,
        },
        ("POST", "/api/v1/data-sources/s1/discover"): ACCEPTED,
        ("GET", "/api/v1/assets"): {"items": [ASSET], "next_cursor": None},
        ("GET", "/api/v1/assets/a1"): ASSET,
        ("PATCH", "/api/v1/assets/a1"): {
            **ASSET,
            "owner": "data-platform",
            "tags": ["finance"],
            "description": "Orders",
        },
        ("GET", "/api/v1/assets/a1/profile"): {"latest": {"id": "p1"}},
        ("POST", "/api/v1/assets/a1/profile-runs"): ACCEPTED,
    }
    handler, seen = _responder(routes)
    client, _ = _make(handler, api_key="initial-key")

    assert client.health() == {"status": "ready"}
    assert client.overview() == {"assets": 1}
    orgs = client.organizations()
    assert [o.slug for o in orgs] == ["org"]

    assert client.auth.bootstrap_status() == {"bootstrap_required": False}
    boot = client.auth.bootstrap("Org", "a@example.com", "A", "password-123")
    assert boot["csrf_token"] == "csrf-login"
    assert client.csrf_token == "csrf-login" and client.api_key is None
    client.api_key = "key-2"
    login = client.auth.login("a@example.com", "pw", organization_slug="org")
    assert login["role"] == "OWNER"
    assert client.api_key is None and client.csrf_token == "csrf-login"
    login_request = next(r for r in seen if r.url.path == "/api/v1/auth/login")
    assert '"organization_slug":"org"' in login_request.content.decode()
    assert client.auth.me()["role"] == "OWNER"
    profile = client.auth.update_profile("New Name")
    assert profile["display_name"] == "New Name"
    profile_request = next(
        r for r in seen if r.url.path == "/api/v1/auth/me" and r.method == "PATCH"
    )
    assert json.loads(profile_request.content) == {"display_name": "New Name"}
    assert client.auth.change_password("old-password", "new-password-1") is None
    password_request = next(r for r in seen if r.url.path == "/api/v1/auth/change-password")
    assert json.loads(password_request.content) == {
        "current_password": "old-password",
        "new_password": "new-password-1",
    }
    client.auth.logout()
    assert client.csrf_token is None
    assert dict(client._http.cookies) == {}

    page = client.sources.list(limit=10, cursor="c1")
    assert [s.name for s in page.items] == ["files"] and page.next_cursor == "c2"
    assert seen[-1].url.params["cursor"] == "c1" and seen[-1].url.params["limit"] == "10"
    created = client.sources.create("lake", "s3", {"bucket": "b"}, {"access_key_id": "k"})
    assert created.id == "s2"
    assert client.sources.get("s1").id == "s1"
    assert client.sources.test("s1").ok is True
    assert client.sources.discover("s1").run_id == "r1"

    assets = client.assets.list(q="orders", health=None, limit=5)
    assert [a.id for a in assets.items] == ["a1"]
    assert "health" not in seen[-1].url.params and seen[-1].url.params["q"] == "orders"
    assert client.assets.get("a1").qualified_name == "orders.csv"
    assert client.assets.find_by_name("orders.csv").id == "a1"
    assert client.assets.find_by_name("missing.csv") is None
    # Ambiguous match with source_name resolves via source list.
    other_asset = {**ASSET, "id": "a2", "data_source_id": "s0", "qualified_name": "orders.csv"}
    route_handler, route_seen = _responder(
        {
            ("GET", "/api/v1/assets"): {"items": [ASSET, other_asset]},
            ("GET", "/api/v1/data-sources"): {"items": [SOURCE]},
        }
    )
    scoped_client, _ = _make(route_handler)
    assert scoped_client.assets.find_by_name("orders.csv", source_name="files").id == "a1"
    assert len(route_seen) == 2
    assert client.assets.latest_profile("a1") == {"id": "p1"}
    assert client.assets.start_profile_run("a1", strategy="SAMPLE", sample_percent=10).run_id == (
        "r1"
    )
    profile_request = next(r for r in seen if r.url.path.endswith("/profile-runs"))
    assert '"strategy":"SAMPLE"' in profile_request.content.decode()
    updated = client.assets.update_metadata(
        "a1", owner="data-platform", tags=["finance"], description="Orders"
    )
    assert updated.owner == "data-platform" and updated.tags == ["finance"]
    update_request = next(
        r for r in seen if r.url.path == "/api/v1/assets/a1" and r.method == "PATCH"
    )
    assert json.loads(update_request.content) == {
        "owner": "data-platform",
        "tags": ["finance"],
        "description": "Orders",
    }
    cleared = client.assets.update_metadata("a1", owner=None, tags=[])
    assert cleared.id == "a1"
    clear_request = [r for r in seen if r.url.path == "/api/v1/assets/a1" and r.method == "PATCH"][
        -1
    ]
    assert json.loads(clear_request.content) == {"owner": None, "tags": []}


def test_contracts_runs_incidents_and_lineage_apis(monkeypatch) -> None:
    routes: dict[tuple[str, str], Any] = {
        ("POST", "/api/v1/contracts/validate"): {"valid": True, "errors": []},
        ("POST", "/api/v1/contracts"): CONTRACT,
        ("GET", "/api/v1/contracts/c1"): CONTRACT,
        ("PUT", "/api/v1/contracts/c1"): {**CONTRACT, "current_version": 2},
        ("GET", "/api/v1/contracts"): {"items": [CONTRACT]},
        ("GET", "/api/v1/contracts/c1/versions"): {"items": [VERSION]},
        ("POST", "/api/v1/contracts/c1/validate"): {
            "valid": False,
            "errors": [{"path": "checks[0]", "message": "bad", "line": 4}],
        },
        ("POST", "/api/v1/contracts/c1/status"): {**CONTRACT, "status": "DISABLED"},
        ("POST", "/api/v1/contracts/c1/runs"): ACCEPTED,
        ("GET", "/api/v1/runs/r1"): RUN_DONE,
        ("GET", "/api/v1/runs"): {"items": [RUN_DONE]},
        ("GET", "/api/v1/runs/r1/results"): {"items": [CHECK_RESULT]},
        ("POST", "/api/v1/runs/r1/cancel"): {**RUN_QUEUED, "status": "CANCELLED"},
        ("GET", "/api/v1/incidents"): {"items": [INCIDENT]},
        ("GET", "/api/v1/incidents/i1"): {"incident": INCIDENT, "events": []},
        ("POST", "/api/v1/incidents/i1/acknowledge"): {**INCIDENT, "state": "ACKNOWLEDGED"},
        ("POST", "/api/v1/incidents/i1/resolve"): {**INCIDENT, "state": "RESOLVED"},
        ("GET", "/api/v1/lineage/a1"): {"nodes": [{"name": "orders.csv"}]},
        ("GET", "/api/v1/lineage"): {"nodes": [], "edges": []},
        ("POST", "/api/v1/integrations/openlineage/events"): {"accepted": 1},
        ("POST", "/api/v1/integrations/dbt/artifacts"): {"ingested": True},
    }
    handler, seen = _responder(routes)
    client, _ = _make(handler, api_key="k")

    yaml_text = "version: 1\nasset: {source: files, name: orders.csv}\nchecks: []\n"
    assert client.contracts.validate(yaml_text).valid is True
    assert client.contracts.create("a1", "orders", yaml_text).id == "c1"
    assert client.contracts.get("c1").name == "orders"
    assert client.contracts.update("c1", yaml_text).current_version == 2
    first_put = next(r for r in seen if r.method == "PUT").content.decode()
    assert '"yaml":' in first_put and '"name":' not in first_put
    assert client.contracts.update("c1", yaml_text, name="orders-v2").name == "orders"
    assert (
        '"name":"orders-v2"'
        in next(r for r in reversed(seen) if r.method == "PUT").content.decode()
    )
    assert [c.id for c in client.contracts.list(asset_id="a1", status="ACTIVE").items] == ["c1"]
    list_req = seen[-1]
    assert list_req.url.params["asset_id"] == "a1" and list_req.url.params["status"] == "ACTIVE"
    assert client.contracts.versions("c1").items[0].version == 1
    bad = client.contracts.validate_for_contract("c1", yaml_text)
    assert bad.valid is False and bad.errors[0].line == 4
    assert client.contracts.set_status("c1", "DISABLED").status == "DISABLED"
    accepted = client.contracts.start_run("c1", idempotency_key="idem-1")
    assert accepted.run_id == "r1"
    run_request = next(
        r for r in seen if r.method == "POST" and r.url.path == "/api/v1/contracts/c1/runs"
    )
    assert run_request.headers["Idempotency-Key"] == "idem-1"
    client.contracts.start_run("c1")
    last_run_request = [r for r in seen if r.url.path == "/api/v1/contracts/c1/runs"][-1]
    assert "Idempotency-Key" not in last_run_request.headers
    assert client.contracts.run_and_wait("c1", timeout=2).status == "SUCCEEDED"

    assert client.runs.get("r1").status == "SUCCEEDED"
    assert [r.id for r in client.runs.list(status="SUCCEEDED", kind=None).items] == ["r1"]
    assert seen[-1].url.params["status"] == "SUCCEEDED"
    assert "kind" not in seen[-1].url.params
    assert client.runs.results("r1")[0].check_key == "not_null"
    assert client.runs.cancel("r1").status == "CANCELLED"

    # wait polling callback and timeout path.
    polls: list[str] = []
    monkeypatch.setattr("datasentinel.client.time.sleep", lambda _s: None)
    seq_handler, _ = _responder({("GET", "/api/v1/runs/r1"): RUN_DONE})
    seq_client, _ = _make(seq_handler)
    done = seq_client.runs.wait(
        "r1", timeout=2, poll_interval=0.01, on_poll=lambda r: polls.append(r.status)
    )
    assert done.status == "SUCCEEDED" and polls == ["SUCCEEDED"]

    stuck_handler, _ = _responder({("GET", "/api/v1/runs/r1"): RUN_QUEUED})
    stuck_client, _ = _make(stuck_handler)
    ticks = iter([0.0, 0.0, 5.0])
    monkeypatch.setattr("datasentinel.client.time.monotonic", lambda: next(ticks))
    with pytest.raises(DataSentinelError, match="did not finish within 2s"):
        stuck_client.runs.wait("r1", timeout=2, poll_interval=0.01)

    incidents = client.incidents.list(state="OPEN", severity=None)
    assert incidents.items[0].id == "i1"
    assert "severity" not in seen[-1].url.params and seen[-1].url.params["state"] == "OPEN"
    assert client.incidents.get("i1")["events"] == []
    assert client.incidents.acknowledge("i1", note="looking").state == "ACKNOWLEDGED"
    assert client.incidents.resolve("i1", note="fixed").state == "RESOLVED"

    assert client.lineage.get("a1")["nodes"]
    assert client.lineage.get_all() == {"nodes": [], "edges": []}
    assert client.lineage.ingest_openlineage({"eventType": "RunEvent"}) == {"accepted": 1}
    assert client.lineage.ingest_dbt({"nodes": {}}) == {"ingested": True}
    assert client.lineage.ingest_dbt({"nodes": {}}, {"results": []}) == {"ingested": True}


def test_notifications_api_channels_updates_secrets_and_deliveries() -> None:
    channel = {
        "id": "ch1",
        "name": "ops",
        "type": "WEBHOOK",
        "config_safe_json": {"url": "http://127.0.0.1:9/hook"},
        "enabled": True,
        "version": 1,
        "circuit_open_until": None,
        "created_at": "2026-12-21T10:00:00Z",
        "updated_at": "2026-12-21T10:00:00Z",
    }
    delivery = {
        "id": "d1",
        "incident_id": "i1",
        "channel_id": "ch1",
        "event_type": "OPENED",
        "status": "SENT",
        "attempt_count": 1,
        "last_error": None,
        "created_at": "2026-12-21T10:00:00Z",
        "sent_at": "2026-12-21T10:00:01Z",
    }
    routes: dict[tuple[str, str], Any] = {
        ("GET", "/api/v1/notification-channels"): {"items": [channel], "next_cursor": "next"},
        ("GET", "/api/v1/notification-channels/ch1"): channel,
        ("POST", "/api/v1/notification-channels"): channel,
        ("PATCH", "/api/v1/notification-channels/ch1"): {**channel, "name": "ops-2"},
        ("POST", "/api/v1/notification-channels/ch1/test"): {
            "ok": True,
            "status_code": 200,
            "message": "Delivered",
        },
        ("DELETE", "/api/v1/notification-channels/ch1"): None,
        ("GET", "/api/v1/notification-deliveries"): {"items": [delivery]},
        ("POST", "/api/v1/notification-deliveries/d1/retry"): {
            **delivery,
            "status": "PENDING",
            "attempt_count": 0,
            "last_error": None,
            "sent_at": None,
        },
        ("GET", "/api/v1/outbox/dead-letters"): {
            "items": [
                {
                    "id": "ev1",
                    "event_type": "run.requested",
                    "aggregate_id": "r1",
                    "attempts": 10,
                    "last_error": "ValueError",
                    "created_at": "2026-12-21T10:00:00Z",
                    "dead_lettered_at": "2026-12-21T10:01:00Z",
                }
            ],
            "next_cursor": None,
        },
        ("POST", "/api/v1/outbox/dead-letters/ev1/replay"): {"id": "ev1", "replayed": True},
    }
    handler, seen = _responder(routes)
    client, _ = _make(handler, api_key="k")

    page = client.notifications.list(limit=10, cursor="c1")
    assert [c.id for c in page.items] == ["ch1"] and page.next_cursor == "next"
    assert seen[-1].url.params["limit"] == "10" and seen[-1].url.params["cursor"] == "c1"
    assert client.notifications.get("ch1").name == "ops"

    created = client.notifications.create(
        "ops",
        "WEBHOOK",
        {"url": "http://127.0.0.1:9/hook"},
        {"signing_secret": "secret-value"},
    )
    assert created.enabled is True
    create_request = next(
        r for r in seen if r.method == "POST" and r.url.path == "/api/v1/notification-channels"
    )
    assert json.loads(create_request.content) == {
        "name": "ops",
        "type": "WEBHOOK",
        "config": {"url": "http://127.0.0.1:9/hook"},
        "secret": {"signing_secret": "secret-value"},
    }

    renamed = client.notifications.update("ch1", expected_version=1, name="ops-2")
    assert renamed.name == "ops-2"

    def last_patch() -> dict[str, Any]:
        request = [r for r in seen if r.method == "PATCH"][-1]
        return json.loads(request.content)

    assert last_patch() == {"expected_version": 1, "name": "ops-2"}
    client.notifications.update("ch1", enabled=False, config={"url": "http://127.0.0.1:9/v2"})
    assert last_patch() == {
        "enabled": False,
        "config": {"url": "http://127.0.0.1:9/v2"},
    }
    client.notifications.update("ch1", secret={"signing_secret": "new-secret"})
    assert last_patch() == {"secret": {"signing_secret": "new-secret"}}
    client.notifications.update("ch1", secret=None)
    assert last_patch() == {"secret": None}
    client.notifications.update("ch1")
    assert last_patch() == {}

    tested = client.notifications.test("ch1")
    assert tested.ok is True and tested.status_code == 200 and tested.message == "Delivered"
    assert client.notifications.delete("ch1") is None
    assert any(r.method == "DELETE" for r in seen)
    deliveries = client.notifications.deliveries(limit=5)
    assert [d.id for d in deliveries] == ["d1"]
    assert seen[-1].url.params["limit"] == "5"
    retried = client.notifications.retry_delivery("d1")
    assert retried.id == "d1" and retried.status == "PENDING"
    assert seen[-1].url.path == "/api/v1/notification-deliveries/d1/retry"

    dead_letters = client.operations.dead_letters(limit=10, cursor="c1")
    assert [event.id for event in dead_letters.items] == ["ev1"]
    assert seen[-1].url.params["limit"] == "10" and seen[-1].url.params["cursor"] == "c1"
    replayed = client.operations.replay_dead_letter("ev1")
    assert replayed.replayed is True and replayed.id == "ev1"


def test_client_close_ownership_and_request_timeout_override() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    client, http = _make(handler)
    client._request("GET", "/x", timeout=1.5)
    client.close()
    assert not http.is_closed  # externally supplied clients are not closed

    owned = DataSentinelClient("http://api.test")
    owned.close()
    assert owned._http.is_closed
