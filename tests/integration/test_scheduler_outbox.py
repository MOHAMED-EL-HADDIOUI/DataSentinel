from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from datasentinel_application.execution import RetryLater, RunExecutor
from datasentinel_application.scheduling import (
    OutboxPublisher,
    SchedulerService,
    scheduled_fire_minute,
)
from datasentinel_connectors_base.errors import (
    ConnectorNotFoundError,
    ConnectorTimeoutError,
    ConnectorTransientError,
)
from datasentinel_contracts import dump_contract_json, parse_contract_yaml
from datasentinel_persistence.models import RunRow
from sqlalchemy import update

from datasentinel_worker.outbox import CeleryOutboxDispatcher
from tests.integration.conftest import discover_and_run, register_file_source
from tests.integration.helpers import ApiClient, WorkerHarness

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 20, 10, 0, 30, tzinfo=UTC)


def _schedule_yaml(
    cron: str = "* * * * *", tz: str = "UTC", mode: str = "datasentinel", source: str = "files"
) -> str:
    return f"""\
version: 1
asset: {{source: {source}, name: orders.csv}}
schedule: {{mode: {mode}, cron: "{cron}", timezone: {tz}}}
checks:
  - id: rows-check
    type: row_count
    min_rows: 1
"""


def _contract_with_schedule(
    api: ApiClient,
    worker: WorkerHarness,
    files_root,
    cron: str = "* * * * *",
    tz: str = "UTC",
    mode: str = "datasentinel",
) -> dict:
    from pathlib import Path

    d = Path(files_root) / f"sched-{uuid.uuid4().hex[:8]}"
    d.mkdir(parents=True)
    (d / "orders.csv").write_text("order_id,status\n1,paid\n2,pending\n")
    source = register_file_source(api, name=f"sched-{uuid.uuid4().hex[:6]}", path=str(d))
    discover_and_run(api, worker, source["id"])
    asset = next(
        a for a in api.get("/api/v1/assets").json()["items"] if a["qualified_name"] == "orders.csv"
    )
    resp = api.post(
        "/api/v1/contracts",
        json={
            "asset_id": asset["id"],
            "name": "scheduled",
            "yaml": _schedule_yaml(cron, tz, mode, source=source["name"]),
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_scheduled_fire_minute_logic() -> None:
    utc_spec = dump_contract_json(parse_contract_yaml(_schedule_yaml("0 * * * *")))
    assert scheduled_fire_minute(
        utc_spec, datetime(2026, 12, 20, 10, 0, 30, tzinfo=UTC)
    ) == datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
    assert scheduled_fire_minute(utc_spec, datetime(2026, 12, 20, 10, 1, 0, tzinfo=UTC)) is None
    every5 = dump_contract_json(parse_contract_yaml(_schedule_yaml("*/5 * * * *")))
    assert scheduled_fire_minute(every5, datetime(2026, 12, 20, 10, 5, 59, tzinfo=UTC)) == datetime(
        2026, 12, 20, 10, 5, tzinfo=UTC
    )
    assert scheduled_fire_minute(every5, datetime(2026, 12, 20, 10, 6, 0, tzinfo=UTC)) is None
    berlin = dump_contract_json(
        parse_contract_yaml(_schedule_yaml("0 9 * * *", tz="Europe/Berlin"))
    )
    # 09:00 CET == 08:00 UTC in December.
    assert scheduled_fire_minute(berlin, datetime(2026, 12, 20, 8, 0, 15, tzinfo=UTC)) == datetime(
        2026, 12, 20, 8, 0, tzinfo=UTC
    )
    assert scheduled_fire_minute(berlin, datetime(2026, 12, 20, 9, 0, 15, tzinfo=UTC)) is None
    orchestrator = dump_contract_json(
        parse_contract_yaml(_schedule_yaml("0 * * * *", mode="orchestrator"))
    )
    assert scheduled_fire_minute(orchestrator, NOW) is None


def test_scheduler_enqueues_runs_once_per_minute_and_runs_them(
    owner: ApiClient, worker: WorkerHarness, files_root
) -> None:
    contract = _contract_with_schedule(owner, worker, files_root)
    repo = worker._repo()
    try:
        scheduler = SchedulerService(repo, run_max_attempts=3, stuck_after_seconds=60)
        first = scheduler.enqueue_due_runs(NOW)
        assert first == {"due": 1, "created": 1}
        repo.commit()
        repo.rollback()
        second = scheduler.enqueue_due_runs(NOW + timedelta(seconds=10))
        repo.commit()
        assert second == {"due": 1, "created": 0}  # idempotent within the same minute
    finally:
        repo.close()
    runs = owner.get("/api/v1/runs", params={"kind": "VALIDATION"}).json()["items"]
    assert len(runs) == 1
    scheduled = runs[0]
    assert scheduled["trigger_type"] == "SCHEDULE" and scheduled["status"] == "QUEUED"
    assert scheduled["contract_version_id"] == contract["current"]["id"]
    assert scheduled["created_by"] is None

    processed = worker.drain()
    assert processed["runs"] == 1
    done = owner.get(f"/api/v1/runs/{scheduled['id']}").json()
    assert done["status"] == "SUCCEEDED" and done["summary_json"]["passed"] == 1

    # Next minute creates a new run; disabling the contract stops scheduling.
    repo = worker._repo()
    try:
        scheduler = SchedulerService(repo, run_max_attempts=3, stuck_after_seconds=60)
        assert scheduler.enqueue_due_runs(NOW + timedelta(minutes=1)) == {"due": 1, "created": 1}
        repo.commit()
    finally:
        repo.close()
    owner.post(f"/api/v1/contracts/{contract['id']}/status", json={"status": "DISABLED"})
    repo = worker._repo()
    try:
        scheduler = SchedulerService(repo, run_max_attempts=3, stuck_after_seconds=60)
        assert scheduler.enqueue_due_runs(NOW + timedelta(minutes=2)) == {"due": 0, "created": 0}
        repo.commit()
    finally:
        repo.close()
    assert len(owner.get("/api/v1/runs", params={"kind": "VALIDATION"}).json()["items"]) == 2


def test_outbox_publisher_retries_failures_then_publishes(
    owner: ApiClient, worker: WorkerHarness
) -> None:
    class FakeDispatcher:
        def __init__(self) -> None:
            self.calls: list[str] = []
            self.fail = True

        def dispatch(self, event) -> None:
            self.calls.append(event.payload_json["run_id"])
            if self.fail:
                self.fail = False
                raise RuntimeError("broker down")

    repo = worker._repo()
    try:
        # Create a profile run directly through the API (queues an outbox event).
        from tests.integration.conftest import SAMPLE_DIR

        files_source = register_file_source(owner, name="files", path=str(SAMPLE_DIR))
        discover_and_run(owner, worker, files_source["id"])
        asset = next(
            a
            for a in owner.get("/api/v1/assets").json()["items"]
            if a["qualified_name"] == "orders.csv"
        )
        accepted = owner.post(
            f"/api/v1/assets/{asset['id']}/profile-runs", json={"strategy": "FULL"}
        )
        assert accepted.status_code == 202
        run_id = accepted.json()["run_id"]
        dispatcher = FakeDispatcher()
        publisher = OutboxPublisher(repo, dispatcher)
        first = publisher.publish_pending()
        assert first == {"fetched": 1, "published": 0, "failed": 1}
        pending = repo.list_unpublished_outbox(10)
        assert (
            len(pending) == 1
            and pending[0].attempts == 1
            and pending[0].last_error == "RuntimeError"
        )
        assert len(dispatcher.calls) == 1  # dispatch was attempted once
        second = publisher.publish_pending()
        assert second == {"fetched": 1, "published": 1, "failed": 0}
        assert repo.list_unpublished_outbox(10) == []
        assert dispatcher.calls == [run_id, run_id]
    finally:
        repo.close()
    # Worker still executes the run after publication.
    worker.execute_run(run_id)
    assert owner.get(f"/api/v1/runs/{run_id}").json()["status"] == "SUCCEEDED"


def test_celery_outbox_dispatcher_maps_events(monkeypatch: pytest.MonkeyPatch) -> None:
    from datasentinel_application.models import OutboxEvent

    from datasentinel_worker import tasks

    run_calls: list[dict] = []
    notif_calls: list[dict] = []
    monkeypatch.setattr(tasks.execute_run, "apply_async", lambda **kw: run_calls.append(kw))
    monkeypatch.setattr(
        tasks.deliver_notification, "apply_async", lambda **kw: notif_calls.append(kw)
    )
    dispatcher = CeleryOutboxDispatcher()
    now = datetime.now(UTC)
    run_event = OutboxEvent(
        "e1", "org", "run.requested", "run-1", {"run_id": "run-1"}, 0, None, now, None
    )
    requeued = OutboxEvent(
        "e2", "org", "run.requeued", "run-2", {"run_id": "run-2"}, 0, None, now, None
    )
    notif = OutboxEvent(
        "e3", "org", "notification.deliver", "del-1", {"delivery_id": "del-1"}, 0, None, now, None
    )
    traced = OutboxEvent(
        "e5",
        "org",
        "notification.deliver",
        "del-2",
        {"delivery_id": "del-2"},
        0,
        None,
        now,
        None,
        None,
        "00-" + "1" * 32 + "-" + "2" * 16 + "-01",
    )
    dispatcher.dispatch(run_event)
    dispatcher.dispatch(requeued)
    dispatcher.dispatch(notif)
    dispatcher.dispatch(traced)
    assert [c["args"] for c in run_calls] == [["run-1"], ["run-2"]]
    assert run_calls[0]["task_id"] == "outbox-e1" and run_calls[1]["task_id"] == "outbox-e2"
    assert [c["args"] for c in notif_calls] == [["del-1"], ["del-2"]]
    assert notif_calls[0]["task_id"] == "outbox-e3"
    assert "kwargs" not in notif_calls[0]
    assert notif_calls[1]["kwargs"] == {"traceparent": traced.traceparent}
    with pytest.raises(ValueError):
        dispatcher.dispatch(OutboxEvent("e4", "org", "unknown.event", "x", {}, 0, None, now, None))


def test_executor_retries_transient_errors_with_backoff(
    owner: ApiClient, worker: WorkerHarness, files_root, test_settings
) -> None:
    from tests.integration.conftest import SAMPLE_DIR

    files_source = register_file_source(owner, name="files", path=str(SAMPLE_DIR))
    discover_and_run(owner, worker, files_source["id"])
    asset = next(
        a
        for a in owner.get("/api/v1/assets").json()["items"]
        if a["qualified_name"] == "orders.csv"
    )
    accepted = owner.post(f"/api/v1/assets/{asset['id']}/profile-runs", json={"strategy": "FULL"})
    run_id = accepted.json()["run_id"]
    # Remove the outbox event from the worker path: drive the executor directly.
    repo = worker._repo()
    try:
        repo.session.execute(update(RunRow).where(RunRow.id == run_id).values(status="QUEUED"))
        from datasentinel_persistence.models import OutboxEventRow
        from sqlalchemy import delete

        repo.session.execute(delete(OutboxEventRow))
        repo.commit()
    finally:
        repo.close()

    class FlakyConnector:
        def __init__(self, inner, failures: int) -> None:
            self.inner = inner
            self.failures = failures

        def __getattr__(self, name):
            return getattr(self.inner, name)

        def profile(self, asset_ref, options):
            if self.failures > 0:
                self.failures -= 1
                raise ConnectorTransientError("Temporary source outage", code="source_unavailable")
            return self.inner.profile(asset_ref, options)

    state = {"failures": 1}

    class FlakyProvider:
        def open(self, source):
            return FlakyConnector(worker.provider.open(source), state["failures"])

    repo = worker._repo()
    try:
        executor = RunExecutor(repo, FlakyProvider(), test_settings)
        with pytest.raises(RetryLater) as exc:
            executor.execute(run_id)
        assert exc.value.code == "source_unavailable" and exc.value.delay_seconds >= 5.0
        requeued = repo.get_run_for_worker(run_id)
        assert requeued is not None
        assert requeued.status == "QUEUED" and requeued.attempt_count == 1
        assert requeued.error_code == "source_unavailable" and requeued.finished_at is None
        state["failures"] = 0
        assert executor.execute(run_id) == "SUCCEEDED"
        finished = repo.get_run_for_worker(run_id)
        assert (
            finished is not None and finished.status == "SUCCEEDED" and finished.attempt_count == 1
        )
        # Executing a finished run is a no-op.
        assert executor.execute(run_id) == "SUCCEEDED"
    finally:
        repo.close()


def test_executor_permanent_error_timeout_and_exhausted_retries(
    owner: ApiClient, worker: WorkerHarness, test_settings
) -> None:
    from tests.integration.conftest import SAMPLE_DIR

    files_source = register_file_source(owner, name="files", path=str(SAMPLE_DIR))
    discover_and_run(owner, worker, files_source["id"])
    asset = next(
        a
        for a in owner.get("/api/v1/assets").json()["items"]
        if a["qualified_name"] == "orders.csv"
    )

    def make_profile_run(max_attempts: int = 3) -> str:
        accepted = owner.post(
            f"/api/v1/assets/{asset['id']}/profile-runs", json={"strategy": "FULL"}
        )
        run_id = accepted.json()["run_id"]
        repo = worker._repo()
        try:
            from datasentinel_persistence.models import OutboxEventRow
            from sqlalchemy import delete

            repo.session.execute(
                update(RunRow)
                .where(RunRow.id == run_id)
                .values(status="QUEUED", max_attempts=max_attempts)
            )
            repo.session.execute(delete(OutboxEventRow))
            repo.commit()
        finally:
            repo.close()
        return run_id

    class RaisingConnector:
        def __init__(self, inner, exc_factory) -> None:
            self.inner = inner
            self.exc_factory = exc_factory

        def __getattr__(self, name):
            return getattr(self.inner, name)

        def profile(self, asset_ref, options):
            raise self.exc_factory()

    class RaisingProvider:
        def __init__(self, exc_factory) -> None:
            self.exc_factory = exc_factory

        def open(self, source):
            return RaisingConnector(worker.provider.open(source), self.exc_factory)

    # Permanent error: fails immediately without retry.
    run_id = make_profile_run()
    repo = worker._repo()
    try:
        executor = RunExecutor(
            repo,
            RaisingProvider(
                lambda: ConnectorNotFoundError("Asset vanished", code="asset_not_found")
            ),
            test_settings,
        )
        assert executor.execute(run_id) == "FAILED"
        run = repo.get_run_for_worker(run_id)
        assert run is not None and run.status == "FAILED" and run.error_code == "asset_not_found"
        assert run.attempt_count == 0 and run.error_message == "Asset vanished"
    finally:
        repo.close()

    # Timeout with no retries left -> TIMED_OUT.
    run_id = make_profile_run(max_attempts=1)
    repo = worker._repo()
    try:
        executor = RunExecutor(
            repo,
            RaisingProvider(
                lambda: ConnectorTimeoutError("Source timed out", code="query_timeout")
            ),
            test_settings,
        )
        assert executor.execute(run_id) == "TIMED_OUT"
        run = repo.get_run_for_worker(run_id)
        assert run is not None and run.status == "TIMED_OUT" and run.error_code == "query_timeout"
    finally:
        repo.close()

    # Exhausted transient retries -> FAILED.
    run_id = make_profile_run(max_attempts=1)
    repo = worker._repo()
    try:
        executor = RunExecutor(
            repo,
            RaisingProvider(lambda: ConnectorTransientError("Still down", code="connect_failed")),
            test_settings,
        )
        assert executor.execute(run_id) == "FAILED"
        run = repo.get_run_for_worker(run_id)
        assert run is not None and run.status == "FAILED" and run.error_code == "connect_failed"
    finally:
        repo.close()


def test_stuck_run_recovery(owner: ApiClient, worker: WorkerHarness, test_settings) -> None:
    from tests.integration.conftest import SAMPLE_DIR

    files_source = register_file_source(owner, name="files", path=str(SAMPLE_DIR))
    discover_and_run(owner, worker, files_source["id"])
    asset = next(
        a
        for a in owner.get("/api/v1/assets").json()["items"]
        if a["qualified_name"] == "orders.csv"
    )

    def make_claimed_run(
        attempt_count: int, max_attempts: int = 3, cancel_requested: bool = False
    ) -> str:
        accepted = owner.post(
            f"/api/v1/assets/{asset['id']}/profile-runs", json={"strategy": "FULL"}
        )
        run_id = accepted.json()["run_id"]
        repo = worker._repo()
        try:
            from datasentinel_persistence.models import OutboxEventRow
            from sqlalchemy import delete

            old = datetime.now(UTC) - timedelta(minutes=30)
            repo.session.execute(delete(OutboxEventRow))
            repo.session.execute(
                update(RunRow)
                .where(RunRow.id == run_id)
                .values(
                    status="RUNNING",
                    started_at=old,
                    heartbeat_at=old,
                    attempt_count=attempt_count,
                    max_attempts=max_attempts,
                    cancel_requested=cancel_requested,
                )
            )
            repo.commit()
        finally:
            repo.close()
        return run_id

    requeue_id = make_claimed_run(0)
    cancel_id = make_claimed_run(0, cancel_requested=True)
    exhausted_id = make_claimed_run(2, max_attempts=3)
    fresh_id = make_claimed_run(0)
    # Fresh run: heartbeat is recent -> must NOT be recovered.
    repo = worker._repo()
    try:
        repo.session.execute(
            update(RunRow).where(RunRow.id == fresh_id).values(heartbeat_at=datetime.now(UTC))
        )
        repo.commit()
        scheduler = SchedulerService(repo, run_max_attempts=3, stuck_after_seconds=60)
        result = scheduler.recover_stuck_runs()
        assert result == {"requeued": 1, "cancelled": 1, "timed_out": 1}
    finally:
        repo.close()
    assert owner.get(f"/api/v1/runs/{requeue_id}").json()["status"] == "QUEUED"
    assert owner.get(f"/api/v1/runs/{requeue_id}").json()["attempt_count"] == 1
    assert owner.get(f"/api/v1/runs/{cancel_id}").json()["status"] == "CANCELLED"
    exhausted = owner.get(f"/api/v1/runs/{exhausted_id}").json()
    assert exhausted["status"] == "TIMED_OUT" and exhausted["error_code"] == "worker_lost"
    assert owner.get(f"/api/v1/runs/{fresh_id}").json()["status"] == "RUNNING"
    # Recovery queued a replacement outbox event for the requeued run.
    pending = worker.pending_outbox()
    assert any(e.aggregate_id == requeue_id for e in pending)
    # While a run is RUNNING, a duplicate delivery is skipped (not re-executed).
    assert worker.execute_run(fresh_id) == "already_running"
    worker.drain()
    assert owner.get(f"/api/v1/runs/{requeue_id}").json()["status"] == "SUCCEEDED"


def test_outbox_dead_letter_poison_isolation_replay_and_advisory_locks(
    owner: ApiClient, worker: WorkerHarness
) -> None:
    me = owner.get("/api/v1/auth/me").json()
    org_id = me["organization"]["id"]
    now = datetime.now(UTC)
    repo = worker._repo()
    try:
        poison = repo.add_outbox_event(org_id, "unknown.event", "poison-1", {}, now)
        good = repo.add_outbox_event(org_id, "run.requested", "run-1", {"run_id": "run-1"}, now)
        repo.commit()
        delivered: list[str] = []

        class PoisonDispatcher:
            def dispatch(self, event) -> None:
                if event.event_type == "unknown.event":
                    raise ValueError("poison event")
                delivered.append(event.id)

        publisher = OutboxPublisher(repo, PoisonDispatcher())
        first = publisher.publish_pending(limit=10, max_attempts=2)
        assert first == {"fetched": 2, "published": 1, "failed": 1}
        assert delivered == [good.id]
        second = publisher.publish_pending(limit=10, max_attempts=2)
        assert second == {"fetched": 1, "published": 0, "failed": 1}
        # Dead letters are excluded from future batches (no head-of-line starvation).
        assert publisher.publish_pending(limit=10, max_attempts=2) == {
            "fetched": 0,
            "published": 0,
            "failed": 0,
        }
        dead = repo.list_dead_lettered_outbox(org_id, 10, None)
        assert [event.id for event in dead.items] == [poison.id]
        assert dead.items[0].dead_lettered_at is not None and dead.items[0].attempts == 2
    finally:
        repo.close()

    listed = owner.get("/api/v1/outbox/dead-letters")
    assert listed.status_code == 200, listed.text
    assert listed.json()["items"][0]["id"] == poison.id
    assert "traceparent" not in listed.text
    replayed = owner.post(f"/api/v1/outbox/dead-letters/{poison.id}/replay")
    assert replayed.status_code == 200, replayed.text
    assert replayed.json() == {"id": poison.id, "replayed": True}
    assert owner.post(f"/api/v1/outbox/dead-letters/{poison.id}/replay").status_code == 404
    audit_actions = [
        event["action"]
        for event in owner.get("/api/v1/audit-events", params={"limit": 200}).json()["items"]
    ]
    assert "outbox_event.replayed" in audit_actions

    # PostgreSQL session advisory lock serializes concurrent scheduler work.
    first_repo = worker._repo()
    second_repo = worker._repo()
    try:
        lock_name = "datasentinel:lock:test-advisory"
        assert first_repo.try_advisory_lock(lock_name) is True
        assert second_repo.try_advisory_lock(lock_name) is False
        first_repo.release_advisory_lock(lock_name)
        assert second_repo.try_advisory_lock(lock_name) is True
        second_repo.release_advisory_lock(lock_name)
    finally:
        first_repo.close()
        second_repo.close()
