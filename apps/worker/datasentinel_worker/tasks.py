from __future__ import annotations

import time
import uuid
from typing import Any

import structlog
from celery.exceptions import MaxRetriesExceededError
from datasentinel_application.execution import RetryLater, RunExecutor
from datasentinel_application.notifications import DeliveryRetryableError, NotificationService
from datasentinel_application.scheduling import OutboxPublisher, SchedulerService
from datasentinel_application.workspace import WorkspaceService
from datasentinel_domain.enums import TERMINAL_RUN_STATUSES, RunStatus
from datasentinel_observability.metrics import (
    OUTBOX_DEAD_LETTERS,
    QUEUE_DEPTH,
    record_check_outcome,
    record_connector_error,
    record_notification,
    record_run,
    record_run_duration,
    set_worker_tasks_active,
)

from datasentinel_worker.celery_app import celery_app
from datasentinel_worker.context import advisory_locked, get_runtime, redis_client
from datasentinel_worker.outbox import CeleryOutboxDispatcher
from datasentinel_worker.tracing import traced_task

log = structlog.get_logger("datasentinel.tasks")
MAX_TASK_RETRIES = 8


def _acquire_lock(client: Any, name: str, ttl: int) -> tuple[bool, str | None]:
    if client is None:
        return True, None
    token = uuid.uuid4().hex
    try:
        acquired = client.set(name, token, nx=True, ex=ttl)
        return bool(acquired), token
    except Exception:
        return True, None


_RELEASE_LOCK_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('del', KEYS[1])
end
return 0
"""


def _release_lock(client: Any, name: str, token: str | None) -> None:
    if client is None or token is None:
        return
    try:
        if hasattr(client, "eval"):
            client.eval(_RELEASE_LOCK_SCRIPT, 1, name, token)
        elif client.get(name) == token.encode():
            client.delete(name)
    except Exception:
        pass


@celery_app.task(bind=True, name="datasentinel_worker.tasks.execute_run", acks_late=True)
@traced_task("execute_run")
def execute_run(self: Any, run_id: str, traceparent: str | None = None) -> str:
    del traceparent
    runtime = get_runtime()
    set_worker_tasks_active(1)
    started = time.perf_counter()
    try:
        with runtime.repository() as repo:
            executor = RunExecutor(repo, runtime.provider, runtime.settings)
            before = executor.get_run_snapshot(run_id)
            try:
                result = executor.execute(run_id)
            except RetryLater as exc:
                log.info(
                    "run_retry_scheduled",
                    run_id=run_id,
                    delay_seconds=round(exc.delay_seconds, 2),
                    code=exc.code,
                )
                try:
                    raise self.retry(
                        exc=exc, countdown=exc.delay_seconds, max_retries=MAX_TASK_RETRIES
                    )
                except MaxRetriesExceededError:
                    executor.fail_retry_exhausted(run_id)
                    return "failed"
            after = executor.get_run_snapshot(run_id)
            if after is not None and after.status in {s.value for s in TERMINAL_RUN_STATUSES}:
                record_run(after.status, after.trigger_type)
                if after.finished_at is not None and after.started_at is not None:
                    record_run_duration(
                        after.kind,
                        after.status,
                        (after.finished_at - after.started_at).total_seconds(),
                    )
                else:
                    record_run_duration(after.kind, after.status, time.perf_counter() - started)
                if after.kind == "VALIDATION":
                    for res in executor.list_check_results(after.id):
                        record_check_outcome(
                            res.rule_type, res.status, res.severity, res.duration_ms / 1000.0
                        )
                if after.status in {RunStatus.FAILED.value, RunStatus.TIMED_OUT.value}:
                    record_connector_error(
                        connector=before.kind.lower() if before else "unknown",
                        error_category=after.error_code or "unknown",
                    )
            log.info("task_completed", task="execute_run", run_id=run_id, result=result)
            return result
    finally:
        set_worker_tasks_active(0)


@celery_app.task(bind=True, name="datasentinel_worker.tasks.deliver_notification", acks_late=True)
@traced_task("deliver_notification")
def deliver_notification(self: Any, delivery_id: str, traceparent: str | None = None) -> str:
    del traceparent
    runtime = get_runtime()
    with runtime.repository() as repo:
        service = NotificationService(
            repo,
            runtime.cipher,
            runtime.settings,
            outbound_http=runtime.outbound_http,
            email_sender=runtime.email_sender,
        )
        channel_type = service.delivery_channel_type(delivery_id)
        try:
            result = service.deliver(delivery_id)
        except DeliveryRetryableError as exc:
            try:
                raise self.retry(exc=exc, countdown=exc.retry_after_seconds, max_retries=4)
            except MaxRetriesExceededError:
                return "failed"
        record_notification(channel_type, result)
        log.info(
            "task_completed",
            task="deliver_notification",
            delivery_id=delivery_id,
            result=result,
            channel_type=channel_type,
        )
        return result


@celery_app.task(name="datasentinel_worker.tasks.publish_outbox")
@traced_task("publish_outbox")
def publish_outbox() -> dict[str, int]:
    runtime = get_runtime()
    client = redis_client()
    lock_name = "datasentinel:lock:publish_outbox"
    acquired, token = _acquire_lock(client, lock_name, 10)
    if not acquired:
        return {"fetched": 0, "published": 0, "failed": 0, "skipped": 1}
    try:
        with advisory_locked(runtime, lock_name) as repo:
            if repo is None:
                return {"fetched": 0, "published": 0, "failed": 0, "skipped": 1}
            publisher = OutboxPublisher(repo, CeleryOutboxDispatcher())
            result = publisher.publish_pending(
                limit=100, max_attempts=runtime.settings.outbox_max_attempts
            )
            QUEUE_DEPTH.set(publisher.queue_depth(500))
            OUTBOX_DEAD_LETTERS.set(float(publisher.dead_letter_count()))
            return result
    finally:
        _release_lock(client, lock_name, token)


@celery_app.task(name="datasentinel_worker.tasks.enqueue_scheduled_runs")
@traced_task("enqueue_scheduled_runs")
def enqueue_scheduled_runs() -> dict[str, int]:
    runtime = get_runtime()
    client = redis_client()
    lock_name = "datasentinel:lock:enqueue_scheduled_runs"
    acquired, token = _acquire_lock(client, lock_name, 25)
    if not acquired:
        return {"due": 0, "created": 0, "skipped": 1}
    try:
        with advisory_locked(runtime, lock_name) as repo:
            if repo is None:
                return {"due": 0, "created": 0, "skipped": 1}
            service = SchedulerService(
                repo,
                run_max_attempts=runtime.settings.run_max_attempts,
                stuck_after_seconds=runtime.settings.run_stuck_after_seconds,
            )
            return service.enqueue_due_runs()
    finally:
        _release_lock(client, lock_name, token)


@celery_app.task(name="datasentinel_worker.tasks.recover_stuck_runs")
@traced_task("recover_stuck_runs")
def recover_stuck_runs() -> dict[str, int]:
    runtime = get_runtime()
    client = redis_client()
    lock_name = "datasentinel:lock:recover_stuck_runs"
    acquired, token = _acquire_lock(client, lock_name, 25)
    if not acquired:
        return {"requeued": 0, "cancelled": 0, "timed_out": 0, "skipped": 1}
    try:
        with advisory_locked(runtime, lock_name) as repo:
            if repo is None:
                return {"requeued": 0, "cancelled": 0, "timed_out": 0, "skipped": 1}
            service = SchedulerService(
                repo,
                run_max_attempts=runtime.settings.run_max_attempts,
                stuck_after_seconds=runtime.settings.run_stuck_after_seconds,
            )
            return service.recover_stuck_runs()
    finally:
        _release_lock(client, lock_name, token)


@celery_app.task(name="datasentinel_worker.tasks.purge_retention")
@traced_task("purge_retention")
def purge_retention() -> dict[str, Any]:
    runtime = get_runtime()
    client = redis_client()
    lock_name = "datasentinel:lock:purge_retention"
    acquired, token = _acquire_lock(client, lock_name, 120)
    if not acquired:
        return {"organizations": 0, "skipped": 1}
    try:
        with advisory_locked(runtime, lock_name) as repo:
            if repo is None:
                return {"organizations": 0, "skipped": 1}
            service = WorkspaceService(repo)
            results = service.purge_all()
            deleted = sum(sum(counts.values()) for counts in results.values())
            if results:
                log.info(
                    "retention_purge_completed",
                    organizations=len(results),
                    deleted_rows=deleted,
                )
            return {"organizations": len(results), "deleted_rows": deleted, "results": results}
    finally:
        _release_lock(client, lock_name, token)
