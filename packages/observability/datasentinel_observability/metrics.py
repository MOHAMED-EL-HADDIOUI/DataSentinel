from __future__ import annotations

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    GCCollector,
    Histogram,
    ProcessCollector,
    generate_latest,
)

# Dedicated registry keeps metric names bounded and testable.
REGISTRY = CollectorRegistry(auto_describe=True)
ProcessCollector(namespace="datasentinel", registry=REGISTRY)
GCCollector(registry=REGISTRY)

API_REQUESTS_TOTAL = Counter(
    "datasentinel_api_requests_total",
    "Total HTTP API requests.",
    ["method", "route", "status"],
    registry=REGISTRY,
)
API_REQUEST_DURATION = Histogram(
    "datasentinel_api_request_duration_seconds",
    "HTTP API request latency in seconds.",
    ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1.0, 2.0, 5.0, 10.0),
    registry=REGISTRY,
)
RUNS_TOTAL = Counter(
    "datasentinel_runs_total",
    "Runs by terminal status and trigger type.",
    ["status", "trigger_type"],
    registry=REGISTRY,
)
RUN_DURATION = Histogram(
    "datasentinel_run_duration_seconds",
    "Run execution duration in seconds.",
    ["kind", "status"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 15, 30, 60, 300),
    registry=REGISTRY,
)
CHECKS_TOTAL = Counter(
    "datasentinel_checks_total",
    "Check outcomes by rule type, status and severity.",
    ["rule_type", "status", "severity"],
    registry=REGISTRY,
)
CHECKS_DURATION = Histogram(
    "datasentinel_check_duration_seconds",
    "Check execution duration in seconds.",
    ["rule_type"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 15, 30),
    registry=REGISTRY,
)
QUEUE_DEPTH = Gauge(
    "datasentinel_queue_depth",
    "Number of unpublished outbox events waiting for queue publication.",
    registry=REGISTRY,
)
OUTBOX_DEAD_LETTERS = Gauge(
    "datasentinel_outbox_dead_letters",
    "Number of dead-lettered outbox events requiring operator replay.",
    registry=REGISTRY,
)
DB_POOL_CONNECTIONS = Gauge(
    "datasentinel_db_pool_connections",
    "SQLAlchemy connection pool state for the API process.",
    ["state"],
    registry=REGISTRY,
)
for _pool_state in ("size", "checked_out", "checked_in", "overflow"):
    DB_POOL_CONNECTIONS.labels(state=_pool_state).set(0)
WORKER_TASKS_ACTIVE = Gauge(
    "datasentinel_worker_tasks_active",
    "Worker tasks currently executing in this process.",
    registry=REGISTRY,
)
CONNECTOR_ERRORS_TOTAL = Counter(
    "datasentinel_connector_errors_total",
    "Connector errors by connector type and category.",
    ["connector", "error_category"],
    registry=REGISTRY,
)
NOTIFICATIONS_TOTAL = Counter(
    "datasentinel_notifications_total",
    "Notification delivery attempts by channel and status.",
    ["channel", "status"],
    registry=REGISTRY,
)


def record_run(status: str, trigger_type: str) -> None:
    RUNS_TOTAL.labels(status=status, trigger_type=trigger_type).inc()


def record_run_duration(kind: str, status: str, seconds: float) -> None:
    RUN_DURATION.labels(kind=kind, status=status).observe(max(seconds, 0.0))


def record_check_outcome(rule_type: str, status: str, severity: str, seconds: float) -> None:
    CHECKS_TOTAL.labels(rule_type=rule_type, status=status, severity=severity).inc()
    CHECKS_DURATION.labels(rule_type=rule_type).observe(max(seconds, 0.0))


def record_connector_error(connector: str, error_category: str) -> None:
    CONNECTOR_ERRORS_TOTAL.labels(connector=connector, error_category=error_category).inc()


def record_notification(channel: str, status: str) -> None:
    NOTIFICATIONS_TOTAL.labels(channel=channel, status=status).inc()


def set_worker_tasks_active(value: float) -> None:
    WORKER_TASKS_ACTIVE.set(value)


def set_db_pool_metrics(pool: object) -> None:
    """Expose SQLAlchemy pool saturation gauges without coupling the DB adapter to metrics."""
    values = {
        "size": getattr(pool, "size", lambda: 0)(),
        "checked_out": getattr(pool, "checkedout", lambda: 0)(),
        "checked_in": getattr(pool, "checkedin", lambda: 0)(),
        "overflow": max(0, getattr(pool, "overflow", lambda: 0)()),
    }
    for state, value in values.items():
        DB_POOL_CONNECTIONS.labels(state=state).set(float(value))


def metrics_payload() -> tuple[bytes, str]:
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST
