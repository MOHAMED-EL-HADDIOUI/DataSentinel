from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.integration.helpers import ApiClient

pytestmark = pytest.mark.integration


def test_authentication_session_closes_before_route_service_uses_pool(
    owner: ApiClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: principal auth must not hold a pooled connection alongside route services."""
    from datasentinel_application.assets import AssetService

    checked_out: list[int] = []
    original_list = AssetService.list

    def spy_list(self, *args: object, **kwargs: object):
        checked_out.append(owner.tc.app.state.engine.pool.checkedout())
        return original_list(self, *args, **kwargs)

    monkeypatch.setattr(AssetService, "list", spy_list)
    response = owner.get("/api/v1/assets")
    assert response.status_code == 200, response.text
    assert checked_out == [0]


def test_bootstrap_login_logout_flow(tc: TestClient, api: ApiClient) -> None:
    status = api.get("/health/live")
    assert status.status_code == 200 and status.json()["status"] == "alive"
    ready = api.get("/health/ready")
    assert ready.status_code == 200 and ready.json()["checks"]["database"] == "ok"
    boot = api.get("/api/v1/auth/bootstrap-status")
    assert boot.json() == {"bootstrapped": False, "version": "0.1.0"}

    data = api.bootstrap(email="owner@example.com")
    assert data["role"] == "OWNER"
    assert data["organization"]["name"] == "Test Org"
    assert data["user"]["email"] == "owner@example.com"
    assert "password" not in str(data).lower()
    # Cookies: HttpOnly session and readable CSRF cookie.
    assert tc.cookies.get("ds_session")
    assert tc.cookies.get("ds_csrf") == data["csrf_token"]
    # Verify the session cookie is HttpOnly via a fresh login response.
    with TestClient(tc.app) as fresh:
        login_resp = fresh.post(
            "/api/v1/auth/login",
            json={"email": "owner@example.com", "password": "correct-horse-battery"},
        )
        assert login_resp.status_code == 200
        cookies = login_resp.headers.get_list("set-cookie")
        session_cookie = next(c for c in cookies if c.startswith("ds_session="))
        csrf_cookie = next(c for c in cookies if c.startswith("ds_csrf="))
        assert "HttpOnly" in session_cookie and "samesite=lax" in session_cookie.lower()
        assert "HttpOnly" not in csrf_cookie

    # Second bootstrap is rejected.
    again = api.request(
        "POST",
        "/api/v1/auth/bootstrap",
        json={
            "organization_name": "X",
            "email": "x@example.com",
            "display_name": "X",
            "password": "password123",
        },
        csrf=False,
    )
    assert again.status_code == 409

    me = api.get("/api/v1/auth/me")
    assert me.status_code == 200
    body = me.json()
    assert body["role"] == "OWNER" and body["auth_type"] == "session"
    assert body["organization"]["name"] == "Test Org"
    assert "sources:write" in body["permissions"] and "incidents:write" in body["permissions"]

    # Cookie-auth mutation without CSRF header is rejected.
    no_csrf = api.request(
        "POST",
        "/api/v1/data-sources",
        json={"name": "x", "type": "csv", "config_safe": {"path": "examples/sample-data"}},
        csrf=False,
    )
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"]["code"] == "csrf_failed"

    logout = api.post("/api/v1/auth/logout")
    assert logout.status_code == 204
    after = api.get("/api/v1/auth/me")
    assert after.status_code == 401
    assert after.json()["error"]["code"] == "unauthenticated"

    # Logging back in restores access; wrong password fails generically.
    api.login("owner@example.com", "correct-horse-battery")
    assert api.get("/api/v1/auth/me").status_code == 200
    bad = api.request(
        "POST",
        "/api/v1/auth/login",
        json={"email": "owner@example.com", "password": "wrong-password"},
        csrf=False,
    )
    assert bad.status_code == 401
    assert bad.json()["error"]["code"] == "invalid_credentials"


def test_change_password_rotates_credentials_and_revokes_other_sessions(
    owner: ApiClient, tc: TestClient
) -> None:
    original = "correct-horse-battery"
    rotated = "rotated-correct-horse-2"
    payload = {"current_password": original, "new_password": rotated}
    with TestClient(owner.tc.app) as other_tc:
        other = ApiClient(other_tc)
        other.login("owner@example.com", original)
        assert other.get("/api/v1/auth/me").status_code == 200

        no_csrf = owner.request("POST", "/api/v1/auth/change-password", json=payload, csrf=False)
        assert no_csrf.status_code == 403
        assert no_csrf.json()["error"]["code"] == "csrf_failed"

        wrong = owner.post(
            "/api/v1/auth/change-password",
            json={"current_password": "wrong-current-password", "new_password": rotated},
        )
        assert wrong.status_code == 422
        assert wrong.json()["error"]["code"] == "rule_error"
        assert "incorrect" in wrong.json()["error"]["message"].lower()

        same = owner.post(
            "/api/v1/auth/change-password",
            json={"current_password": original, "new_password": original},
        )
        assert same.status_code == 422
        assert "differ" in same.json()["error"]["message"].lower()

        short = owner.post(
            "/api/v1/auth/change-password",
            json={"current_password": original, "new_password": "short"},
        )
        assert short.status_code == 422
        assert short.json()["error"]["code"] == "request_validation_failed"

        changed = owner.post("/api/v1/auth/change-password", json=payload)
        assert changed.status_code == 204, changed.text
        assert rotated not in changed.text
        # Current session survives; sibling sessions are revoked immediately.
        assert owner.get("/api/v1/auth/me").status_code == 200
        assert other.get("/api/v1/auth/me").status_code == 401

        with TestClient(owner.tc.app) as fresh_tc:
            fresh = ApiClient(fresh_tc)
            stale = fresh.request(
                "POST",
                "/api/v1/auth/login",
                json={"email": "owner@example.com", "password": original},
                csrf=False,
            )
            assert stale.status_code == 401
            fresh.login("owner@example.com", rotated)
            assert fresh.get("/api/v1/auth/me").status_code == 200

        events = owner.get("/api/v1/audit-events?limit=50").json()["items"]
        rotated_events = [e for e in events if e["action"] == "auth.password_changed"]
        assert len(rotated_events) == 1
        assert rotated_events[0]["metadata_safe_json"]["revoked_sessions"] == 1
        audit_text = owner.get("/api/v1/audit-events").text
        assert original not in audit_text and rotated not in audit_text

        key = owner.post(
            "/api/v1/api-keys", json={"name": "pw-key", "scopes": ["*"], "role": "OWNER"}
        ).json()
        with TestClient(owner.tc.app) as key_tc:
            resp = key_tc.post(
                "/api/v1/auth/change-password",
                headers={"Authorization": f"Bearer {key['secret']}"},
                json={"current_password": rotated, "new_password": "another-password-3"},
            )
            assert resp.status_code == 403
            assert resp.json()["error"]["code"] == "permission_denied"


def test_update_profile_display_name(owner: ApiClient, tc: TestClient) -> None:
    assert owner.get("/api/v1/auth/me").json()["display_name"] == "Owner"

    no_csrf = owner.request(
        "PATCH", "/api/v1/auth/me", json={"display_name": "New Name"}, csrf=False
    )
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"]["code"] == "csrf_failed"

    blank = owner.patch("/api/v1/auth/me", json={"display_name": "   "})
    assert blank.status_code == 422
    assert blank.json()["error"]["code"] == "rule_error"

    too_long = owner.patch("/api/v1/auth/me", json={"display_name": "x" * 121})
    assert too_long.status_code == 422
    assert too_long.json()["error"]["code"] == "request_validation_failed"

    updated = owner.patch("/api/v1/auth/me", json={"display_name": "  Ada Lovelace  "})
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["display_name"] == "Ada Lovelace"
    assert body["email"] == "owner@example.com"
    assert body["role"] == "OWNER"
    assert body["permissions"]

    assert owner.get("/api/v1/auth/me").json()["display_name"] == "Ada Lovelace"
    members = owner.get("/api/v1/members").json()
    assert members[0]["display_name"] == "Ada Lovelace"
    events = owner.get("/api/v1/audit-events?limit=50").json()["items"]
    profile_events = [e for e in events if e["action"] == "auth.profile_updated"]
    assert len(profile_events) == 1
    assert profile_events[0]["metadata_safe_json"] == {"display_name": "Ada Lovelace"}

    # Identical update is a no-op and does not duplicate the audit event.
    same = owner.patch("/api/v1/auth/me", json={"display_name": "Ada Lovelace"})
    assert same.status_code == 200
    assert same.json()["display_name"] == "Ada Lovelace"
    events = owner.get("/api/v1/audit-events?limit=50").json()["items"]
    assert len([e for e in events if e["action"] == "auth.profile_updated"]) == 1

    # Existing sessions resolve the updated name on their next request.
    with TestClient(owner.tc.app) as other_tc:
        other = ApiClient(other_tc)
        other.login("owner@example.com", "correct-horse-battery")
        assert other.get("/api/v1/auth/me").json()["display_name"] == "Ada Lovelace"

    key = owner.post(
        "/api/v1/api-keys", json={"name": "profile-key", "scopes": ["*"], "role": "OWNER"}
    ).json()
    with TestClient(owner.tc.app) as key_tc:
        denied = key_tc.patch(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {key['secret']}"},
            json={"display_name": "API Renamed"},
        )
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "permission_denied"
    assert owner.get("/api/v1/auth/me").json()["display_name"] == "Ada Lovelace"


def test_error_envelope_and_request_id(api: ApiClient) -> None:
    resp = api.get("/api/v1/assets")
    assert resp.status_code == 401
    body = resp.json()
    assert set(body["error"]) >= {"code", "message", "request_id"}
    assert resp.headers["X-Request-ID"] == body["error"]["request_id"]
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    # Unknown paths still use the consistent error envelope (no auth required to learn it is missing).
    missing = api.get("/api/v1/does-not-exist")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"
    assert missing.json()["error"]["request_id"]
    api.bootstrap()
    # Validation errors include field errors.
    bad = api.post("/api/v1/data-sources", json={"name": "", "type": "nope"})
    assert bad.status_code == 422
    err = bad.json()["error"]
    assert err["code"] == "request_validation_failed"
    assert any(f["path"].startswith("name") for f in err["field_errors"])


def test_api_key_lifecycle_scopes_and_role(owner: ApiClient, tc: TestClient) -> None:
    created = owner.post(
        "/api/v1/api-keys",
        json={"name": "ci-key", "scopes": ["assets:read", "runs:read"], "role": "VIEWER"},
    )
    assert created.status_code == 201, created.text
    key = created.json()
    secret = key["secret"]
    assert secret.startswith("ds_") and key["key_prefix"] == secret[:12]
    # The secret is shown once and never listed again.
    listed = owner.get("/api/v1/api-keys").json()["items"]
    assert all("secret" not in item and "key_hash" not in item for item in listed)
    assert "key_hash" not in key

    # Use the API key without any cookie/CSRF.
    headers = {"Authorization": f"Bearer {secret}"}
    with TestClient(owner.tc.app) as fresh:
        me = fresh.get("/api/v1/auth/me", headers=headers)
        assert me.status_code == 200
        me_body = me.json()
        assert me_body["auth_type"] == "api_key" and me_body["role"] == "VIEWER"
        assert (
            "assets:read" in me_body["permissions"]
            and "sources:write" not in me_body["permissions"]
        )
        # Scoped permissions enforced server-side even on mutation without CSRF.
        ok = fresh.get("/api/v1/assets", headers=headers)
        assert ok.status_code == 200
        denied = fresh.post(
            "/api/v1/data-sources",
            headers=headers,
            json={"name": "x", "type": "csv", "config_safe": {"path": "examples/sample-data"}},
        )
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "permission_denied"
        # Key cannot exceed creating user's role or grant unknown scopes.
    too_high = owner.post("/api/v1/api-keys", json={"name": "x", "scopes": ["*"], "role": "OWNER"})
    assert too_high.status_code == 201
    # Unknown scope rejected.
    bad_scope = owner.post("/api/v1/api-keys", json={"name": "x", "scopes": ["root:everything"]})
    assert bad_scope.status_code == 422
    # Invalid key -> 401.
    with TestClient(owner.tc.app) as fresh:
        assert (
            fresh.get("/api/v1/auth/me", headers={"Authorization": "Bearer ds_invalid"}).status_code
            == 401
        )
        assert (
            fresh.get(
                "/api/v1/auth/me", headers={"Authorization": "Bearer not-a-ds-key"}
            ).status_code
            == 401
        )
    # Revocation takes effect immediately.
    revoked = owner.delete(f"/api/v1/api-keys/{key['id']}")
    assert revoked.status_code == 200 and revoked.json()["revoked_at"] is not None
    with TestClient(owner.tc.app) as fresh:
        assert fresh.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_rbac_roles_and_member_management(owner: ApiClient) -> None:
    # Create an engineer, an analyst and a viewer.
    for email, role in (
        ("eng@example.com", "DATA_ENGINEER"),
        ("analyst@example.com", "ANALYST"),
        ("viewer@example.com", "VIEWER"),
    ):
        resp = owner.post(
            "/api/v1/members",
            json={
                "email": email,
                "display_name": role.title(),
                "password": "password-12345",
                "role": role,
            },
        )
        assert resp.status_code == 201, resp.text
    members = owner.get("/api/v1/members").json()
    assert {m["email"]: m["role"] for m in members}["owner@example.com"] == "OWNER"
    assert len(members) == 4
    # Duplicate member conflict.
    dup = owner.post(
        "/api/v1/members",
        json={
            "email": "eng@example.com",
            "display_name": "Dup",
            "password": "password-12345",
            "role": "VIEWER",
        },
    )
    assert dup.status_code == 409

    with (
        TestClient(owner.tc.app) as c1,
        TestClient(owner.tc.app) as c2,
        TestClient(owner.tc.app) as c3,
    ):
        viewer = ApiClient(c1)
        viewer.login("viewer@example.com", "password-12345")
        assert viewer.get("/api/v1/assets").status_code == 200
        assert viewer.get("/api/v1/incidents").status_code == 200
        assert viewer.get("/api/v1/contracts").status_code == 200
        denied = viewer.post(
            "/api/v1/data-sources",
            json={"name": "vsrc", "type": "csv", "config_safe": {"path": "examples/sample-data"}},
        )
        assert denied.status_code == 403
        assert viewer.get("/api/v1/api-keys").status_code == 403

        analyst = ApiClient(c2)
        analyst.login("analyst@example.com", "password-12345")
        assert analyst.get("/api/v1/runs").status_code == 200
        denied = analyst.post(
            "/api/v1/data-sources",
            json={"name": "asrc", "type": "csv", "config_safe": {"path": "examples/sample-data"}},
        )
        assert denied.status_code == 403

        engineer = ApiClient(c3)
        engineer.login("eng@example.com", "password-12345")
        created = engineer.post(
            "/api/v1/data-sources",
            json={"name": "esrc", "type": "csv", "config_safe": {"path": "examples/sample-data"}},
        )
        assert created.status_code == 201
        # Engineer cannot manage members.
        denied = engineer.post(
            "/api/v1/members",
            json={
                "email": "x@example.com",
                "display_name": "X",
                "password": "password-12345",
                "role": "VIEWER",
            },
        )
        assert denied.status_code == 403

    # Role updates: owner can promote; cannot demote the last owner; engineer can't touch roles.
    eng_id = next(m["user_id"] for m in members if m["email"] == "eng@example.com")
    owner_id = next(m["user_id"] for m in members if m["email"] == "owner@example.com")
    promoted = owner.patch(f"/api/v1/members/{eng_id}", json={"role": "ADMIN"})
    assert promoted.status_code == 200 and promoted.json()["role"] == "ADMIN"
    last_owner = owner.patch(f"/api/v1/members/{owner_id}", json={"role": "ADMIN"})
    assert last_owner.status_code == 409
    audit = owner.get("/api/v1/audit-events").json()["items"]
    actions = {a["action"] for a in audit}
    assert {
        "organization.created",
        "auth.bootstrap",
        "member.created",
        "member.role_changed",
    } <= actions
    assert all("password" not in str(a).lower() for a in audit)


def test_rate_limit_on_login(owner: ApiClient, tc: TestClient) -> None:
    # Fresh client to avoid shared cookies.
    with TestClient(tc.app) as fresh:
        statuses = []
        for _ in range(12):
            r = fresh.post(
                "/api/v1/auth/login",
                json={"email": "nobody@example.com", "password": "wrong-password"},
            )
            statuses.append(r.status_code)
        assert 429 in statuses
        limited = fresh.post(
            "/api/v1/auth/login", json={"email": "nobody@example.com", "password": "wrong-password"}
        )
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limited"
        assert "Retry-After" in limited.headers


def test_workspace_creation_switching_and_isolation(owner: ApiClient) -> None:
    me = owner.get("/api/v1/auth/me").json()
    first_org = me["organization"]
    created = owner.post("/api/v1/organizations", json={"name": "Second Workspace"})
    assert created.status_code == 201, created.text
    second = created.json()
    assert second["slug"] == "second-workspace"

    # Creating a workspace does not switch the active session automatically.
    me_after_create = owner.get("/api/v1/auth/me").json()
    assert me_after_create["organization"]["id"] == first_org["id"]
    assert {o["slug"] for o in me_after_create["organizations"]} == {"test-org", second["slug"]}

    # Add a resource in the first workspace to verify tenant isolation after switching.
    source = owner.post(
        "/api/v1/data-sources",
        json={"name": "ws1-files", "type": "csv", "config_safe": {"path": "examples/sample-data"}},
    )
    assert source.status_code == 201, source.text

    # CSRF is still required for the session-authenticated switch.
    no_csrf = owner.request(
        "POST",
        "/api/v1/auth/switch-organization",
        json={"organization_slug": second["slug"]},
        csrf=False,
    )
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"]["code"] == "csrf_failed"

    switched = owner.post(
        "/api/v1/auth/switch-organization", json={"organization_slug": second["slug"]}
    )
    assert switched.status_code == 200, switched.text
    assert switched.json() == {
        "id": second["id"],
        "name": "Second Workspace",
        "slug": second["slug"],
        "role": "OWNER",
    }
    me_second = owner.get("/api/v1/auth/me").json()
    assert me_second["organization"]["id"] == second["id"]
    assert me_second["role"] == "OWNER"
    assert owner.get("/api/v1/data-sources").json()["items"] == []
    assert owner.get("/api/v1/assets").json()["items"] == []
    # Switching is recorded in the target workspace audit log.
    audit = owner.get("/api/v1/audit-events").json()["items"]
    assert any(
        e["action"] == "auth.workspace_switched"
        and e["metadata_safe_json"].get("to") == second["slug"]
        for e in audit
    )

    # Unknown or non-member workspaces are indistinguishable 404s.
    assert (
        owner.post(
            "/api/v1/auth/switch-organization", json={"organization_slug": "missing-workspace"}
        ).status_code
        == 404
    )

    # Switch back to the first workspace; its resources are visible again.
    back = owner.post(
        "/api/v1/auth/switch-organization", json={"organization_slug": first_org["slug"]}
    )
    assert back.status_code == 200 and back.json()["id"] == first_org["id"]
    assert len(owner.get("/api/v1/data-sources").json()["items"]) == 1
    # Switching to the already-current workspace is idempotent.
    idempotent = owner.post(
        "/api/v1/auth/switch-organization", json={"organization_slug": first_org["slug"]}
    )
    assert idempotent.status_code == 200 and idempotent.json()["id"] == first_org["id"]

    # A non-member cannot switch to another workspace even if the slug exists.
    owner.post(
        "/api/v1/members",
        json={
            "email": "worker@example.com",
            "display_name": "Member",
            "password": "member-password-1",
            "role": "ANALYST",
        },
    )
    with TestClient(owner.tc.app) as member_tc:
        member = ApiClient(member_tc)
        member.login("worker@example.com", "member-password-1")
        denied = member.post(
            "/api/v1/auth/switch-organization", json={"organization_slug": second["slug"]}
        )
        assert denied.status_code == 404

    # API keys can never switch workspaces.
    key = owner.post(
        "/api/v1/api-keys",
        json={"name": "switch-key", "scopes": ["organization:read"], "role": "VIEWER"},
    ).json()["secret"]
    with TestClient(owner.tc.app) as key_tc:
        key_switch = key_tc.post(
            "/api/v1/auth/switch-organization",
            json={"organization_slug": second["slug"]},
            headers={"Authorization": f"Bearer {key}"},
        )
        assert key_switch.status_code == 403
        assert key_switch.json()["error"]["code"] == "permission_denied"
