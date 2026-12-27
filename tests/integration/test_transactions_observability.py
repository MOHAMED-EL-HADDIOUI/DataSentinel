from __future__ import annotations

from datetime import UTC, datetime

import pytest
from datasentinel_application.models import Principal
from datasentinel_application.notifications import NotificationService
from datasentinel_application.trace_context import bind_traceparent
from datasentinel_domain.errors import TransactionConflictError
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError, OperationalError

from tests.integration.conftest import SAMPLE_DIR, discover_and_run, register_file_source
from tests.integration.helpers import ApiClient, WorkerHarness

pytestmark = pytest.mark.integration


def test_database_check_constraints_reject_invalid_enum_values(tc) -> None:
    with pytest.raises(IntegrityError) as bad_user, tc.app.state.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, email, display_name, password_hash, status, "
                "created_at, updated_at) VALUES "
                "('u-invalid', 'invalid@example.com', 'Invalid', 'hash', 'INVALID', "
                "now(), now())"
            )
        )
    assert "ck_users_status" in str(bad_user.value)

    with pytest.raises(IntegrityError) as bad_role, tc.app.state.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO organizations (id, name, slug, settings_json, created_at) "
                "VALUES ('o-check', 'Org', 'org-check', '{}', now())"
            )
        )
        conn.execute(
            text(
                "INSERT INTO users (id, email, display_name, password_hash, status, "
                "created_at, updated_at) VALUES "
                "('u-check', 'check@example.com', 'Check', 'hash', 'ACTIVE', now(), now())"
            )
        )
        conn.execute(
            text(
                "INSERT INTO organization_members (organization_id, user_id, role, created_at) "
                "VALUES ('o-check', 'u-check', 'SUPERUSER', now())"
            )
        )
    assert "ck_organization_members_role" in str(bad_role.value)


def _principal(owner: ApiClient) -> Principal:
    me = owner.get("/api/v1/auth/me").json()
    return Principal(
        organization_id=me["organization"]["id"],
        organization_slug=me["organization"]["slug"],
        user_id=me["user_id"],
        email=me["email"],
        display_name=me["display_name"],
        role=me["role"],
        auth_type=me["auth_type"],
    )


def test_commit_translates_retryable_sqlstate_and_rolls_back(
    worker: WorkerHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = worker._repo()
    rolled_back: list[str] = []

    class DeadlockOrigin:
        sqlstate = "40P01"

    def failing_commit() -> None:
        raise OperationalError("UPDATE", {}, DeadlockOrigin())

    try:
        monkeypatch.setattr(repo.session, "commit", failing_commit)
        monkeypatch.setattr(repo.session, "rollback", lambda: rolled_back.append("rollback"))
        with pytest.raises(TransactionConflictError):
            repo.commit()
        assert rolled_back == ["rollback"]
    finally:
        repo.close()


def test_service_retries_transaction_conflict_after_rollback(
    owner: ApiClient, worker: WorkerHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = owner.post(
        "/api/v1/notification-channels",
        json={
            "name": "retry-conflict",
            "type": "WEBHOOK",
            "config": {"url": "http://127.0.0.1:9/retry"},
        },
    )
    assert created.status_code == 201, created.text
    channel_id = created.json()["id"]
    principal = _principal(owner)
    repo = worker._repo()
    original_commit = repo.commit
    calls = {"commit": 0}

    def flaky_commit() -> None:
        calls["commit"] += 1
        if calls["commit"] == 1:
            raise TransactionConflictError("simulated deadlock")
        original_commit()

    try:
        monkeypatch.setattr(repo, "commit", flaky_commit)
        service = NotificationService(
            repo,
            worker.cipher,
            worker.settings,
            outbound_http=worker.outbound_http,
            email_sender=worker.email_sender,
        )
        updated = service.update_channel(principal, channel_id, {"name": "retried-name"})
        assert updated.name == "retried-name" and calls["commit"] == 2
    finally:
        repo.close()
    assert owner.get(f"/api/v1/notification-channels/{channel_id}").json()["name"] == "retried-name"
    updates = [
        event
        for event in owner.get("/api/v1/audit-events", params={"limit": 200}).json()["items"]
        if event["action"] == "notification_channel.updated" and event["target_id"] == channel_id
    ]
    assert len(updates) == 1


def test_service_retries_bounded_on_persistent_conflict(
    owner: ApiClient, worker: WorkerHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = owner.post(
        "/api/v1/notification-channels",
        json={
            "name": "retry-exhausted",
            "type": "WEBHOOK",
            "config": {"url": "http://127.0.0.1:9/exhausted"},
        },
    )
    assert created.status_code == 201, created.text
    principal = _principal(owner)
    repo = worker._repo()
    calls = {"commit": 0}

    def always_conflict() -> None:
        calls["commit"] += 1
        raise TransactionConflictError("persistent conflict")

    try:
        monkeypatch.setattr(repo, "commit", always_conflict)
        service = NotificationService(
            repo,
            worker.cipher,
            worker.settings,
            outbound_http=worker.outbound_http,
            email_sender=worker.email_sender,
        )
        with pytest.raises(TransactionConflictError):
            service.update_channel(principal, created.json()["id"], {"name": "never-committed"})
        assert calls["commit"] == 3
    finally:
        repo.close()
    assert (
        owner.get(f"/api/v1/notification-channels/{created.json()['id']}").json()["name"]
        == "retry-exhausted"
    )


def test_outbox_persists_traceparent_and_resets_context(
    owner: ApiClient, worker: WorkerHarness
) -> None:
    org_id = owner.get("/api/v1/auth/me").json()["organization"]["id"]
    traceparent = "00-" + "3" * 32 + "-" + "4" * 16 + "-01"
    now = datetime.now(UTC)
    repo = worker._repo()
    try:
        with bind_traceparent(traceparent):
            traced = repo.add_outbox_event(org_id, "run.requested", "r-traced", {}, now)
        untraced = repo.add_outbox_event(org_id, "run.requested", "r-plain", {}, now)
        repo.commit()
        assert traced.traceparent == traceparent
        assert untraced.traceparent is None
    finally:
        repo.close()


def test_tenant_list_query_counts_do_not_scale_per_row(
    owner: ApiClient, worker: WorkerHarness
) -> None:
    engine = owner.tc.app.state.engine
    statements: list[str] = []

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany) -> None:
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        created = owner.post(
            "/api/v1/notification-channels",
            json={
                "name": "query-count-1",
                "type": "WEBHOOK",
                "config": {"url": "http://127.0.0.1:9/qc1"},
            },
        )
        assert created.status_code == 201, created.text
        statements.clear()
        first = owner.get("/api/v1/notification-channels")
        assert first.status_code == 200
        first_count = len(statements)
        first_channel_queries = sum("FROM notification_channels" in s for s in statements)
        assert first_channel_queries == 1
        for index in range(2, 6):
            assert (
                owner.post(
                    "/api/v1/notification-channels",
                    json={
                        "name": f"query-count-{index}",
                        "type": "WEBHOOK",
                        "config": {"url": f"http://127.0.0.1:9/qc{index}"},
                    },
                ).status_code
                == 201
            )
        statements.clear()
        second = owner.get("/api/v1/notification-channels")
        assert second.status_code == 200 and len(second.json()["items"]) == 5
        second_count = len(statements)
        assert sum("FROM notification_channels" in s for s in statements) == 1
        # Auth/session/user/org lookups + one channel list query; constant in row count.
        assert first_count == second_count <= 5

        # Asset listing also issues one tenant query independent of row count.
        source = register_file_source(owner, name="qc-files", path=str(SAMPLE_DIR))
        discover_and_run(owner, worker, source["id"])
        statements.clear()
        assets = owner.get("/api/v1/assets")
        assert assets.status_code == 200 and len(assets.json()["items"]) >= 1
        assert sum("FROM data_assets" in s for s in statements) == 1
        assert len(statements) <= 5
    finally:
        event.remove(engine, "before_cursor_execute", capture)
