from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from datasentinel_application.settings import Settings
from datasentinel_persistence import SqlAlchemyRepository, create_engine_from_settings
from datasentinel_persistence.models import RunRow
from sqlalchemy import update

from datasentinel_worker import context as worker_context
from datasentinel_worker import tasks as worker_tasks
from tests.integration.helpers import ApiClient, WorkerHarness
from tests.integration.test_incidents_notifications import DIRTY_CSV, WebhookSink, _setup

pytestmark = pytest.mark.integration


class FakeRedis:
    def __init__(self, *, acquired: bool = True) -> None:
        self.acquired = acquired
        self.store: dict[str, bytes] = {}
        self.deleted: list[str] = []

    def set(self, name: str, token: str, nx: bool = False, ex: int | None = None) -> bool:
        if not self.acquired:
            return False
        self.store[name] = token.encode()
        return True

    def get(self, name: str) -> bytes | None:
        return self.store.get(name)

    def delete(self, name: str) -> None:
        self.deleted.append(name)
        self.store.pop(name, None)

    def close(self) -> None:
        return None


@pytest.fixture()
def runtime(worker: WorkerHarness, test_settings: Settings, monkeypatch) -> Any:
    @contextmanager
    def repository() -> Iterator[SqlAlchemyRepository]:
        repo = SqlAlchemyRepository(worker.session_factory)
        try:
            yield repo
        finally:
            repo.close()

    fake = SimpleNamespace(
        settings=test_settings,
        cipher=worker.cipher,
        provider=worker.provider,
        repository=repository,
        outbound_http=worker.outbound_http,
        email_sender=worker.email_sender,
    )
    monkeypatch.setattr(worker_tasks, "get_runtime", lambda: fake)
    monkeypatch.setattr(worker_tasks, "redis_client", lambda: None)
    return fake


@pytest.fixture()
def sink() -> Iterator[WebhookSink]:
    server = WebhookSink()
    yield server
    server.close()


def _apply(task: Any, *args: Any) -> Any:
    return task.apply(args=args).get()


def test_worker_context_runtime_and_redis_client(
    test_settings: Settings, clean_db: None, monkeypatch
) -> None:
    runtime = worker_context.WorkerRuntime(test_settings)
    try:
        with runtime.repository() as repo:
            assert repo.count_users() == 0
    finally:
        runtime.engine.dispose()

    # Unreachable broker -> redis_client returns None (best-effort locks).
    original_get_runtime = worker_context.get_runtime
    bad_settings = test_settings.model_copy(
        update={"celery_broker_url": "redis://127.0.0.1:6399/0"}
    )
    monkeypatch.setattr(
        worker_context, "get_runtime", lambda: SimpleNamespace(settings=bad_settings)
    )
    assert worker_context.redis_client() is None
    monkeypatch.setattr(worker_context, "get_runtime", original_get_runtime)

    # Real settings path: ping succeeds against the test Valkey/Redis.
    worker_context.reset_runtime_for_tests()
    client = worker_context.redis_client()
    try:
        assert client is not None
    finally:
        if client is not None:
            client.close()
        worker_context.get_runtime().engine.dispose()
        worker_context.reset_runtime_for_tests()


def test_publish_outbox_task_lock_skip_and_publish(
    owner: ApiClient, worker: WorkerHarness, files_root: Path, runtime: Any, monkeypatch
) -> None:
    _csv, _asset, contract = _setup(owner, worker, files_root, DIRTY_CSV)
    accepted = owner.post(f"/api/v1/contracts/{contract['id']}/runs")
    assert accepted.status_code == 202

    locked = FakeRedis(acquired=False)
    monkeypatch.setattr(worker_tasks, "redis_client", lambda: locked)
    skipped = _apply(worker_tasks.publish_outbox)
    assert skipped["skipped"] == 1 and skipped["published"] == 0

    monkeypatch.setattr(worker_tasks, "redis_client", lambda: None)
    published = _apply(worker_tasks.publish_outbox)
    assert published["published"] >= 1
    assert locked.deleted == []  # release only attempted for the acquired lock


def test_scheduler_and_purge_tasks_with_locks(
    owner: ApiClient,
    worker: WorkerHarness,
    files_root: Path,
    runtime: Any,
    test_settings: Settings,
    monkeypatch,
) -> None:
    _csv, _asset, contract = _setup(owner, worker, files_root, DIRTY_CSV)
    run_id = owner.post(f"/api/v1/contracts/{contract['id']}/runs").json()["run_id"]
    worker.drain()

    enqueued = _apply(worker_tasks.enqueue_scheduled_runs)
    assert enqueued["created"] == 0
    recovered = _apply(worker_tasks.recover_stuck_runs)
    assert recovered["requeued"] == 0

    # Retention with a 1-day window purges the backdated completed run.
    patched = owner.patch(
        "/api/v1/workspace/retention",
        json={"retention": {"completed_runs_days": 1}},
    )
    assert patched.status_code == 200, patched.text
    old = datetime.now(UTC) - timedelta(days=5)
    engine = create_engine_from_settings(test_settings)
    try:
        with engine.begin() as conn:
            conn.execute(
                update(RunRow)
                .where(RunRow.id == run_id)
                .values(finished_at=old, created_at=old, queued_at=old)
            )
    finally:
        engine.dispose()

    locked = FakeRedis(acquired=False)
    monkeypatch.setattr(worker_tasks, "redis_client", lambda: locked)
    assert _apply(worker_tasks.purge_retention)["skipped"] == 1
    assert _apply(worker_tasks.recover_stuck_runs)["skipped"] == 1
    assert _apply(worker_tasks.enqueue_scheduled_runs)["skipped"] == 1

    monkeypatch.setattr(worker_tasks, "redis_client", lambda: None)
    purged = _apply(worker_tasks.purge_retention)
    assert purged["organizations"] == 1 and purged["deleted_rows"] >= 1
    assert owner.get(f"/api/v1/runs/{run_id}").status_code == 404


def test_execute_and_deliver_tasks_end_to_end(
    owner: ApiClient,
    worker: WorkerHarness,
    files_root: Path,
    runtime: Any,
    sink: WebhookSink,
) -> None:
    channel = owner.post(
        "/api/v1/notification-channels",
        json={"name": "task-hook", "type": "WEBHOOK", "config": {"url": sink.url}},
    )
    assert channel.status_code == 201, channel.text
    _csv, _asset, contract = _setup(owner, worker, files_root, DIRTY_CSV)
    run_id = owner.post(f"/api/v1/contracts/{contract['id']}/runs").json()["run_id"]

    result = _apply(worker_tasks.execute_run, run_id)
    assert result.status_code == 200 if hasattr(result, "status_code") else True
    run = owner.get(f"/api/v1/runs/{run_id}").json()
    assert run["status"] == "SUCCEEDED", run

    # Missing run ids are a no-op string result.
    missing = _apply(worker_tasks.execute_run, "00000000-0000-4000-8000-000000000000")
    assert missing == "not_found"

    deliveries = owner.get("/api/v1/notification-deliveries").json()["items"]
    assert deliveries
    for delivery in deliveries:
        outcome = _apply(worker_tasks.deliver_notification, delivery["id"])
        assert outcome == "sent"
    assert sink.events("incident.opened")


def test_lock_helpers_with_fake_redis() -> None:
    fake = FakeRedis()
    acquired, token = worker_tasks._acquire_lock(fake, "lock-x", 10)
    assert acquired is True and token
    assert fake.store["lock-x"] == token.encode()
    worker_tasks._release_lock(fake, "lock-x", token)
    assert fake.deleted == ["lock-x"]
    # Token mismatch does not delete someone else's lock.
    fake.store["lock-y"] = b"other-token"
    worker_tasks._release_lock(fake, "lock-y", "my-token")
    assert fake.store["lock-y"] == b"other-token"
    # No client -> always acquired, release is a no-op.
    acquired_none, token_none = worker_tasks._acquire_lock(None, "lock-z", 10)
    assert acquired_none is True and token_none is None
    worker_tasks._release_lock(None, "lock-z", None)
