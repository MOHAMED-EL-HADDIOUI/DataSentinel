from __future__ import annotations

from celery import Celery
from celery.signals import setup_logging, worker_process_init
from datasentinel_application.settings import get_settings
from datasentinel_observability import configure_logging


def create_celery_app() -> Celery:
    settings = get_settings()
    app = Celery(
        "datasentinel",
        broker=settings.celery_broker_url,
        backend=settings.celery_result_backend,
        include=["datasentinel_worker.tasks"],
    )
    app.conf.update(
        task_default_queue="datasentinel",
        task_acks_late=True,
        task_acks_on_failure_or_timeout=False,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        broker_connection_retry_on_startup=True,
        task_track_started=True,
        timezone="UTC",
        enable_utc=True,
        task_soft_time_limit=settings.run_timeout_seconds,
        task_time_limit=settings.run_timeout_seconds + 60,
        result_expires=3600,
        beat_schedule={
            "publish-outbox": {
                "task": "datasentinel_worker.tasks.publish_outbox",
                "schedule": 2.0,
                "options": {"expires": 5},
            },
            "enqueue-scheduled-runs": {
                "task": "datasentinel_worker.tasks.enqueue_scheduled_runs",
                "schedule": 20.0,
                "options": {"expires": 25},
            },
            "recover-stuck-runs": {
                "task": "datasentinel_worker.tasks.recover_stuck_runs",
                "schedule": 30.0,
                "options": {"expires": 35},
            },
            "purge-retention": {
                "task": "datasentinel_worker.tasks.purge_retention",
                "schedule": 3600.0,
                "options": {"expires": 300},
            },
        },
    )

    @setup_logging.connect
    def _configure_logging(**_kwargs) -> None:  # pragma: no cover - signal hook
        s = get_settings()
        configure_logging(s.log_level, json_logs=s.is_production)

    @worker_process_init.connect
    def _init_process(**_kwargs) -> None:  # pragma: no cover - signal hook
        from datasentinel_worker.context import get_runtime

        get_runtime()

    return app


celery_app = create_celery_app()
