from __future__ import annotations

from typing import Any, cast

import structlog
from datasentinel_application.models import OutboxEvent

log = structlog.get_logger("datasentinel.outbox")


class CeleryOutboxDispatcher:
    """Maps durable outbox events to idempotent Celery tasks."""

    def dispatch(self, event: OutboxEvent) -> None:
        from datasentinel_worker.tasks import deliver_notification, execute_run

        extra: dict[str, Any] = {}
        if event.traceparent:
            extra["kwargs"] = {"traceparent": event.traceparent}
        if event.event_type in {"run.requested", "run.requeued"}:
            run_id = event.payload_json.get("run_id") or event.aggregate_id
            cast(Any, execute_run).apply_async(args=[run_id], task_id=f"outbox-{event.id}", **extra)
            return
        if event.event_type == "notification.deliver":
            delivery_id = event.payload_json.get("delivery_id") or event.aggregate_id
            cast(Any, deliver_notification).apply_async(
                args=[delivery_id], task_id=f"outbox-{event.id}", **extra
            )
            return
        raise ValueError(f"Unknown outbox event type: {event.event_type}")
