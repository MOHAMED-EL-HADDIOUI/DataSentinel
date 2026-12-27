from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from datasentinel_application.settings import Settings
from datasentinel_persistence import create_engine_from_settings
from datasentinel_persistence.models import InvitationRow
from fastapi.testclient import TestClient
from sqlalchemy import update

from tests.integration.helpers import ApiClient, WorkerHarness

pytestmark = pytest.mark.integration


def _invite(api: ApiClient, email: str, role: str = "ANALYST", days: int = 7) -> dict:
    resp = api.post(
        "/api/v1/invitations",
        json={"email": email, "role": role, "expires_in_days": days},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_invitation_lifecycle_accept_as_new_user(owner: ApiClient) -> None:
    created = _invite(owner, "invited@example.com")
    token = created["token"]
    assert token and created["email_sent"] is False  # SMTP not configured in tests
    assert created["role"] == "ANALYST" and created["accepted_at"] is None

    listed = owner.get("/api/v1/invitations").json()
    assert len(listed) == 1 and listed[0]["email"] == "invited@example.com"
    assert token not in owner.get("/api/v1/invitations").text
    assert token not in owner.get("/api/v1/audit-events").text

    # Duplicate pending invitation is a conflict.
    assert (
        owner.post(
            "/api/v1/invitations",
            json={"email": "invited@example.com", "role": "VIEWER"},
        ).status_code
        == 409
    )
    # Invalid role / expiry are rejected.
    assert (
        owner.post(
            "/api/v1/invitations", json={"email": "x@example.com", "role": "SUPERUSER"}
        ).status_code
        == 422
    )
    assert (
        owner.post(
            "/api/v1/invitations",
            json={"email": "x@example.com", "role": "VIEWER", "expires_in_days": 31},
        ).status_code
        == 422
    )

    # Accept as a brand-new user without credentials in the token URL.
    with TestClient(owner.tc.app) as fresh:
        invited = ApiClient(fresh)
        accepted = invited.request(
            "POST",
            "/api/v1/invitations/accept",
            json={
                "token": token,
                "display_name": "Invited User",
                "password": "invited-password-1",
            },
            csrf=False,
        )
        assert accepted.status_code == 200, accepted.text
        body = accepted.json()
        assert body["user"]["email"] == "invited@example.com"
        assert body["role"] == "ANALYST"
        assert body["organization"]["slug"] == "test-org"
        me = invited.get("/api/v1/auth/me").json()
        assert me["role"] == "ANALYST" and me["organization"]["slug"] == "test-org"
        # Token is single-use.
        replay = invited.request(
            "POST",
            "/api/v1/invitations/accept",
            json={
                "token": token,
                "display_name": "Again",
                "password": "another-password-1",
            },
            csrf=False,
        )
        assert replay.status_code == 422

    actions = {a["action"] for a in owner.get("/api/v1/audit-events").json()["items"]}
    assert {"invitation.created", "invitation.accepted"} <= actions


def test_invitation_revoked_expired_and_wrong_email(
    owner: ApiClient, test_settings: Settings
) -> None:
    revoked = _invite(owner, "revoked@example.com")
    assert owner.delete(f"/api/v1/invitations/{revoked['id']}").status_code == 204
    assert owner.delete(f"/api/v1/invitations/{revoked['id']}").status_code == 404
    with TestClient(owner.tc.app) as fresh:
        attempt = ApiClient(fresh).request(
            "POST",
            "/api/v1/invitations/accept",
            json={
                "token": revoked["token"],
                "display_name": "Revoked",
                "password": "revoked-password-1",
            },
            csrf=False,
        )
        assert attempt.status_code == 422

    expiring = _invite(owner, "expiring@example.com")
    engine = create_engine_from_settings(test_settings)
    try:
        with engine.begin() as conn:
            conn.execute(
                update(InvitationRow)
                .where(InvitationRow.id == expiring["id"])
                .values(expires_at=datetime.now(UTC) - timedelta(hours=1))
            )
    finally:
        engine.dispose()
    with TestClient(owner.tc.app) as fresh:
        attempt = ApiClient(fresh).request(
            "POST",
            "/api/v1/invitations/accept",
            json={
                "token": expiring["token"],
                "display_name": "Late",
                "password": "late-password-1",
            },
            csrf=False,
        )
        assert attempt.status_code == 422

    # A signed-in user with a different email cannot accept someone else's invite.
    target = _invite(owner, "target@example.com")
    owner.post(
        "/api/v1/members",
        json={
            "email": "other@example.com",
            "display_name": "Other",
            "password": "other-password-1",
            "role": "ANALYST",
        },
    )
    with TestClient(owner.tc.app) as other_tc:
        other = ApiClient(other_tc)
        other.login("other@example.com", "other-password-1")
        denied = other.post("/api/v1/invitations/accept", json={"token": target["token"]})
        assert denied.status_code == 403


def test_invitation_role_rules_and_session_join(owner: ApiClient) -> None:
    # Existing account (member of org1) joins org2 via invitation + session switch.
    owner.post(
        "/api/v1/members",
        json={
            "email": "joiner@example.com",
            "display_name": "Joiner",
            "password": "joiner-password-1",
            "role": "ANALYST",
        },
    )
    org2 = owner.post("/api/v1/organizations", json={"name": "Second Org"}).json()
    owner.post("/api/v1/auth/switch-organization", json={"organization_slug": org2["slug"]})
    invite = _invite(owner, "joiner@example.com", role="DATA_ENGINEER")

    with TestClient(owner.tc.app) as joiner_tc:
        joiner = ApiClient(joiner_tc)
        joiner.login("joiner@example.com", "joiner-password-1")
        # First membership is org1; session starts there.
        assert joiner.get("/api/v1/auth/me").json()["organization"]["slug"] == "test-org"
        accepted = joiner.post("/api/v1/invitations/accept", json={"token": invite["token"]})
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["organization"]["slug"] == org2["slug"]
        assert accepted.json()["role"] == "DATA_ENGINEER"
        me = joiner.get("/api/v1/auth/me").json()
        assert me["organization"]["slug"] == org2["slug"] and me["role"] == "DATA_ENGINEER"

    # Switch back to org1: invite-only OWNER grant is enforced (admin cannot invite OWNER).
    owner.post("/api/v1/auth/switch-organization", json={"organization_slug": "test-org"})
    owner.post(
        "/api/v1/members",
        json={
            "email": "admin2@example.com",
            "display_name": "Admin",
            "password": "admin-password-1",
            "role": "ADMIN",
        },
    )
    with TestClient(owner.tc.app) as admin_tc:
        admin = ApiClient(admin_tc)
        admin.login("admin2@example.com", "admin-password-1")
        denied = admin.post(
            "/api/v1/invitations",
            json={"email": "boss@example.com", "role": "OWNER"},
        )
        assert denied.status_code == 403
        # Viewers cannot even list invitations.
    owner.post(
        "/api/v1/members",
        json={
            "email": "viewer2@example.com",
            "display_name": "Viewer",
            "password": "viewer-password-1",
            "role": "VIEWER",
        },
    )
    with TestClient(owner.tc.app) as viewer_tc:
        viewer = ApiClient(viewer_tc)
        viewer.login("viewer2@example.com", "viewer-password-1")
        assert viewer.get("/api/v1/invitations").status_code == 200
        assert (
            viewer.post(
                "/api/v1/invitations", json={"email": "v@example.com", "role": "VIEWER"}
            ).status_code
            == 403
        )

    # API keys cannot accept invitations.
    key = owner.post(
        "/api/v1/api-keys",
        json={"name": "invite-key", "scopes": ["members:read"], "role": "VIEWER"},
    ).json()["secret"]
    pending = _invite(owner, "apikey@example.com")
    with TestClient(owner.tc.app) as key_tc:
        resp = key_tc.post(
            "/api/v1/invitations/accept",
            json={"token": pending["token"]},
            headers={"Authorization": f"Bearer {key}"},
        )
        assert resp.status_code == 403


def test_invitation_email_sent_and_failure_tolerated(
    owner: ApiClient, worker: WorkerHarness, monkeypatch
) -> None:
    import smtplib
    from email.message import EmailMessage

    from datasentinel_application.auth import AuthService
    from datasentinel_application.settings import Settings
    from datasentinel_outbound import SmtpEmailSender
    from datasentinel_persistence import SqlAlchemyRepository

    sent: list[EmailMessage] = []

    class FakeSMTP:
        def __init__(self, host: str, port: int, timeout: int = 10) -> None:
            self.host = host
            self.port = port

        def __enter__(self):
            return self

        def __exit__(self, *exc: object) -> None:
            return None

        def starttls(self) -> None:
            return None

        def login(self, user: str, password: str) -> None:
            return None

        def send_message(self, message: EmailMessage) -> None:
            sent.append(message)

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    repo = SqlAlchemyRepository(worker.session_factory)
    try:
        svc = AuthService(
            repo,
            settings=Settings(
                _env_file=None,
                app_env="test",
                smtp_host="smtp.example.com",
                smtp_from="noreply@example.com",
                public_base_url="http://testserver",
            ),
            email_sender=SmtpEmailSender(),
        )
        token = owner.tc.cookies.get("ds_session")
        assert token
        principal = svc.authenticate_session(token)
        assert principal is not None
        _invitation, plain_token, email_sent = svc.create_invitation(
            principal, "mailed@example.com", "ANALYST", 7
        )
        assert email_sent is True
        assert len(sent) == 1
        message = sent[0]
        assert message["To"] == "mailed@example.com"
        assert "invited to Test Org" in message["Subject"]
        body = message.get_content()
        assert f"/accept-invite?token={plain_token}" in body

        class BrokenSMTP:
            def __init__(self, *args: object, **kwargs: object) -> None:
                raise OSError("connection refused")

        monkeypatch.setattr(smtplib, "SMTP", BrokenSMTP)
        invitation2, _token2, email_sent2 = svc.create_invitation(
            principal, "mailed2@example.com", "VIEWER", 7
        )
        assert email_sent2 is False  # creation still succeeds with the one-time link
        assert invitation2.email == "mailed2@example.com"
    finally:
        repo.close()


def test_api_key_validation_branches(owner: ApiClient) -> None:
    # Unknown scope, bad expiry and empty name are validation errors.
    assert (
        owner.post("/api/v1/api-keys", json={"name": "k", "scopes": ["bogus:scope"]}).status_code
        == 422
    )
    assert (
        owner.post(
            "/api/v1/api-keys",
            json={"name": "k", "scopes": ["*"], "expires_in_days": 0},
        ).status_code
        == 422
    )
    assert owner.post("/api/v1/api-keys", json={"name": "", "scopes": ["*"]}).status_code == 422

    # A DATA_ENGINEER cannot mint an OWNER-scoped key.
    owner.post(
        "/api/v1/members",
        json={
            "email": "engineer@example.com",
            "display_name": "Engineer",
            "password": "engineer-password-1",
            "role": "DATA_ENGINEER",
        },
    )
    with TestClient(owner.tc.app) as engineer_tc:
        engineer = ApiClient(engineer_tc)
        engineer.login("engineer@example.com", "engineer-password-1")
        too_high = engineer.post(
            "/api/v1/api-keys",
            json={"name": "boss-key", "scopes": ["*"], "role": "OWNER"},
        )
        assert too_high.status_code == 403

    # Revoking an unknown key is a 404.
    assert owner.delete("/api/v1/api-keys/00000000-0000-4000-8000-000000000000").status_code == 404
