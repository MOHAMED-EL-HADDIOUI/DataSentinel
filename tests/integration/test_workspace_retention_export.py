from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from datasentinel_application.settings import Settings
from datasentinel_persistence import create_engine_from_settings
from datasentinel_persistence.models import (
    AssetProfileRow,
    AuditEventRow,
    IncidentRow,
    InvitationRow,
    RunRow,
    SessionRow,
)
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from tests.integration.conftest import discover_and_run, register_file_source
from tests.integration.helpers import ApiClient, WorkerHarness
from tests.integration.test_incidents_notifications import WebhookSink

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
"""

DIRTY_CSV = "order_id,status\n1,paid\n,unknown\n"


def _setup(api: ApiClient, worker: WorkerHarness, root: Path) -> tuple[Path, dict, dict]:
    d = root / f"ret-{uuid.uuid4().hex[:8]}"
    d.mkdir(parents=True)
    csv = d / "orders.csv"
    csv.write_text(DIRTY_CSV)
    source = register_file_source(api, name="files", path=str(d))
    discover_and_run(api, worker, source["id"])
    asset = next(
        a for a in api.get("/api/v1/assets").json()["items"] if a["qualified_name"] == "orders.csv"
    )
    contract = api.post(
        "/api/v1/contracts",
        json={"asset_id": asset["id"], "name": "orders", "yaml": DEFECT_YAML},
    )
    assert contract.status_code == 201, contract.text
    return csv, asset, contract.json()


def _run_contract(api: ApiClient, worker: WorkerHarness, contract_id: str) -> str:
    accepted = api.post(f"/api/v1/contracts/{contract_id}/runs")
    assert accepted.status_code == 202, accepted.text
    worker.drain()
    return accepted.json()["run_id"]


def test_workspace_retention_defaults_permissions_and_validation(owner: ApiClient) -> None:
    workspace = owner.get("/api/v1/workspace")
    assert workspace.status_code == 200, workspace.text
    assert workspace.json()["retention"] == {
        "completed_runs_days": None,
        "published_outbox_days": None,
        "asset_profiles_days": None,
        "metric_observations_days": None,
        "resolved_incidents_days": None,
        "audit_events_days": None,
    }

    updated = owner.patch(
        "/api/v1/workspace/retention",
        json={"retention": {"completed_runs_days": 30, "audit_events_days": 90}},
    )
    assert updated.status_code == 200, updated.text
    retention = updated.json()["retention"]
    assert retention["completed_runs_days"] == 30
    assert retention["audit_events_days"] == 90
    assert retention["asset_profiles_days"] is None

    # Partial updates preserve unspecified values; explicit null clears a category.
    cleared = owner.patch(
        "/api/v1/workspace/retention",
        json={"retention": {"completed_runs_days": None}},
    )
    assert cleared.status_code == 200
    assert cleared.json()["retention"]["completed_runs_days"] is None
    assert cleared.json()["retention"]["audit_events_days"] == 90

    # Invalid values are rejected by schema/service validation.
    assert (
        owner.patch(
            "/api/v1/workspace/retention", json={"retention": {"completed_runs_days": 0}}
        ).status_code
        == 422
    )
    assert (
        owner.patch(
            "/api/v1/workspace/retention", json={"retention": {"audit_events_days": 10}}
        ).status_code
        == 422
    )

    # Analysts can read the workspace but cannot change retention (OWNER-only).
    owner.post(
        "/api/v1/members",
        json={
            "email": "analyst@example.com",
            "display_name": "Analyst",
            "password": "analyst-password-1",
            "role": "ANALYST",
        },
    )
    with TestClient(owner.tc.app) as analyst_tc:
        analyst = ApiClient(analyst_tc)
        analyst.login("analyst@example.com", "analyst-password-1")
        assert analyst.get("/api/v1/workspace").status_code == 200
        denied = analyst.patch(
            "/api/v1/workspace/retention",
            json={"retention": {"completed_runs_days": 7}},
        )
        assert denied.status_code == 403

    actions = {a["action"] for a in owner.get("/api/v1/audit-events").json()["items"]}
    assert "workspace.retention_updated" in actions


def test_workspace_rename_permissions_validation_and_audit(owner: ApiClient) -> None:
    current = owner.get("/api/v1/workspace").json()
    assert current["name"] == "Test Org"
    assert current["slug"] == "test-org"

    no_csrf = owner.request("PATCH", "/api/v1/workspace", json={"name": "Renamed"}, csrf=False)
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"]["code"] == "csrf_failed"

    blank = owner.patch("/api/v1/workspace", json={"name": "   "})
    assert blank.status_code == 422
    assert blank.json()["error"]["code"] == "rule_error"

    too_long = owner.patch("/api/v1/workspace", json={"name": "x" * 121})
    assert too_long.status_code == 422
    assert too_long.json()["error"]["code"] == "request_validation_failed"

    renamed = owner.patch("/api/v1/workspace", json={"name": "  Renamed Org  "})
    assert renamed.status_code == 200, renamed.text
    body = renamed.json()
    assert body["name"] == "Renamed Org"
    assert body["slug"] == "test-org"
    assert body["retention"]["completed_runs_days"] is None
    assert owner.get("/api/v1/workspace").json()["name"] == "Renamed Org"
    assert owner.get("/api/v1/auth/me").json()["organization"]["name"] == "Renamed Org"
    exported = owner.get("/api/v1/workspace/export").json()
    assert exported["organization"]["name"] == "Renamed Org"

    events = owner.get("/api/v1/audit-events?limit=50").json()["items"]
    rename_events = [e for e in events if e["action"] == "workspace.renamed"]
    assert len(rename_events) == 1
    assert rename_events[0]["metadata_safe_json"] == {"from": "Test Org", "to": "Renamed Org"}

    # Identical rename is a no-op and does not duplicate the audit event.
    same = owner.patch("/api/v1/workspace", json={"name": "Renamed Org"})
    assert same.status_code == 200
    assert same.json()["name"] == "Renamed Org"
    events = owner.get("/api/v1/audit-events?limit=50").json()["items"]
    assert len([e for e in events if e["action"] == "workspace.renamed"]) == 1

    # Non-owner members (including ADMIN) can read but cannot rename the workspace.
    created = owner.post(
        "/api/v1/members",
        json={
            "email": "admin@example.com",
            "display_name": "Admin",
            "password": "admin-password-1",
            "role": "ADMIN",
        },
    )
    assert created.status_code == 201, created.text
    with TestClient(owner.tc.app) as admin_tc:
        admin = ApiClient(admin_tc)
        admin.login("admin@example.com", "admin-password-1")
        assert admin.get("/api/v1/workspace").json()["name"] == "Renamed Org"
        denied = admin.patch("/api/v1/workspace", json={"name": "Hijacked"})
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "permission_denied"
    assert owner.get("/api/v1/workspace").json()["name"] == "Renamed Org"


def test_workspace_export_excludes_secrets(
    owner: ApiClient, worker: WorkerHarness, files_root: Path
) -> None:
    _csv, _asset, contract = _setup(owner, worker, files_root)
    run_id = _run_contract(owner, worker, contract["id"])
    assert owner.get(f"/api/v1/runs/{run_id}").status_code == 200

    sink = WebhookSink()
    try:
        signing_secret = "export-signing-secret-value"
        channel = owner.post(
            "/api/v1/notification-channels",
            json={
                "name": "export-hook",
                "type": "WEBHOOK",
                "config": {"url": sink.url},
                "secret": {"signing_secret": signing_secret},
            },
        )
        assert channel.status_code == 201, channel.text
        routing_key = "export-routing-key-value"
        pd = owner.post(
            "/api/v1/notification-channels",
            json={
                "name": "export-pd",
                "type": "PAGERDUTY",
                "config": {},
                "secret": {"routing_key": routing_key},
            },
        )
        assert pd.status_code == 201, pd.text

        invitation = owner.request(
            "POST",
            "/api/v1/invitations",
            json={"email": "export-invitee@example.com", "role": "ANALYST"},
        )
        assert invitation.status_code == 201, invitation.text
        invite_token = invitation.json()["token"]

        exported = owner.get("/api/v1/workspace/export")
        assert exported.status_code == 200, exported.text
        assert exported.headers["content-disposition"] == (
            'attachment; filename="datasentinel-workspace-export.json"'
        )
        payload = exported.json()
        assert payload["format"] == "datasentinel-workspace-export"
        assert payload["organization"]["slug"] == "test-org"
        assert payload["counts"]["assets"] >= 1
        assert payload["counts"]["runs"] >= 1
        assert any(c["name"] == "export-hook" for c in payload["notification_channels"])
        assert any(c["name"] == "export-pd" for c in payload["notification_channels"])
        assert payload["counts"]["invitations"] == 1
        assert payload["invitations"][0]["email"] == "export-invitee@example.com"
        assert payload["invitations"][0]["role"] == "ANALYST"
        assert payload["invitations"][0]["accepted_at"] is None
        raw = exported.text
        assert signing_secret not in raw
        assert routing_key not in raw
        assert invite_token not in raw
        assert "secret_encrypted" not in raw
        assert "key_hash" not in raw
        assert "token_hash" not in raw
        assert "password_hash" not in raw
    finally:
        sink.close()

    # Viewers cannot export (audit:read is required).
    owner.post(
        "/api/v1/members",
        json={
            "email": "viewer@example.com",
            "display_name": "Viewer",
            "password": "viewer-password-1",
            "role": "VIEWER",
        },
    )
    with TestClient(owner.tc.app) as viewer_tc:
        viewer = ApiClient(viewer_tc)
        viewer.login("viewer@example.com", "viewer-password-1")
        assert viewer.get("/api/v1/workspace/export").status_code == 403
        assert viewer.get("/api/v1/workspace").status_code == 200


def test_retention_purge_deletes_expired_only(
    owner: ApiClient,
    worker: WorkerHarness,
    files_root: Path,
    test_settings: Settings,
) -> None:
    _csv, asset, contract = _setup(owner, worker, files_root)
    old_run_id = _run_contract(owner, worker, contract["id"])
    assert owner.get(f"/api/v1/runs/{old_run_id}").status_code == 200

    old_incidents = owner.get("/api/v1/incidents", params={"state": "OPEN"}).json()["items"]
    assert old_incidents
    # Resolve one incident (becomes purgeable) and leave any others open.
    resolved_incident = old_incidents[0]
    resolved = owner.post(
        f"/api/v1/incidents/{resolved_incident['id']}/resolve", json={"note": "fixed"}
    )
    assert resolved.status_code == 200, resolved.text
    open_incident_id = old_incidents[1]["id"] if len(old_incidents) > 1 else None

    # Create a recent profile for the asset.
    profile_resp = owner.post(
        f"/api/v1/assets/{asset['id']}/profile-runs", json={"strategy": "FULL"}
    )
    assert profile_resp.status_code == 202, profile_resp.text
    worker.drain()

    retention = owner.patch(
        "/api/v1/workspace/retention",
        json={
            "retention": {
                "completed_runs_days": 30,
                "asset_profiles_days": 30,
                "resolved_incidents_days": 30,
                "audit_events_days": 90,
                "published_outbox_days": 30,
            }
        },
    )
    assert retention.status_code == 200, retention.text

    # Backdate the first run, the resolved incident, the profile and the
    # organization.created audit event beyond their cutoffs.
    old = datetime.now(UTC) - timedelta(days=100)
    engine = create_engine_from_settings(test_settings)
    try:
        with engine.begin() as conn:
            conn.execute(
                update(RunRow)
                .where(RunRow.id == old_run_id)
                .values(finished_at=old, created_at=old, queued_at=old)
            )
            conn.execute(
                update(IncidentRow)
                .where(IncidentRow.id == resolved_incident["id"])
                .values(resolved_at=old, updated_at=old)
            )
            conn.execute(update(AssetProfileRow).values(created_at=old))
            conn.execute(
                update(AuditEventRow)
                .where(AuditEventRow.action == "organization.created")
                .values(created_at=old)
            )
    finally:
        engine.dispose()

    # A fresh run after backdating must survive the purge.
    recent_run_id = _run_contract(owner, worker, contract["id"])
    assert owner.get(f"/api/v1/runs/{recent_run_id}").status_code == 200

    results = worker.purge_retention()
    assert results, "expected retention purge results for the test workspace"
    counts = next(iter(results.values()))
    assert counts["completed_runs"] >= 1
    assert counts["resolved_incidents"] >= 1
    assert counts["asset_profiles"] >= 1
    assert counts["audit_events"] >= 1

    assert owner.get(f"/api/v1/runs/{old_run_id}").status_code == 404
    assert owner.get(f"/api/v1/runs/{recent_run_id}").status_code == 200
    assert owner.get(f"/api/v1/incidents/{resolved_incident['id']}").status_code == 404
    if open_incident_id:
        assert owner.get(f"/api/v1/incidents/{open_incident_id}").status_code == 200
    actions = {a["action"] for a in owner.get("/api/v1/audit-events").json()["items"]}
    assert "workspace.retention_purged" in actions
    assert "organization.created" not in actions

    # Stale sessions and terminal invitations (expired/accepted/revoked >30 days)
    # are cleaned up on every purge, independent of the configured retention.
    me = owner.get("/api/v1/auth/me").json()
    stale_id = str(uuid.uuid4())
    stale_invite = owner.post(
        "/api/v1/invitations",
        json={"email": f"stale-{uuid.uuid4().hex[:8]}@example.com", "role": "VIEWER"},
    )
    assert stale_invite.status_code == 201, stale_invite.text
    fresh_invite = owner.post(
        "/api/v1/invitations",
        json={"email": f"fresh-{uuid.uuid4().hex[:8]}@example.com", "role": "VIEWER"},
    )
    assert fresh_invite.status_code == 201, fresh_invite.text
    stale_invite_id = stale_invite.json()["id"]
    fresh_invite_id = fresh_invite.json()["id"]
    engine = create_engine_from_settings(test_settings)
    try:
        with engine.begin() as conn:
            conn.execute(
                SessionRow.__table__.insert().values(
                    id=stale_id,
                    user_id=me["user_id"],
                    organization_id=me["organization"]["id"],
                    token_hash=f"stale-{uuid.uuid4().hex}",
                    expires_at=old,
                    revoked_at=old,
                    created_at=old,
                )
            )
            conn.execute(
                update(InvitationRow)
                .where(InvitationRow.id == stale_invite_id)
                .values(expires_at=old, created_at=old)
            )
        second = worker.purge_retention()
        assert second
        assert next(iter(second.values()))["stale_sessions"] >= 1
        assert next(iter(second.values()))["stale_invitations"] >= 1
        with engine.connect() as conn:
            remaining = conn.execute(select(SessionRow.id).where(SessionRow.id == stale_id)).first()
            remaining_invites = set(
                conn.execute(
                    select(InvitationRow.id).where(
                        InvitationRow.id.in_([stale_invite_id, fresh_invite_id])
                    )
                ).scalars()
            )
        assert remaining is None
        assert remaining_invites == {fresh_invite_id}
    finally:
        engine.dispose()
