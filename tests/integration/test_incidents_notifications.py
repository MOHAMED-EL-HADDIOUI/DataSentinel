from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from datasentinel_application.models import Principal
from datasentinel_application.notifications import DeliveryRetryableError, NotificationService
from datasentinel_application.trace_context import bind_traceparent
from datasentinel_persistence.models import NotificationChannelRow
from fastapi.testclient import TestClient
from sqlalchemy import update

from tests.integration.conftest import discover_and_run, register_file_source
from tests.integration.helpers import ApiClient, WorkerHarness

pytestmark = pytest.mark.integration

DEFECT_YAML = """\
version: 1
asset:
  source: files
  name: orders.csv
checks:
  - id: id-not-null
    type: not_null
    column: order_id
    severity: critical
    remediation: Reject rows without an order_id.
  - id: status-valid
    type: accepted_values
    column: status
    values: [paid, pending]
    severity: warning
"""

CLEAN_CSV = "order_id,status,amount\n1,paid,10.0\n2,pending,20.0\n3,paid,30.0\n"
DIRTY_CSV = "order_id,status,amount\n1,paid,10.0\n,unknown,20.0\n2,pending,30.0\n"


class WebhookSink:
    """Local HTTP server capturing webhook deliveries with programmable responses."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.responses: list[int] = []
        self.default_status = 200
        sink = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                try:
                    body = json.loads(raw.decode())
                except Exception:
                    body = None
                sink.requests.append(
                    {
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "raw": raw,
                        "body": body,
                    }
                )
                status = sink.responses.pop(0) if sink.responses else sink.default_status
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *_args: Any) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}/hook"

    def events(self, event: str | None = None) -> list[dict[str, Any]]:
        items = [r for r in self.requests if isinstance(r["body"], dict)]
        if event:
            items = [r for r in items if r["body"].get("event") == event]
        return items

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def sink():
    s = WebhookSink()
    yield s
    s.close()


def _setup(
    api: ApiClient,
    worker: WorkerHarness,
    root: Path,
    csv_text: str,
    *,
    source_name: str = "files",
    contract_name: str = "orders",
) -> tuple[Path, dict, dict]:
    import uuid

    d = root / f"inc-{uuid.uuid4().hex[:8]}"
    d.mkdir(parents=True)
    csv = d / "orders.csv"
    csv.write_text(csv_text)
    source = register_file_source(api, name=source_name, path=str(d))
    discover_and_run(api, worker, source["id"])
    asset = next(
        a for a in api.get("/api/v1/assets").json()["items"] if a["qualified_name"] == "orders.csv"
    )
    contract = api.post(
        "/api/v1/contracts",
        json={"asset_id": asset["id"], "name": contract_name, "yaml": DEFECT_YAML},
    )
    assert contract.status_code == 201, contract.text
    return csv, asset, contract.json()


def _run(api: ApiClient, worker: WorkerHarness, contract_id: str) -> tuple[str, dict[str, Any]]:
    accepted = api.post(f"/api/v1/contracts/{contract_id}/runs")
    assert accepted.status_code == 202
    worker.drain()
    run = api.get(f"/api/v1/runs/{accepted.json()['run_id']}").json()
    return accepted.json()["run_id"], run


def test_incident_lifecycle_recurrence_and_rbac(
    owner: ApiClient, worker: WorkerHarness, files_root: Path
) -> None:
    csv, asset, contract = _setup(owner, worker, files_root, DIRTY_CSV)
    run_id, run = _run(owner, worker, contract["id"])
    assert run["status"] == "SUCCEEDED" and run["summary_json"]["failed"] == 2
    incidents = owner.get("/api/v1/incidents").json()["items"]
    assert len(incidents) == 2
    by_key = {i["check_key"]: i for i in incidents}
    critical = by_key["id-not-null"]
    warning = by_key["status-valid"]
    assert critical["severity"] == "CRITICAL" and critical["state"] == "OPEN"
    assert warning["severity"] == "WARNING" and warning["state"] == "OPEN"
    assert critical["observed_json"]["null_count"] == 1
    assert critical["expected_json"]["null_count"] == 0
    assert critical["current_run_id"] == run_id and critical["event_count"] == 1
    assert "orders.csv" in critical["title"]
    assert owner.get(f"/api/v1/assets/{asset['id']}").json()["health_status"] == "CRITICAL"

    # Detail includes ordered timeline and related asset/run.
    detail = owner.get(f"/api/v1/incidents/{critical['id']}").json()
    assert detail["incident"]["id"] == critical["id"]
    assert detail["asset"]["id"] == asset["id"] and detail["current_run"]["id"] == run_id
    assert [e["event_type"] for e in detail["events"]] == ["OPENED"]
    assert detail["events"][0]["payload_safe_json"]["run_id"] == run_id
    assert "raw_rows" not in json.dumps(detail)

    # Filtering / search.
    assert [
        i["id"]
        for i in owner.get("/api/v1/incidents", params={"severity": "CRITICAL"}).json()["items"]
    ] == [critical["id"]]
    assert [
        i["id"]
        for i in owner.get(
            "/api/v1/incidents", params={"state": "OPEN", "q": "status-valid"}
        ).json()["items"]
    ] == [warning["id"]]
    assert owner.get("/api/v1/incidents", params={"state": "BOGUS"}).status_code == 422

    # Recurrence: same failing checks update existing incidents (no duplicates).
    run2_id, _ = _run(owner, worker, contract["id"])
    incidents2 = owner.get("/api/v1/incidents").json()["items"]
    assert {i["id"] for i in incidents2} == {critical["id"], warning["id"]}
    refreshed = owner.get(f"/api/v1/incidents/{critical['id']}").json()
    assert refreshed["incident"]["event_count"] == 2
    assert refreshed["incident"]["current_run_id"] == run2_id
    assert [e["event_type"] for e in refreshed["events"]] == ["OPENED", "RECURRED"]
    assert refreshed["incident"]["first_seen_at"] <= refreshed["incident"]["last_seen_at"]

    # RBAC: viewer cannot acknowledge; analyst can.
    owner.post(
        "/api/v1/members",
        json={
            "email": "analyst@example.com",
            "display_name": "Analyst",
            "password": "analyst-password-1",
            "role": "ANALYST",
        },
    )
    owner.post(
        "/api/v1/members",
        json={
            "email": "viewer@example.com",
            "display_name": "Viewer",
            "password": "viewer-password-1",
            "role": "VIEWER",
        },
    )
    with TestClient(owner.tc.app) as viewer_tc, TestClient(owner.tc.app) as analyst_tc:
        viewer = ApiClient(viewer_tc)
        viewer.login("viewer@example.com", "viewer-password-1")
        analyst = ApiClient(analyst_tc)
        analyst.login("analyst@example.com", "analyst-password-1")
        denied = viewer.post(
            f"/api/v1/incidents/{critical['id']}/acknowledge", json={"note": "nope"}
        )
        assert denied.status_code == 403

        ack = analyst.post(
            f"/api/v1/incidents/{critical['id']}/acknowledge",
            json={"note": "looking into ingestion"},
        )
        assert ack.status_code == 200
        assert ack.json()["state"] == "ACKNOWLEDGED"
        assert ack.json()["acknowledged_at"] is not None
        ack_again = analyst.post(f"/api/v1/incidents/{critical['id']}/acknowledge", json={})
        assert ack_again.status_code == 409
        # Resolution requires a note.
        missing_note = analyst.post(
            f"/api/v1/incidents/{critical['id']}/resolve", json={"note": "   "}
        )
        assert missing_note.status_code == 422
        resolved = analyst.post(
            f"/api/v1/incidents/{critical['id']}/resolve",
            json={"note": "Backfilled missing order ids"},
        )
        assert resolved.status_code == 200
        assert resolved.json()["state"] == "RESOLVED"
        assert resolved.json()["resolution_note"] == "Backfilled missing order ids"
        assert resolved.json()["resolved_at"] is not None
        assert (
            analyst.post(
                f"/api/v1/incidents/{critical['id']}/resolve", json={"note": "again"}
            ).status_code
            == 409
        )
        # Warning incident still open -> asset health downgrades from CRITICAL to WARNING.
        assert owner.get(f"/api/v1/assets/{asset['id']}").json()["health_status"] == "WARNING"
        events = analyst.get(f"/api/v1/incidents/{critical['id']}").json()["events"]
        assert [e["event_type"] for e in events] == [
            "OPENED",
            "RECURRED",
            "ACKNOWLEDGED",
            "RESOLVED",
        ]
        assert (
            events[-1]["actor_id"]
            and events[-1]["payload_safe_json"]["note"] == "Backfilled missing order ids"
        )

    # Resolving the last warning incident returns asset to HEALTHY.
    owner.post(f"/api/v1/incidents/{warning['id']}/resolve", json={"note": "Mapping added"})
    assert owner.get(f"/api/v1/assets/{asset['id']}").json()["health_status"] == "HEALTHY"
    # Audit trail records incident actions.
    actions = {a["action"] for a in owner.get("/api/v1/audit-events").json()["items"]}
    assert {"incident.acknowledged", "incident.resolved"} <= actions

    # A new failure after resolution opens a fresh incident (fingerprint freed).
    run3_id, _ = _run(owner, worker, contract["id"])
    current = owner.get("/api/v1/incidents", params={"state": "OPEN"}).json()["items"]
    assert len(current) == 2
    assert {i["id"] for i in current}.isdisjoint({critical["id"], warning["id"]})
    assert all(i["current_run_id"] == run3_id for i in current)

    # Fixing the data auto-resolves both open incidents.
    csv.write_text(CLEAN_CSV)
    run4_id, run4 = _run(owner, worker, contract["id"])
    assert run4["summary_json"]["failed"] == 0
    open_incidents = owner.get("/api/v1/incidents", params={"state": "OPEN"}).json()["items"]
    assert open_incidents == []
    for inc in current:
        detail = owner.get(f"/api/v1/incidents/{inc['id']}").json()
        assert detail["incident"]["state"] == "RESOLVED"
        assert "Auto-resolved" in detail["incident"]["resolution_note"]
        assert detail["events"][-1]["event_type"] == "AUTO_RESOLVED"
        assert detail["events"][-1]["payload_safe_json"]["run_id"] == run4_id
    assert owner.get(f"/api/v1/assets/{asset['id']}").json()["health_status"] == "HEALTHY"


def test_webhook_channel_test_delivery_signing_and_dedup(
    owner: ApiClient, worker: WorkerHarness, files_root: Path, sink: WebhookSink
) -> None:
    created = owner.post(
        "/api/v1/notification-channels",
        json={
            "name": "ops-webhook",
            "type": "WEBHOOK",
            "config": {"url": sink.url},
            "secret": {"signing_secret": "top-secret-signing-key"},
        },
    )
    assert created.status_code == 201, created.text
    channel = created.json()
    assert channel["enabled"] is True and channel["config_safe_json"] == {"url": sink.url}
    assert "top-secret" not in owner.get("/api/v1/notification-channels").text

    # Webhook test endpoint delivers a signed sample payload.
    tested = owner.post(
        "/api/v1/webhooks/test", json={"url": sink.url, "signing_secret": "top-secret-signing-key"}
    )
    assert (
        tested.status_code == 200
        and tested.json()["ok"] is True
        and tested.json()["status_code"] == 200
    )
    test_req = sink.events("webhook.test")[-1]
    expected_sig = (
        "sha256=" + hmac.new(b"top-secret-signing-key", test_req["raw"], hashlib.sha256).hexdigest()
    )
    assert test_req["headers"]["x-datasentinel-signature"] == expected_sig
    assert test_req["headers"]["x-datasentinel-event"] == "webhook.test"
    assert test_req["headers"]["user-agent"].startswith("DataSentinel/")

    # Unsafe / invalid channel definitions are rejected.
    assert (
        owner.post(
            "/api/v1/notification-channels",
            json={"name": "bad1", "type": "WEBHOOK", "config": {"url": "ftp://example.com/x"}},
        ).status_code
        == 422
    )
    assert (
        owner.post(
            "/api/v1/notification-channels",
            json={
                "name": "bad2",
                "type": "WEBHOOK",
                "config": {"url": "http://169.254.169.254/latest"},
            },
        ).status_code
        == 422
    )
    assert (
        owner.post(
            "/api/v1/notification-channels",
            json={"name": "bad3", "type": "EMAIL", "config": {"recipients": ["not-an-email"]}},
        ).status_code
        == 422
    )
    assert (
        owner.post(
            "/api/v1/notification-channels",
            json={"name": "bad4", "type": "CARRIER_PIGEON", "config": {}},
        ).status_code
        == 422
    )
    assert (
        owner.post(
            "/api/v1/notification-channels",
            json={
                "name": "ops-webhook",
                "type": "EMAIL",
                "config": {"recipients": ["ops@example.com"]},
            },
        ).status_code
        == 409
    )

    _csv, asset, contract = _setup(owner, worker, files_root, DIRTY_CSV)
    _run(owner, worker, contract["id"])
    # One incident.opened delivery per incident; payload is sanitized and signed.
    opened = sink.events("incident.opened")
    assert len(opened) == 2
    for req in opened:
        body = req["body"]
        expected = (
            "sha256=" + hmac.new(b"top-secret-signing-key", req["raw"], hashlib.sha256).hexdigest()
        )
        assert req["headers"]["x-datasentinel-signature"] == expected
        assert req["headers"]["x-datasentinel-event"] == "incident.opened"
        assert set(body["incident"]) >= {
            "id",
            "title",
            "state",
            "severity",
            "check_key",
            "asset",
            "observed",
            "expected",
            "explanation",
            "url",
            "occurrences",
        }
        assert body["incident"]["url"].startswith("http://testserver/incidents/")
        assert "top-secret" not in req["raw"].decode()
        assert "raw_rows" not in req["raw"].decode()

    deliveries = owner.get("/api/v1/notification-deliveries").json()["items"]
    assert len(deliveries) == 2
    assert all(
        d["status"] == "SENT" and d["attempt_count"] == 1 and d["event_type"] == "OPENED"
        for d in deliveries
    )
    delivery_by_incident = {d["incident_id"]: d["id"] for d in deliveries}
    for req in opened:
        incident_id = req["body"]["incident"]["id"]
        assert req["headers"]["x-datasentinel-delivery"] == delivery_by_incident[incident_id]

    # Recurrence of the same incident does not spam the channel.
    _run(owner, worker, contract["id"])
    assert len(sink.events("incident.opened")) == 2
    assert len(owner.get("/api/v1/notification-deliveries").json()["items"]) == 2

    # Disabled channels receive nothing.
    disabled = owner.patch(
        f"/api/v1/notification-channels/{channel['id']}", json={"enabled": False}
    )
    assert disabled.status_code == 200 and disabled.json()["enabled"] is False
    # New incident on a fresh contract while channel disabled -> no new delivery.
    contract2 = owner.post(
        "/api/v1/contracts", json={"asset_id": asset["id"], "name": "orders-2", "yaml": DEFECT_YAML}
    ).json()
    _run(owner, worker, contract2["id"])
    # Existing open incidents recur (same fingerprints per asset+check), so no new OPENED; clear them first by fixing data.
    # Resolve all open incidents manually, then fail again with channel disabled.
    for inc in owner.get("/api/v1/incidents", params={"state": "OPEN"}).json()["items"]:
        owner.post(f"/api/v1/incidents/{inc['id']}/resolve", json={"note": "closing"})
    _run(owner, worker, contract2["id"])
    assert len(sink.events("incident.opened")) == 2
    assert len(owner.get("/api/v1/notification-deliveries").json()["items"]) == 2

    # Delete channel.
    assert owner.delete(f"/api/v1/notification-channels/{channel['id']}").status_code == 204
    assert owner.delete(f"/api/v1/notification-channels/{channel['id']}").status_code == 404
    assert owner.get("/api/v1/notification-channels").json()["items"] == []


def test_notification_channel_update_rename_reconfigure_rotate_and_clear_secret(
    owner: ApiClient, sink: WebhookSink
) -> None:
    old_secret = "webhook-old-signing-secret"
    created = owner.post(
        "/api/v1/notification-channels",
        json={
            "name": "ops-primary",
            "type": "WEBHOOK",
            "config": {"url": sink.url},
            "secret": {"signing_secret": old_secret},
        },
    )
    assert created.status_code == 201, created.text
    channel = created.json()
    channel_id = channel["id"]

    # PATCH still requires CSRF for session auth.
    assert (
        owner.request(
            "PATCH",
            f"/api/v1/notification-channels/{channel_id}",
            json={"enabled": False},
            csrf=False,
        ).status_code
        == 403
    )

    # Empty body and identical values are no-ops that emit no audit event.
    assert owner.patch(f"/api/v1/notification-channels/{channel_id}", json={}).json() == channel
    assert (
        owner.patch(
            f"/api/v1/notification-channels/{channel_id}", json={"name": " ops-primary "}
        ).json()
        == channel
    )
    audit_url = "/api/v1/audit-events?limit=100"
    assert not [
        e
        for e in owner.get(audit_url).json()["items"]
        if e["action"] == "notification_channel.updated"
    ]

    # Partial update: trim the name, leave config and stored secret untouched.
    renamed = owner.patch(
        f"/api/v1/notification-channels/{channel_id}", json={"name": "  ops-renamed  "}
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "ops-renamed"
    assert renamed.json()["config_safe_json"] == {"url": sink.url}
    sink.requests.clear()
    tested = owner.post(f"/api/v1/notification-channels/{channel_id}/test")
    assert tested.status_code == 200 and tested.json()["ok"] is True
    rename_req = sink.events("webhook.test")[-1]
    assert rename_req["headers"]["x-datasentinel-signature"] == (
        "sha256=" + hmac.new(old_secret.encode(), rename_req["raw"], hashlib.sha256).hexdigest()
    )

    # Replacing config validates SSRF/URL rules and keeps the existing secret.
    edited_url = f"{sink.url}?target=edited"
    reconfigured = owner.patch(
        f"/api/v1/notification-channels/{channel_id}", json={"config": {"url": edited_url}}
    )
    assert reconfigured.status_code == 200, reconfigured.text
    assert reconfigured.json()["config_safe_json"] == {"url": edited_url}
    sink.requests.clear()
    tested = owner.post(f"/api/v1/notification-channels/{channel_id}/test")
    assert tested.status_code == 200 and tested.json()["ok"] is True
    edited_req = sink.events("webhook.test")[-1]
    assert "/hook?target=edited" in edited_req["path"]
    assert edited_req["headers"]["x-datasentinel-signature"] == (
        "sha256=" + hmac.new(old_secret.encode(), edited_req["raw"], hashlib.sha256).hexdigest()
    )

    # Rotate then clear the stored signing secret; plaintext never appears in responses/audit.
    rotated_secret = "webhook-rotated-signing-secret"
    rotated = owner.patch(
        f"/api/v1/notification-channels/{channel_id}",
        json={"secret": {"signing_secret": rotated_secret}},
    )
    assert rotated.status_code == 200 and rotated_secret not in rotated.text
    sink.requests.clear()
    tested = owner.post(f"/api/v1/notification-channels/{channel_id}/test")
    assert tested.status_code == 200 and tested.json()["ok"] is True
    rotated_req = sink.events("webhook.test")[-1]
    assert rotated_req["headers"]["x-datasentinel-signature"] == (
        "sha256="
        + hmac.new(rotated_secret.encode(), rotated_req["raw"], hashlib.sha256).hexdigest()
    )
    cleared = owner.patch(f"/api/v1/notification-channels/{channel_id}", json={"secret": None})
    assert cleared.status_code == 200, cleared.text
    sink.requests.clear()
    tested = owner.post(f"/api/v1/notification-channels/{channel_id}/test")
    assert tested.status_code == 200 and tested.json()["ok"] is True
    assert "x-datasentinel-signature" not in sink.events("webhook.test")[-1]["headers"]

    # Enable/disable through the same partial update endpoint.
    disabled = owner.patch(f"/api/v1/notification-channels/{channel_id}", json={"enabled": False})
    assert disabled.status_code == 200 and disabled.json()["enabled"] is False
    same = owner.patch(f"/api/v1/notification-channels/{channel_id}", json={"enabled": False})
    assert same.status_code == 200 and same.json()["enabled"] is False
    enabled = owner.patch(f"/api/v1/notification-channels/{channel_id}", json={"enabled": True})
    assert enabled.status_code == 200 and enabled.json()["enabled"] is True

    events = [
        e
        for e in owner.get(audit_url).json()["items"]
        if e["action"] == "notification_channel.updated"
    ]
    assert [e["metadata_safe_json"] for e in reversed(events)] == [
        {"changes": {"name": {"from": "ops-primary", "to": "ops-renamed"}}},
        {"changes": {"config": {"changed_keys": ["url"]}}},
        {"changes": {"secret": "rotated"}},
        {"changes": {"secret": "cleared"}},
        {"changes": {"enabled": {"from": True, "to": False}}},
        {"changes": {"enabled": {"from": False, "to": True}}},
    ]
    audit_text = owner.get(audit_url).text
    assert old_secret not in audit_text
    assert rotated_secret not in audit_text
    assert sink.url not in audit_text

    # Unknown fields (including immutable type), invalid values, conflicts and 404s.
    unknown = owner.patch(f"/api/v1/notification-channels/{channel_id}", json={"type": "EMAIL"})
    assert unknown.status_code == 422
    assert unknown.json()["error"]["code"] == "request_validation_failed"
    assert (
        owner.patch(f"/api/v1/notification-channels/{channel_id}", json={"name": "   "}).status_code
        == 422
    )
    assert (
        owner.patch(
            f"/api/v1/notification-channels/{channel_id}", json={"enabled": None}
        ).status_code
        == 422
    )
    assert (
        owner.patch(
            f"/api/v1/notification-channels/{channel_id}",
            json={"config": {"url": "http://169.254.169.254/latest"}},
        ).status_code
        == 422
    )
    assert (
        owner.patch(
            f"/api/v1/notification-channels/{channel_id}",
            json={"secret": {"signing_secret": "x" * 513}},
        ).status_code
        == 422
    )
    assert (
        owner.patch(
            f"/api/v1/notification-channels/{channel_id}",
            json={"secret": {"unexpected": "value"}},
        ).status_code
        == 422
    )
    other = owner.post(
        "/api/v1/notification-channels",
        json={"name": "ops-other", "type": "WEBHOOK", "config": {"url": sink.url}},
    )
    assert other.status_code == 201, other.text
    conflict = owner.patch(
        f"/api/v1/notification-channels/{channel_id}", json={"name": "ops-other"}
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "conflict"
    assert owner.get(f"/api/v1/notification-channels/{channel_id}").json()["name"] == "ops-renamed"
    missing = owner.patch(
        "/api/v1/notification-channels/00000000-0000-0000-0000-000000000000",
        json={"enabled": False},
    )
    assert missing.status_code == 404
    assert (
        owner.get("/api/v1/notification-channels/00000000-0000-0000-0000-000000000000").status_code
        == 404
    )

    # Provider-specific updates: PagerDuty routing key rotation and config clearing.
    pd_old = "pagerduty-old-routing-key"
    pd = owner.post(
        "/api/v1/notification-channels",
        json={
            "name": "pd-update",
            "type": "PAGERDUTY",
            "config": {"events_url": sink.url},
            "secret": {"routing_key": pd_old},
        },
    )
    assert pd.status_code == 201, pd.text
    pd_id = pd.json()["id"]
    pd_edited_url = f"{sink.url}?pd=edited"
    pd_config = owner.patch(
        f"/api/v1/notification-channels/{pd_id}", json={"config": {"events_url": pd_edited_url}}
    )
    assert pd_config.status_code == 200, pd_config.text
    sink.requests.clear()
    tested = owner.post(f"/api/v1/notification-channels/{pd_id}/test")
    assert tested.status_code == 200 and tested.json()["ok"] is True
    pd_req = sink.events()[-1]
    assert "/hook?pd=edited" in pd_req["path"]
    assert pd_req["body"]["routing_key"] == pd_old
    pd_new = "pagerduty-rotated-routing-key"
    pd_rotated = owner.patch(
        f"/api/v1/notification-channels/{pd_id}", json={"secret": {"routing_key": pd_new}}
    )
    assert pd_rotated.status_code == 200 and pd_new not in pd_rotated.text
    sink.requests.clear()
    tested = owner.post(f"/api/v1/notification-channels/{pd_id}/test")
    assert tested.status_code == 200 and tested.json()["ok"] is True
    assert sink.events()[-1]["body"]["routing_key"] == pd_new
    assert (
        owner.patch(f"/api/v1/notification-channels/{pd_id}", json={"secret": None}).status_code
        == 422
    )
    assert pd_new not in owner.get(audit_url).text
    cleared_config = owner.patch(f"/api/v1/notification-channels/{pd_id}", json={"config": {}})
    assert cleared_config.status_code == 200 and cleared_config.json()["config_safe_json"] == {}

    # Email updates normalize recipients and reject secrets.
    email = owner.post(
        "/api/v1/notification-channels",
        json={
            "name": "email-update",
            "type": "EMAIL",
            "config": {"recipients": ["ops@example.com"]},
        },
    )
    assert email.status_code == 201, email.text
    email_id = email.json()["id"]
    updated_email = owner.patch(
        f"/api/v1/notification-channels/{email_id}",
        json={"config": {"recipients": "OnCall@Example.com, ops@example.com"}},
    )
    assert updated_email.status_code == 200, updated_email.text
    assert updated_email.json()["config_safe_json"] == {
        "recipients": ["oncall@example.com", "ops@example.com"]
    }
    assert (
        owner.patch(
            f"/api/v1/notification-channels/{email_id}", json={"secret": {"signing_secret": "x"}}
        ).status_code
        == 422
    )
    assert (
        owner.post(
            "/api/v1/notification-channels",
            json={
                "name": "email-with-secret",
                "type": "EMAIL",
                "config": {"recipients": ["ops@example.com"]},
                "secret": {"x": "nope"},
            },
        ).status_code
        == 422
    )

    # ANALYST is denied; API keys need notifications:write and notification APIs respect scopes.
    created_analyst = owner.post(
        "/api/v1/members",
        json={
            "email": "channel-analyst@example.com",
            "display_name": "Channel Analyst",
            "password": "channel-analyst-password",
            "role": "ANALYST",
        },
    )
    assert created_analyst.status_code == 201, created_analyst.text
    with TestClient(owner.tc.app) as analyst_tc:
        analyst = ApiClient(analyst_tc)
        analyst.login("channel-analyst@example.com", "channel-analyst-password")
        denied = analyst.patch(
            f"/api/v1/notification-channels/{channel_id}", json={"name": "hijacked"}
        )
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "permission_denied"
    read_key = owner.post(
        "/api/v1/api-keys",
        json={"name": "channel-reader", "role": "OWNER", "scopes": ["notifications:read"]},
    )
    assert read_key.status_code == 201, read_key.text
    with TestClient(owner.tc.app) as key_tc:
        denied_key = key_tc.patch(
            f"/api/v1/notification-channels/{channel_id}",
            headers={"Authorization": f"Bearer {read_key.json()['secret']}"},
            json={"name": "key-denied"},
        )
        assert denied_key.status_code == 403
        readable = key_tc.get(
            f"/api/v1/notification-channels/{channel_id}",
            headers={"Authorization": f"Bearer {read_key.json()['secret']}"},
        )
        assert readable.status_code == 200 and readable.json()["name"] == "ops-renamed"
    write_key = owner.post(
        "/api/v1/api-keys",
        json={
            "name": "channel-writer",
            "role": "OWNER",
            "scopes": ["notifications:write", "notifications:read"],
        },
    )
    assert write_key.status_code == 201, write_key.text
    with TestClient(owner.tc.app) as key_tc:
        ok = key_tc.patch(
            f"/api/v1/notification-channels/{channel_id}",
            headers={"Authorization": f"Bearer {write_key.json()['secret']}"},
            json={"name": "key-renamed"},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["name"] == "key-renamed"


def test_notification_channel_update_rolls_back_when_audit_write_fails(
    owner: ApiClient, worker: WorkerHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = owner.post(
        "/api/v1/notification-channels",
        json={
            "name": "rollback-channel",
            "type": "WEBHOOK",
            "config": {"url": "http://127.0.0.1:9/rollback"},
        },
    )
    assert created.status_code == 201, created.text
    channel_id = created.json()["id"]
    me = owner.get("/api/v1/auth/me").json()
    principal = Principal(
        organization_id=me["organization"]["id"],
        organization_slug=me["organization"]["slug"],
        user_id=me["user_id"],
        email=me["email"],
        display_name=me["display_name"],
        role=me["role"],
        auth_type=me["auth_type"],
    )

    def fail_audit(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("injected audit failure")

    # Fail after repo.update_channel has flushed the changed row but before commit.
    monkeypatch.setattr("datasentinel_application.notifications.audit", fail_audit)
    repo = worker._repo()
    try:
        service = NotificationService(
            repo,
            worker.cipher,
            worker.settings,
            outbound_http=worker.outbound_http,
            email_sender=worker.email_sender,
        )
        with pytest.raises(RuntimeError, match="injected audit failure"):
            service.update_channel(
                principal, channel_id, {"name": "must-roll-back", "enabled": False}
            )
        repo.rollback()
    finally:
        repo.close()

    reloaded = owner.get(f"/api/v1/notification-channels/{channel_id}")
    assert reloaded.status_code == 200
    assert reloaded.json()["name"] == "rollback-channel"
    assert reloaded.json()["enabled"] is True
    audit_items = owner.get("/api/v1/audit-events", params={"limit": 200}).json()["items"]
    assert not any(
        e["action"] == "notification_channel.updated" and e["target_id"] == channel_id
        for e in audit_items
    )


def test_notification_channel_optimistic_concurrency_versions(
    owner: ApiClient,
) -> None:
    created = owner.post(
        "/api/v1/notification-channels",
        json={
            "name": "versioned-channel",
            "type": "WEBHOOK",
            "config": {"url": "http://127.0.0.1:9/versioned"},
        },
    )
    assert created.status_code == 201, created.text
    channel = created.json()
    assert channel["version"] == 1 and channel["circuit_open_until"] is None
    channel_id = channel["id"]

    updated = owner.patch(
        f"/api/v1/notification-channels/{channel_id}",
        json={"expected_version": 1, "name": "versioned-v2"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["version"] == 2 and updated.json()["name"] == "versioned-v2"
    stale = owner.patch(
        f"/api/v1/notification-channels/{channel_id}",
        json={"expected_version": 1, "name": "stale-writer"},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "conflict"
    assert owner.get(f"/api/v1/notification-channels/{channel_id}").json()["name"] == "versioned-v2"

    # A no-op still checks version and otherwise neither bumps version nor audits.
    conflict_noop = owner.patch(
        f"/api/v1/notification-channels/{channel_id}",
        json={"expected_version": 1, "name": "versioned-v2"},
    )
    assert conflict_noop.status_code == 409
    noop = owner.patch(
        f"/api/v1/notification-channels/{channel_id}",
        json={"expected_version": 2, "name": "versioned-v2"},
    )
    assert noop.status_code == 200 and noop.json()["version"] == 2
    assert (
        owner.patch(
            f"/api/v1/notification-channels/{channel_id}",
            json={"expected_version": True, "name": "bad"},
        ).status_code
        == 422
    )


def test_notification_circuit_breaker_opens_fast_fails_and_recovers(
    owner: ApiClient, worker: WorkerHarness, files_root: Path, sink: WebhookSink
) -> None:
    created = owner.post(
        "/api/v1/notification-channels",
        json={
            "name": "breaker-webhook",
            "type": "WEBHOOK",
            "config": {"url": sink.url},
        },
    )
    assert created.status_code == 201, created.text
    channel_id = created.json()["id"]
    worker.settings = worker.settings.model_copy(
        update={
            "notification_circuit_breaker_threshold": 2,
            "notification_circuit_breaker_cooldown_seconds": 60,
        }
    )
    sink.default_status = 500
    _csv, _asset, contract = _setup(owner, worker, files_root, DIRTY_CSV)
    _run(owner, worker, contract["id"])
    # Two failing incidents each made one attempt -> threshold 2 opens the breaker.
    opened_channel = owner.get(f"/api/v1/notification-channels/{channel_id}").json()
    assert opened_channel["circuit_open_until"] is not None
    deliveries = [
        d
        for d in owner.get("/api/v1/notification-deliveries", params={"limit": 200}).json()["items"]
        if d["channel_id"] == channel_id
    ]
    assert len(deliveries) == 2 and all(d["status"] == "PENDING" for d in deliveries)
    target = deliveries[0]
    before_requests = len(sink.requests)
    assert worker.deliver(target["id"]) == "circuit_open"
    assert len(sink.requests) == before_requests  # no outbound call while open
    failed = next(
        d
        for d in owner.get("/api/v1/notification-deliveries", params={"limit": 200}).json()["items"]
        if d["id"] == target["id"]
    )
    assert failed["status"] == "FAILED" and "circuit breaker" in (failed["last_error"] or "")

    # Move the open-until into the past -> half-open probe is allowed.
    engine = owner.tc.app.state.engine
    with engine.begin() as conn:
        conn.execute(
            update(NotificationChannelRow)
            .where(NotificationChannelRow.id == channel_id)
            .values(circuit_open_until=datetime.now(UTC) - timedelta(seconds=1))
        )
    sink.default_status = 200
    retried = owner.post(f"/api/v1/notification-deliveries/{target['id']}/retry")
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "PENDING" and retried.json()["attempt_count"] == 0
    worker.drain()
    recovered = next(
        d
        for d in owner.get("/api/v1/notification-deliveries", params={"limit": 200}).json()["items"]
        if d["id"] == target["id"]
    )
    assert recovered["status"] == "SENT" and recovered["attempt_count"] == 1
    closed_channel = owner.get(f"/api/v1/notification-channels/{channel_id}").json()
    assert closed_channel["circuit_open_until"] is None
    # Only failed deliveries can be retried; missing delivery is 404.
    assert owner.post(f"/api/v1/notification-deliveries/{target['id']}/retry").status_code == 409
    assert (
        owner.post(
            "/api/v1/notification-deliveries/00000000-0000-4000-8000-000000000000/retry"
        ).status_code
        == 404
    )
    audit_actions = [
        e["action"]
        for e in owner.get("/api/v1/audit-events", params={"limit": 200}).json()["items"]
    ]
    assert "notification_delivery.retried" in audit_actions


def test_notification_outbound_carries_w3c_traceparent(
    owner: ApiClient, worker: WorkerHarness, files_root: Path, sink: WebhookSink
) -> None:
    created = owner.post(
        "/api/v1/notification-channels",
        json={"name": "trace-hook", "type": "WEBHOOK", "config": {"url": sink.url}},
    )
    assert created.status_code == 201, created.text
    _csv, _asset, contract = _setup(owner, worker, files_root, DIRTY_CSV)
    accepted = owner.post(f"/api/v1/contracts/{contract['id']}/runs")
    assert accepted.status_code == 202
    traceparent = "00-" + "a" * 32 + "-" + "b" * 16 + "-01"
    with bind_traceparent(traceparent):
        worker.drain()
    opened = sink.events("incident.opened")
    assert opened and all(req["headers"]["traceparent"] == traceparent for req in opened)


def test_notification_retries_permanent_failures_and_email(
    owner: ApiClient, worker: WorkerHarness, files_root: Path, sink: WebhookSink
) -> None:
    # Channel whose endpoint returns 500 twice, then 200.
    flaky = owner.post(
        "/api/v1/notification-channels",
        json={"name": "flaky", "type": "WEBHOOK", "config": {"url": sink.url}},
    ).json()
    _csv, _asset, contract = _setup(owner, worker, files_root, DIRTY_CSV)
    sink.responses = [500, 500, 500, 200, 200, 200]
    _run(owner, worker, contract["id"])  # first attempt (500) handled inside drain
    deliveries = [
        d
        for d in owner.get("/api/v1/notification-deliveries", params={"limit": 200}).json()["items"]
        if d["channel_id"] == flaky["id"]
    ]
    assert len(deliveries) == 2
    delivery = deliveries[0]
    assert (
        delivery["status"] == "PENDING"
        and delivery["attempt_count"] == 1
        and "HTTP 500" in (delivery["last_error"] or "")
    )
    # Second manual attempt -> retryable again (10s base + jitter).
    with pytest.raises(DeliveryRetryableError) as second_retry:
        worker.deliver(delivery["id"])
    assert 10.0 <= second_retry.value.retry_after_seconds < 11.0
    # Third attempt succeeds.
    assert worker.deliver(delivery["id"]) == "sent"
    final = next(
        d
        for d in owner.get("/api/v1/notification-deliveries", params={"limit": 200}).json()["items"]
        if d["id"] == delivery["id"]
    )
    assert (
        final["status"] == "SENT"
        and final["attempt_count"] == 3
        and final["last_error"] is None
        and final["sent_at"]
    )
    # Already-sent delivery is skipped on duplicate task delivery.
    assert worker.deliver(delivery["id"]) == "skipped_sent"

    # Channel that always returns 400 fails permanently on first attempt.
    owner.patch(f"/api/v1/notification-channels/{flaky['id']}", json={"enabled": False})
    permanent = owner.post(
        "/api/v1/notification-channels",
        json={"name": "permanent-4xx", "type": "WEBHOOK", "config": {"url": sink.url}},
    ).json()
    for inc in owner.get("/api/v1/incidents", params={"state": "OPEN"}).json()["items"]:
        owner.post(f"/api/v1/incidents/{inc['id']}/resolve", json={"note": "reset"})
    sink.responses = []
    sink.default_status = 400
    _run(owner, worker, contract["id"])
    failed = [
        d
        for d in owner.get("/api/v1/notification-deliveries", params={"limit": 200}).json()["items"]
        if d["channel_id"] == permanent["id"]
    ]
    assert failed and all(d["status"] == "FAILED" for d in failed)
    assert all(d["attempt_count"] == 1 and "HTTP 400" in (d["last_error"] or "") for d in failed)

    # Channel that always returns 500 is marked FAILED after 3 attempts.
    owner.patch(f"/api/v1/notification-channels/{permanent['id']}", json={"enabled": False})
    always500 = owner.post(
        "/api/v1/notification-channels",
        json={"name": "always-500", "type": "WEBHOOK", "config": {"url": sink.url}},
    ).json()
    for inc in owner.get("/api/v1/incidents", params={"state": "OPEN"}).json()["items"]:
        owner.post(f"/api/v1/incidents/{inc['id']}/resolve", json={"note": "reset"})
    sink.default_status = 500
    _run(owner, worker, contract["id"])
    d500 = next(
        d
        for d in owner.get("/api/v1/notification-deliveries", params={"limit": 200}).json()["items"]
        if d["channel_id"] == always500["id"]
    )
    # drain performed attempt 1; two more manual attempts reach the cap.
    with pytest.raises(DeliveryRetryableError) as retry_exc:
        worker.deliver(d500["id"])
    assert 10.0 <= retry_exc.value.retry_after_seconds < 11.0
    assert worker.deliver(d500["id"]) == "failed"
    final500 = next(
        d
        for d in owner.get("/api/v1/notification-deliveries", params={"limit": 200}).json()["items"]
        if d["id"] == d500["id"]
    )
    assert (
        final500["status"] == "FAILED"
        and final500["attempt_count"] == 3
        and "HTTP 500" in (final500["last_error"] or "")
    )

    # Email channel: SMTP is not configured in tests -> delivery fails safely without crashing.
    owner.patch(f"/api/v1/notification-channels/{always500['id']}", json={"enabled": False})
    email = owner.post(
        "/api/v1/notification-channels",
        json={
            "name": "email-ops",
            "type": "EMAIL",
            "config": {"recipients": ["ops@example.com", "oncall@example.com"]},
        },
    )
    assert email.status_code == 201
    assert email.json()["config_safe_json"] == {
        "recipients": ["ops@example.com", "oncall@example.com"]
    }
    for inc in owner.get("/api/v1/incidents", params={"state": "OPEN"}).json()["items"]:
        owner.post(f"/api/v1/incidents/{inc['id']}/resolve", json={"note": "reset"})
    _run(owner, worker, contract["id"])
    email_delivery = next(
        d
        for d in owner.get("/api/v1/notification-deliveries", params={"limit": 200}).json()["items"]
        if d["channel_id"] == email.json()["id"]
    )
    assert email_delivery["status"] == "FAILED"
    assert "SMTP" in (email_delivery["last_error"] or "")
    time.sleep(0.05)


def test_slack_teams_pagerduty_channels_and_test_endpoint(
    owner: ApiClient, worker: WorkerHarness, files_root: Path, sink: WebhookSink
) -> None:
    slack = owner.post(
        "/api/v1/notification-channels",
        json={"name": "slack-ops", "type": "SLACK", "config": {"url": sink.url}},
    )
    assert slack.status_code == 201, slack.text
    assert slack.json()["type"] == "SLACK"
    assert slack.json()["config_safe_json"] == {"url": sink.url}

    teams = owner.post(
        "/api/v1/notification-channels",
        json={"name": "teams-ops", "type": "TEAMS", "config": {"url": sink.url}},
    )
    assert teams.status_code == 201, teams.text
    assert teams.json()["type"] == "TEAMS"

    pd_secret = "pd-routing-secret-key-123"
    pagerduty = owner.post(
        "/api/v1/notification-channels",
        json={
            "name": "pagerduty-oncall",
            "type": "PAGERDUTY",
            "config": {"events_url": sink.url},
            "secret": {"routing_key": pd_secret},
        },
    )
    assert pagerduty.status_code == 201, pagerduty.text
    assert pagerduty.json()["config_safe_json"] == {"events_url": sink.url}
    assert pd_secret not in owner.get("/api/v1/notification-channels").text
    assert pd_secret not in owner.get("/api/v1/audit-events").text

    # Reject unsafe or malformed provider definitions.
    bad = [
        {"name": "bad-slack", "type": "SLACK", "config": {"url": "http://169.254.169.254/x"}},
        {"name": "bad-teams", "type": "TEAMS", "config": {"url": "ftp://example.com/x"}},
        {
            "name": "bad-slack-secret",
            "type": "SLACK",
            "config": {"url": sink.url},
            "secret": {"x": "y"},
        },
        {"name": "bad-pd1", "type": "PAGERDUTY", "config": {"routing_key": "leaky"}},
        {"name": "bad-pd2", "type": "PAGERDUTY", "config": {"events_url": sink.url}},
        {
            "name": "bad-pd3",
            "type": "PAGERDUTY",
            "config": {"events_url": "ftp://events.example/x"},
            "secret": {"routing_key": "k"},
        },
        {
            "name": "bad-pd4",
            "type": "PAGERDUTY",
            "config": {},
            "secret": {"routing_key": "k", "other": "nope"},
        },
    ]
    for body in bad:
        resp = owner.post("/api/v1/notification-channels", json=body)
        assert resp.status_code == 422, (body["name"], resp.status_code, resp.text)

    # Test each channel through the stored-config endpoint (no secrets needed in request).
    for channel in (slack.json(), teams.json(), pagerduty.json()):
        tested = owner.post(f"/api/v1/notification-channels/{channel['id']}/test")
        assert tested.status_code == 200, tested.text
        assert tested.json()["ok"] is True, tested.text
    test_requests = list(sink.requests)
    assert len(test_requests) == 3
    slack_req = next(r for r in test_requests if "blocks" in r["body"])
    teams_req = next(r for r in test_requests if r["body"].get("type") == "message")
    pd_req = next(r for r in test_requests if r["body"].get("event_action") == "trigger")
    assert slack_req["body"]["text"] == "[WARNING] Test notification from DataSentinel"
    assert slack_req["body"]["blocks"][-1]["elements"][0]["text"]["text"] == (
        "Open in DataSentinel"
    )
    card = teams_req["body"]["attachments"][0]["content"]
    assert card["type"] == "AdaptiveCard"
    assert card["actions"][0]["url"].endswith("/settings?tab=notifications")
    pd_body = pd_req["body"]
    assert pd_body["routing_key"] == pd_secret
    assert pd_body["dedup_key"] == "00000000-0000-4000-8000-000000000000"
    assert pd_body["payload"]["severity"] == "warning"
    assert "Test notification from DataSentinel" in pd_body["payload"]["summary"]

    # Incident notifications fan out to all three providers with aggregate metadata only.
    sink.requests.clear()
    _csv, _asset, contract = _setup(owner, worker, files_root, DIRTY_CSV)
    _run(owner, worker, contract["id"])
    incidents = owner.get("/api/v1/incidents", params={"state": "OPEN"}).json()["items"]
    assert len(incidents) == 2
    assert len(sink.requests) == 6
    by_body = {"slack": [], "teams": [], "pagerduty": []}
    for req in sink.requests:
        body = req["body"]
        if "blocks" in body:
            by_body["slack"].append(body)
        elif body.get("type") == "message":
            by_body["teams"].append(body)
        else:
            by_body["pagerduty"].append(body)
    assert {len(v) for v in by_body.values()} == {2}
    for body in by_body["slack"]:
        assert body["text"].startswith(("[CRITICAL] ", "[WARNING] "))
        assert "orders.csv" in str(body)
    for body in by_body["teams"]:
        assert "orders.csv" in str(body)
        assert body["attachments"][0]["content"]["actions"][0]["url"].startswith(
            "http://testserver/incidents/"
        )
    incident_ids = {i["id"] for i in incidents}
    assert {b["dedup_key"] for b in by_body["pagerduty"]} == incident_ids
    for body in by_body["pagerduty"]:
        assert body["routing_key"] == pd_secret
        assert "orders.csv" in body["payload"]["source"]
        assert body["links"][0]["href"].endswith(f"/incidents/{body['dedup_key']}")
        assert "raw_rows" not in json.dumps(body["payload"]["custom_details"])

    deliveries = [
        d
        for d in owner.get("/api/v1/notification-deliveries", params={"limit": 200}).json()["items"]
        if d["channel_id"] in {slack.json()["id"], teams.json()["id"], pagerduty.json()["id"]}
    ]
    assert len(deliveries) == 6
    assert all(d["status"] == "SENT" and d["attempt_count"] == 1 for d in deliveries)
    assert pd_secret not in owner.get("/api/v1/notification-deliveries").text

    # Disable the other providers; PagerDuty 4xx is permanent.
    owner.patch(f"/api/v1/notification-channels/{slack.json()['id']}", json={"enabled": False})
    owner.patch(f"/api/v1/notification-channels/{teams.json()['id']}", json={"enabled": False})
    for inc in incidents:
        owner.post(f"/api/v1/incidents/{inc['id']}/resolve", json={"note": "reset"})
    sink.requests.clear()
    sink.default_status = 400
    _run(owner, worker, contract["id"])
    pd_failed = [
        d
        for d in owner.get("/api/v1/notification-deliveries", params={"limit": 200}).json()["items"]
        if d["channel_id"] == pagerduty.json()["id"]
    ]
    assert len(pd_failed) == 4  # 2 SENT + 2 FAILED
    failed = [d for d in pd_failed if d["status"] == "FAILED"]
    assert len(failed) == 2
    assert all(
        "PagerDuty rejected the notification with HTTP 400" in (d["last_error"] or "")
        for d in failed
    )
    assert pd_secret not in owner.get("/api/v1/notification-deliveries").text


def test_slack_interactive_acknowledge_and_resolve(
    owner: ApiClient, worker: WorkerHarness, files_root: Path, sink: WebhookSink
) -> None:
    import hashlib
    import hmac
    import time as time_module
    import urllib.parse

    signing_secret = "slack-app-signing-secret"
    interactive = owner.post(
        "/api/v1/notification-channels",
        json={
            "name": "slack-interactive",
            "type": "SLACK",
            "config": {"url": sink.url},
            "secret": {"signing_secret": signing_secret},
        },
    )
    assert interactive.status_code == 201, interactive.text
    assert signing_secret not in owner.get("/api/v1/notification-channels").text

    plain = owner.post(
        "/api/v1/notification-channels",
        json={"name": "slack-plain", "type": "SLACK", "config": {"url": sink.url}},
    )
    assert plain.status_code == 201, plain.text

    _csv, _asset, contract = _setup(owner, worker, files_root, DIRTY_CSV)
    _run(owner, worker, contract["id"])
    incidents = owner.get("/api/v1/incidents", params={"state": "OPEN"}).json()["items"]
    assert len(incidents) == 2
    incident_id = incidents[0]["id"]

    slack_bodies = [
        r["body"] for r in sink.requests if isinstance(r["body"], dict) and "blocks" in r["body"]
    ]
    assert len(slack_bodies) == 4  # 2 incidents x 2 channels
    with_actions = [
        b
        for b in slack_bodies
        if any(
            e.get("action_id") == "datasentinel_acknowledge"
            for block in b["blocks"]
            if block["type"] == "actions"
            for e in block["elements"]
        )
    ]
    assert len(with_actions) == 2
    assert all(signing_secret not in json.dumps(b) for b in slack_bodies)

    def post_interaction(value: str, *, secret: str = signing_secret) -> Any:
        payload = json.dumps(
            {
                "type": "block_actions",
                "user": {"id": "U12345"},
                "actions": [{"action_id": "datasentinel_x", "value": value}],
            }
        )
        body = urllib.parse.urlencode({"payload": payload}).encode()
        ts = str(int(time_module.time()))
        derived = (
            "v0="
            + hmac.new(secret.encode(), f"v0:{ts}:".encode() + body, hashlib.sha256).hexdigest()
        )
        with TestClient(owner.tc.app) as fresh:
            return fresh.post(
                "/api/v1/integrations/slack/interactions",
                content=body,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "X-Slack-Request-Timestamp": ts,
                    "X-Slack-Signature": derived,
                },
            )

    bad = post_interaction(f"ack:{incident_id}", secret="wrong-secret")
    assert bad.status_code == 401

    acked = post_interaction(f"ack:{incident_id}")
    assert acked.status_code == 200, acked.text
    assert "acknowledged via Slack" in acked.json()["text"]
    detail = owner.get(f"/api/v1/incidents/{incident_id}").json()
    assert detail["incident"]["state"] == "ACKNOWLEDGED"
    assert detail["events"][-1]["actor_id"] == "slack:U12345"
    assert "Ack via Slack" not in json.dumps(detail)
    assert any(
        "Acknowledged via Slack by U12345" in (e["payload_safe_json"].get("note") or "")
        for e in detail["events"]
    )

    # Re-acknowledging is a friendly no-op response, not an error.
    again = post_interaction(f"ack:{incident_id}")
    assert again.status_code == 200 and "already acknowledged" in again.json()["text"]

    resolved = post_interaction(f"resolve:{incident_id}")
    assert resolved.status_code == 200, resolved.text
    assert "resolved via Slack" in resolved.json()["text"]
    detail = owner.get(f"/api/v1/incidents/{incident_id}").json()
    assert detail["incident"]["state"] == "RESOLVED"
    assert "Resolved via Slack by U12345" in detail["incident"]["resolution_note"]
    assert signing_secret not in json.dumps(detail)


def test_teams_interactive_actions_via_bridge_token(
    owner: ApiClient, worker: WorkerHarness, files_root: Path, sink: WebhookSink
) -> None:
    action_token = "teams-flow-action-token"
    interactive = owner.post(
        "/api/v1/notification-channels",
        json={
            "name": "teams-interactive",
            "type": "TEAMS",
            "config": {"url": sink.url},
            "secret": {"action_token": action_token},
        },
    )
    assert interactive.status_code == 201, interactive.text
    assert action_token not in owner.get("/api/v1/notification-channels").text
    # Unknown secret keys are rejected for TEAMS.
    assert (
        owner.post(
            "/api/v1/notification-channels",
            json={
                "name": "teams-bad-secret",
                "type": "TEAMS",
                "config": {"url": sink.url},
                "secret": {"signing_secret": "nope"},
            },
        ).status_code
        == 422
    )

    _csv, _asset, contract = _setup(owner, worker, files_root, DIRTY_CSV)
    _run(owner, worker, contract["id"])
    incidents = owner.get("/api/v1/incidents", params={"state": "OPEN"}).json()["items"]
    assert len(incidents) == 2
    incident_id = incidents[0]["id"]

    teams_bodies = [
        r["body"]
        for r in sink.requests
        if isinstance(r["body"], dict) and r["body"].get("type") == "message"
    ]
    assert len(teams_bodies) == 2
    for body in teams_bodies:
        card = body["attachments"][0]["content"]
        submits = [a for a in card["actions"] if a["type"] == "Action.Submit"]
        assert {a["title"] for a in submits} == {"Acknowledge", "Resolve"}
        assert all(a["data"]["incident_id"] in {i["id"] for i in incidents} for a in submits)
        assert action_token not in json.dumps(body)

    def post_action(action: str, *, token: str = action_token) -> Any:
        with TestClient(owner.tc.app) as fresh:
            return fresh.post(
                "/api/v1/integrations/teams/actions",
                json={
                    "incident_id": incident_id,
                    "action": action,
                    "user_name": "Priya Nair",
                },
                headers={"Authorization": f"Bearer {token}"},
            )

    assert post_action("ack", token="wrong-token").status_code == 401

    acked = post_action("ack")
    assert acked.status_code == 200, acked.text
    assert acked.json()["ok"] is True and "acknowledged via Microsoft Teams" in acked.json()["text"]
    detail = owner.get(f"/api/v1/incidents/{incident_id}").json()
    assert detail["incident"]["state"] == "ACKNOWLEDGED"
    assert detail["events"][-1]["actor_id"] == "teams:Priya Nair"
    assert any(
        "Acknowledged via Microsoft Teams by Priya Nair"
        in (e["payload_safe_json"].get("note") or "")
        for e in detail["events"]
    )

    resolved = post_action("resolve")
    assert resolved.status_code == 200 and "resolved via Microsoft Teams" in resolved.json()["text"]
    detail = owner.get(f"/api/v1/incidents/{incident_id}").json()
    assert detail["incident"]["state"] == "RESOLVED"
    assert "Resolved via Microsoft Teams by Priya Nair" in detail["incident"]["resolution_note"]
    assert action_token not in json.dumps(detail)

    # Bad action verb is a 422 once the token is valid.
    assert post_action("explode").status_code == 422
