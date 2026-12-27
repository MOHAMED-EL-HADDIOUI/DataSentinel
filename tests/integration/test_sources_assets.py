from __future__ import annotations

from datetime import UTC
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.integration.conftest import SAMPLE_DIR, discover_and_run, register_file_source
from tests.integration.helpers import ApiClient, WorkerHarness

pytestmark = pytest.mark.integration


def test_source_registry_encrypts_secrets_and_hides_them(
    owner: ApiClient, worker: WorkerHarness
) -> None:
    resp = owner.post(
        "/api/v1/data-sources",
        json={
            "name": "warehouse",
            "type": "postgres",
            "config_safe": {
                "host": "localhost",
                "port": 5432,
                "database": "demo_source",
                "user": "datasentinel",
            },
            "secret": {"password": "super-secret-pw"},
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert set(body) >= {"id", "name", "type", "config_safe_json", "status", "version"}
    assert "secret" not in str(body).lower() and "super-secret-pw" not in resp.text
    assert body["status"] == "UNTESTED"
    # Secret is encrypted at rest: ciphertext is stored, plaintext is absent.
    org_id = owner.get("/api/v1/auth/me").json()["organization"]["id"]
    repo = worker._repo()
    try:
        stored = repo.get_data_source(org_id, body["id"])
    finally:
        repo.close()
    assert (
        stored is not None
        and stored.secret_encrypted
        and "super-secret-pw" not in stored.secret_encrypted
    )
    # Listing/detail never returns secret material.
    detail = owner.get(f"/api/v1/data-sources/{body['id']}")
    assert detail.status_code == 200 and "secret_encrypted" not in detail.json()
    listed = owner.get("/api/v1/data-sources")
    assert listed.status_code == 200 and "super-secret-pw" not in listed.text

    # Secrets are rejected when placed in config_safe.
    bad = owner.post(
        "/api/v1/data-sources",
        json={"name": "bad", "type": "postgres", "config_safe": {"host": "x", "password": "leak"}},
    )
    assert bad.status_code == 422
    assert "encrypted secret field" in bad.json()["error"]["message"]
    # Unknown source type.
    unknown = owner.post(
        "/api/v1/data-sources", json={"name": "u", "type": "oracle", "config_safe": {}}
    )
    assert unknown.status_code == 422
    # Duplicate source name conflict.
    dup = owner.post(
        "/api/v1/data-sources",
        json={"name": "warehouse", "type": "csv", "config_safe": {"path": "examples/sample-data"}},
    )
    assert dup.status_code == 409


def test_source_update_uses_optimistic_concurrency(owner: ApiClient) -> None:
    source = register_file_source(owner)
    assert source["version"] == 1
    stale = owner.patch(
        f"/api/v1/data-sources/{source['id']}",
        json={"expected_version": 99, "name": "renamed"},
    )
    assert stale.status_code == 409
    ok = owner.patch(
        f"/api/v1/data-sources/{source['id']}",
        json={"expected_version": 1, "name": "renamed", "config_safe": {"path": str(SAMPLE_DIR)}},
    )
    assert ok.status_code == 200
    assert ok.json()["name"] == "renamed" and ok.json()["version"] == 2
    # Duplicate rename conflicts.
    second = register_file_source(owner, name="files2")
    conflict = owner.patch(
        f"/api/v1/data-sources/{second['id']}",
        json={"expected_version": 1, "name": "renamed"},
    )
    assert conflict.status_code == 409


def test_connection_tests_and_disallowed_paths(owner: ApiClient) -> None:
    source = register_file_source(owner)
    tested = owner.post(f"/api/v1/data-sources/{source['id']}/test")
    assert tested.status_code == 200
    result = tested.json()
    assert result["ok"] is True and result["capabilities"]["source_type"] == "csv"
    assert "readable CSV" in result["message"]
    # Outside allowed file roots: source can be registered but the connection test fails safely.
    outside = owner.post(
        "/api/v1/data-sources",
        json={"name": "outside", "type": "csv", "config_safe": {"path": "/etc"}},
    )
    assert outside.status_code == 201
    failed = owner.post(f"/api/v1/data-sources/{outside.json()['id']}/test")
    assert failed.status_code == 200
    assert failed.json()["ok"] is False
    assert "allowed" in failed.json()["message"].lower()
    status = owner.get(f"/api/v1/data-sources/{outside.json()['id']}").json()["status"]
    assert status == "ERROR"


def test_discovery_creates_assets_idempotently_and_tracks_schema(
    owner: ApiClient, worker: WorkerHarness, files_root: Path
) -> None:
    src_dir = files_root / "discover"
    src_dir.mkdir(parents=True)
    (src_dir / "orders.csv").write_text("id,amount\n1,10.5\n2,20.0\n")
    (src_dir / "customers.csv").write_text("id,country\n1,DE\n2,FR\n")
    source = register_file_source(owner, name="tmp-files", path=str(src_dir))
    assert owner.post(f"/api/v1/data-sources/{source['id']}/test").json()["ok"] is True

    run_id = discover_and_run(owner, worker, source["id"])
    run = owner.get(f"/api/v1/runs/{run_id}").json()
    assert run["status"] == "SUCCEEDED"
    assert run["summary_json"] == {"discovered": 2, "created": 2, "updated": 0, "schema_changes": 2}
    assets = owner.get("/api/v1/assets").json()["items"]
    assert {a["qualified_name"] for a in assets} == {"orders.csv", "customers.csv"}
    assert all(a["health_status"] == "UNKNOWN" for a in assets)
    orders = next(a for a in assets if a["qualified_name"] == "orders.csv")
    snapshots = owner.get(f"/api/v1/assets/{orders['id']}/schema-history").json()["items"]
    assert len(snapshots) == 1
    assert [c["name"] for c in snapshots[0]["schema_json"]["columns"]] == ["id", "amount"]
    assert orders["schema_fingerprint"] == snapshots[0]["fingerprint"]

    # Repeated discovery updates timestamps instead of creating duplicates.
    run2 = discover_and_run(owner, worker, source["id"])
    summary2 = owner.get(f"/api/v1/runs/{run2}").json()["summary_json"]
    assert summary2 == {"discovered": 2, "created": 0, "updated": 2, "schema_changes": 0}
    assert len(owner.get("/api/v1/assets").json()["items"]) == 2

    # Schema drift is detected and snapshotted.
    (src_dir / "orders.csv").write_text("id,amount,currency\n1,10.5,EUR\n2,20.0,USD\n")
    run3 = discover_and_run(owner, worker, source["id"])
    assert owner.get(f"/api/v1/runs/{run3}").json()["summary_json"]["schema_changes"] == 1
    snapshots = owner.get(f"/api/v1/assets/{orders['id']}/schema-history").json()["items"]
    assert len(snapshots) == 2
    assert "currency" in [c["name"] for c in snapshots[0]["schema_json"]["columns"]]
    refreshed = owner.get(f"/api/v1/assets/{orders['id']}").json()
    assert refreshed["schema_fingerprint"] == snapshots[0]["fingerprint"]

    # Search, filter and sort parameters.
    assert [
        a["qualified_name"]
        for a in owner.get("/api/v1/assets", params={"q": "cust"}).json()["items"]
    ] == ["customers.csv"]
    assert owner.get("/api/v1/assets", params={"source_id": source["id"]}).json()["items"]
    assert owner.get("/api/v1/assets", params={"sort": "last_discovered"}).status_code == 200
    assert owner.get("/api/v1/assets", params={"sort": "health"}).status_code == 200
    assert owner.get("/api/v1/assets", params={"sort": "bogus"}).status_code == 422


def test_profile_run_full_and_sampled(
    owner: ApiClient, worker: WorkerHarness, files_root: Path
) -> None:
    src_dir = files_root / "profile"
    src_dir.mkdir(parents=True)
    rows = "\n".join(f"{i},{i * 1.5},group-{i % 3}" for i in range(1, 201))
    (src_dir / "metrics.csv").write_text(f"id,value,grp\n{rows}\n")
    source = register_file_source(owner, name="profile-files", path=str(src_dir))
    discover_and_run(owner, worker, source["id"])
    asset = owner.get("/api/v1/assets").json()["items"][0]

    # No profile yet.
    assert owner.get(f"/api/v1/assets/{asset['id']}/profile").json() == {"latest": None}

    resp = owner.post(f"/api/v1/assets/{asset['id']}/profile-runs", json={"strategy": "FULL"})
    assert resp.status_code == 202
    worker.drain()
    run = owner.get(f"/api/v1/runs/{resp.json()['run_id']}").json()
    assert run["kind"] == "PROFILE" and run["status"] == "SUCCEEDED"
    assert run["summary_json"]["row_count"] == 200 and run["summary_json"]["is_exact"] is True
    latest = owner.get(f"/api/v1/assets/{asset['id']}/profile").json()["latest"]
    assert latest["strategy"] == "FULL" and latest["is_exact"] is True
    cols = {c["name"]: c for c in latest["profile_json"]["columns"]}
    assert cols["id"]["min_value"] == 1 and cols["id"]["max_value"] == 200
    assert cols["id"]["quantiles"]["p50"] == 100.5
    assert cols["grp"]["top_values"] is None
    assert len(cols["value"]["histogram"]) == 10
    # No raw rows are persisted in profile JSON.
    assert "group-1" not in str(latest["profile_json"])

    # Sampled run is clearly labelled approximate.
    resp2 = owner.post(
        f"/api/v1/assets/{asset['id']}/profile-runs",
        json={
            "strategy": "SAMPLE",
            "sample_percent": 50.0,
            "include_top_values": True,
            "excluded_columns": ["grp"],
            "top_values_limit": 2,
        },
    )
    assert resp2.status_code == 202
    worker.drain()
    latest2 = owner.get(f"/api/v1/assets/{asset['id']}/profile").json()["latest"]
    assert latest2["strategy"] == "SAMPLE" and latest2["is_exact"] is False
    assert latest2["profile_json"]["sample_percent"] == 50.0
    assert any("approximate" in n.lower() for n in latest2["profile_json"]["notes"])
    cols2 = {c["name"]: c for c in latest2["profile_json"]["columns"]}
    assert "grp" not in cols2 and cols2["id"]["top_values"] is not None
    history = owner.get(f"/api/v1/assets/{asset['id']}/profiles").json()["items"]
    assert len(history) == 2
    # Invalid profile options rejected.
    bad = owner.post(f"/api/v1/assets/{asset['id']}/profile-runs", json={"strategy": "INCREMENTAL"})
    assert bad.status_code == 422


def test_asset_metadata_update_permissions_validation_and_audit(
    owner: ApiClient, worker: WorkerHarness, files_root: Path
) -> None:
    src_dir = files_root / "metadata"
    src_dir.mkdir(parents=True)
    (src_dir / "orders.csv").write_text("id,amount\n1,10.5\n")
    source = register_file_source(owner, name="metadata-files", path=str(src_dir))
    discover_and_run(owner, worker, source["id"])
    asset = owner.get("/api/v1/assets").json()["items"][0]
    asset_id = asset["id"]
    assert asset["owner"] is None and asset["tags"] == [] and asset["description"] is None

    no_csrf = owner.request("PATCH", f"/api/v1/assets/{asset_id}", json={"owner": "x"}, csrf=False)
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"]["code"] == "csrf_failed"

    unknown = owner.patch(f"/api/v1/assets/{asset_id}", json={"name": "renamed.csv"})
    assert unknown.status_code == 422
    assert unknown.json()["error"]["code"] == "request_validation_failed"
    too_long_owner = owner.patch(f"/api/v1/assets/{asset_id}", json={"owner": "x" * 129})
    assert too_long_owner.status_code == 422
    blank_tag = owner.patch(f"/api/v1/assets/{asset_id}", json={"tags": ["finance", "  "]})
    assert blank_tag.status_code == 422
    assert blank_tag.json()["error"]["code"] == "rule_error"
    long_tag = owner.patch(f"/api/v1/assets/{asset_id}", json={"tags": ["x" * 65]})
    assert long_tag.status_code == 422
    assert long_tag.json()["error"]["code"] == "rule_error"

    updated = owner.patch(
        f"/api/v1/assets/{asset_id}",
        json={
            "owner": "  data-platform  ",
            "tags": [" finance ", "critical", "finance"],
            "description": "  Orders fact table  ",
        },
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["owner"] == "data-platform"
    assert body["tags"] == ["finance", "critical"]
    assert body["description"] == "Orders fact table"
    assert body["qualified_name"] == "orders.csv"
    # Persisted and searchable by owner.
    detail = owner.get(f"/api/v1/assets/{asset_id}").json()
    assert detail["owner"] == "data-platform"
    assert detail["tags"] == ["finance", "critical"]
    assert detail["description"] == "Orders fact table"
    found = owner.get("/api/v1/assets", params={"q": "data-platform"}).json()["items"]
    assert [a["id"] for a in found] == [asset_id]

    events = owner.get("/api/v1/audit-events?limit=50").json()["items"]
    metadata_events = [e for e in events if e["action"] == "asset.metadata_updated"]
    assert len(metadata_events) == 1
    assert metadata_events[0]["target_type"] == "asset"
    assert metadata_events[0]["target_id"] == asset_id
    assert metadata_events[0]["metadata_safe_json"] == {
        "owner": {"from": None, "to": "data-platform"},
        "tags": {"from": [], "to": ["finance", "critical"]},
        "description": {"from": None, "to": "Orders fact table"},
    }

    # Identical values are a no-op (no duplicate audit event).
    same = owner.patch(f"/api/v1/assets/{asset_id}", json={"owner": "data-platform"})
    assert same.status_code == 200 and same.json()["tags"] == ["finance", "critical"]
    events = owner.get("/api/v1/audit-events?limit=50").json()["items"]
    assert len([e for e in events if e["action"] == "asset.metadata_updated"]) == 1

    # Partial updates preserve omitted fields; explicit null / [] / blank clears metadata.
    partial = owner.patch(f"/api/v1/assets/{asset_id}", json={"owner": "analytics"})
    assert partial.status_code == 200
    assert partial.json()["owner"] == "analytics"
    assert partial.json()["tags"] == ["finance", "critical"]
    assert partial.json()["description"] == "Orders fact table"
    cleared = owner.patch(
        f"/api/v1/assets/{asset_id}", json={"owner": None, "tags": [], "description": "   "}
    )
    assert cleared.status_code == 200
    assert cleared.json()["owner"] is None
    assert cleared.json()["tags"] == []
    assert cleared.json()["description"] is None
    events = owner.get("/api/v1/audit-events?limit=50").json()["items"]
    assert len([e for e in events if e["action"] == "asset.metadata_updated"]) == 3

    missing = owner.patch(
        "/api/v1/assets/00000000-0000-0000-0000-000000000000", json={"owner": "x"}
    )
    assert missing.status_code == 404

    # ANALYST cannot edit assets.
    created = owner.post(
        "/api/v1/members",
        json={
            "email": "analyst@example.com",
            "display_name": "Analyst",
            "password": "analyst-password-1",
            "role": "ANALYST",
        },
    )
    assert created.status_code == 201, created.text
    with TestClient(owner.tc.app) as analyst_tc:
        analyst = ApiClient(analyst_tc)
        analyst.login("analyst@example.com", "analyst-password-1")
        denied = analyst.patch(f"/api/v1/assets/{asset_id}", json={"owner": "analyst"})
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "permission_denied"

    # API keys are limited by both role and explicit scopes.
    read_key = owner.post(
        "/api/v1/api-keys",
        json={"name": "asset-reader", "role": "DATA_ENGINEER", "scopes": ["assets:read"]},
    )
    assert read_key.status_code == 201
    with TestClient(owner.tc.app) as key_tc:
        denied_key = key_tc.patch(
            f"/api/v1/assets/{asset_id}",
            headers={"Authorization": f"Bearer {read_key.json()['secret']}"},
            json={"owner": "key-owner"},
        )
        assert denied_key.status_code == 403
        assert denied_key.json()["error"]["code"] == "permission_denied"
    write_key = owner.post(
        "/api/v1/api-keys",
        json={
            "name": "asset-writer",
            "role": "DATA_ENGINEER",
            "scopes": ["assets:write", "assets:read"],
        },
    )
    assert write_key.status_code == 201
    with TestClient(owner.tc.app) as key_tc:
        ok = key_tc.patch(
            f"/api/v1/assets/{asset_id}",
            headers={"Authorization": f"Bearer {write_key.json()['secret']}"},
            json={"owner": "key-owner", "tags": ["automated"]},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["owner"] == "key-owner"
        assert ok.json()["tags"] == ["automated"]


def test_tenant_isolation_between_organizations(owner: ApiClient, worker: WorkerHarness) -> None:
    import uuid
    from datetime import datetime

    from datasentinel_domain.credentials import hash_password
    from datasentinel_persistence.models import Organization as OrgRow
    from datasentinel_persistence.models import OrganizationMember
    from datasentinel_persistence.models import User as UserRow

    source = register_file_source(owner)
    discover_and_run(owner, worker, source["id"])
    asset = owner.get("/api/v1/assets").json()["items"][0]

    # Create a second organization with its own owner directly (local-first API bootstraps one workspace).
    repo = worker._repo()
    now = datetime.now(UTC)
    org_b = OrgRow(id=str(uuid.uuid4()), name="Second Org", slug="second-org", created_at=now)
    user_b = UserRow(
        id=str(uuid.uuid4()),
        email="b@example.com",
        display_name="B",
        password_hash=hash_password("second-password-123"),
        status="ACTIVE",
        created_at=now,
        updated_at=now,
    )
    repo.session.add(org_b)
    repo.session.flush()
    repo.session.add(user_b)
    repo.session.flush()
    repo.session.add(
        OrganizationMember(
            organization_id=org_b.id, user_id=user_b.id, role="OWNER", created_at=now
        )
    )
    repo.commit()
    repo.close()

    with TestClient(owner.tc.app) as other_tc:
        other = ApiClient(other_tc)
        other.login("b@example.com", "second-password-123")
        assert other.get("/api/v1/assets").json()["items"] == []
        assert other.get(f"/api/v1/assets/{asset['id']}").status_code == 404
        assert (
            other.patch(f"/api/v1/assets/{asset['id']}", json={"owner": "hijacked"}).status_code
            == 404
        )
        assert other.get(f"/api/v1/data-sources/{source['id']}").status_code == 404
        assert other.post(f"/api/v1/data-sources/{source['id']}/discover").status_code == 404
        assert other.get(f"/api/v1/assets/{asset['id']}/profile").status_code == 404
        assert other.get("/api/v1/runs").json()["items"] == []
        channel = owner.post(
            "/api/v1/notification-channels",
            json={
                "name": "tenant-channel",
                "type": "WEBHOOK",
                "config": {"url": "http://127.0.0.1:9/tenant-hook"},
            },
        )
        assert channel.status_code == 201, channel.text
        assert other.get("/api/v1/notification-channels").json()["items"] == []
        assert other.get(f"/api/v1/notification-channels/{channel.json()['id']}").status_code == 404
        assert (
            other.patch(
                f"/api/v1/notification-channels/{channel.json()['id']}",
                json={"name": "hijacked"},
            ).status_code
            == 404
        )
        # Owner A still sees their own asset.
        assert owner.get(f"/api/v1/assets/{asset['id']}").status_code == 200
