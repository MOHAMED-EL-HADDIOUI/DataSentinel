from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

import structlog
from croniter import croniter
from datasentinel_contracts import ScheduleMode, parse_contract_spec
from datasentinel_domain.enums import RunKind, RunStatus, RunTrigger

from datasentinel_application.models import OutboxEvent, Run
from datasentinel_application.ports import Repository
from datasentinel_application.transactions import transactional_service

log = structlog.get_logger("datasentinel.outbox")


class OutboxDispatcher(Protocol):
    def dispatch(self, event: OutboxEvent) -> None: ...


class OutboxPublisher:
    """Publishes transactional outbox rows to the queue adapter (at-least-once)."""

    def __init__(self, repo: Repository, dispatcher: OutboxDispatcher) -> None:
        self.repo = repo
        self.dispatcher = dispatcher

    def publish_pending(self, limit: int = 100, *, max_attempts: int = 10) -> dict[str, int]:
        events = self.repo.list_unpublished_outbox(limit)
        published = failed = 0
        for event in events:
            try:
                self.dispatcher.dispatch(event)
            except Exception as exc:
                self.repo.rollback()
                now = datetime.now(UTC)
                dead_lettered = self.repo.mark_outbox_attempt_failed(
                    event.id, exc.__class__.__name__, max_attempts=max_attempts, now=now
                )
                self.repo.commit()
                failed += 1
                if dead_lettered:
                    log.warning(
                        "outbox_event_dead_lettered",
                        event_id=event.id,
                        event_type=event.event_type,
                        attempts=max_attempts,
                        error=exc.__class__.__name__,
                    )
                continue
            self.repo.mark_outbox_published(event.id, datetime.now(UTC))
            self.repo.commit()
            published += 1
        return {"fetched": len(events), "published": published, "failed": failed}

    def queue_depth(self, limit: int = 500) -> int:
        return len(self.repo.list_unpublished_outbox(limit))

    def dead_letter_count(self) -> int:
        return self.repo.count_dead_lettered_outbox()


def scheduled_fire_minute(spec_json: dict[str, Any], now_utc: datetime) -> datetime | None:
    """Return the UTC minute bucket if the contract schedule fires in the current minute."""
    spec = parse_contract_spec(spec_json)
    sched = spec.schedule
    if sched.mode != ScheduleMode.DATASENTINEL or not sched.cron:
        return None
    tz = ZoneInfo(sched.timezone)
    local_now = now_utc.astimezone(tz)
    minute_local = local_now.replace(second=0, microsecond=0)
    try:
        it = croniter(sched.cron, minute_local + timedelta(minutes=1))
        prev = it.get_prev(datetime)
    except (ValueError, KeyError):
        return None
    if prev.tzinfo is None:
        prev = prev.replace(tzinfo=tz)
    prev_local = prev.astimezone(tz).replace(second=0, microsecond=0)
    if prev_local == minute_local:
        return minute_local.astimezone(UTC)
    return None


@transactional_service
class SchedulerService:
    def __init__(
        self, repo: Repository, *, run_max_attempts: int = 3, stuck_after_seconds: int = 300
    ) -> None:
        self.repo = repo
        self.run_max_attempts = run_max_attempts
        self.stuck_after_seconds = stuck_after_seconds

    def enqueue_due_runs(self, now_utc: datetime | None = None) -> dict[str, int]:
        now = now_utc or datetime.now(UTC)
        due = created = 0
        cursor: str | None = None
        while True:
            page = self.repo.list_scheduled_contracts(200, cursor)
            for contract in page.items:
                if contract.current is None or contract.status != "ACTIVE":
                    continue
                try:
                    fire = scheduled_fire_minute(contract.current.spec_json, now)
                except Exception:
                    continue
                if fire is None:
                    continue
                due += 1
                idem = f"schedule:{contract.id}:{fire.strftime('%Y%m%dT%H%M')}"
                run = Run(
                    id=str(uuid.uuid4()),
                    organization_id=contract.organization_id,
                    asset_id=contract.asset_id,
                    contract_version_id=contract.current.id,
                    kind=RunKind.VALIDATION.value,
                    trigger_type=RunTrigger.SCHEDULE.value,
                    status=RunStatus.QUEUED.value,
                    idempotency_key=idem,
                    attempt_count=0,
                    max_attempts=self.run_max_attempts,
                    cancel_requested=False,
                    queued_at=now,
                    started_at=None,
                    finished_at=None,
                    heartbeat_at=None,
                    error_code=None,
                    error_message=None,
                    summary_json={},
                    params_json={"contract_id": contract.id, "scheduled_for": fire.isoformat()},
                    created_by=None,
                    created_at=now,
                )
                _, was_created = self.repo.create_run(run)
                self.repo.commit()
                if was_created:
                    created += 1
            if not page.next_cursor:
                break
            cursor = page.next_cursor
        return {"due": due, "created": created}

    def recover_stuck_runs(self, now_utc: datetime | None = None) -> dict[str, int]:
        now = now_utc or datetime.now(UTC)
        cutoff = now - timedelta(seconds=self.stuck_after_seconds)
        stuck = self.repo.list_stuck_runs(cutoff, limit=100)
        requeued = cancelled = timed_out = 0
        for run in stuck:
            if run.cancel_requested:
                self.repo.finish_run(
                    run.id,
                    RunStatus.CANCELLED.value,
                    {"cancel_requested": True, "recovered": True},
                    now,
                )
                cancelled += 1
            elif run.attempt_count + 1 < run.max_attempts:
                self.repo.requeue_run(
                    run.id, "worker_lost", "Worker stopped responding; run requeued", now
                )
                self.repo.add_outbox_event(
                    run.organization_id, "run.requested", run.id, {"run_id": run.id}, now
                )
                requeued += 1
            else:
                self.repo.finish_run(
                    run.id,
                    RunStatus.TIMED_OUT.value,
                    {"recovered": True},
                    now,
                    error_code="worker_lost",
                    error_message="Worker stopped responding and retries were exhausted",
                )
                timed_out += 1
            self.repo.commit()
        return {"requeued": requeued, "cancelled": cancelled, "timed_out": timed_out}
