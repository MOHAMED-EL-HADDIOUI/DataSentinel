from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import Any

from datasentinel_application.ports import SecretCipher
from datasentinel_application.security import FernetSecretCipher
from datasentinel_application.settings import Settings, get_settings
from datasentinel_connectors_factory import DefaultConnectorProvider
from datasentinel_observability import configure_logging, setup_tracing
from datasentinel_outbound import HttpOutboundClient, SmtpEmailSender
from datasentinel_persistence import (
    SqlAlchemyRepository,
    create_engine_from_settings,
    create_session_factory,
    instrument_sqlalchemy_engine,
)


class WorkerRuntime:
    """Lazily built process-wide runtime shared by Celery tasks."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        tracing_enabled = bool(settings.otel_exporter_otlp_endpoint or settings.is_production)
        if tracing_enabled:
            setup_tracing(
                f"{settings.otel_service_name}-worker",
                settings.otel_exporter_otlp_endpoint,
            )
        self.engine = create_engine_from_settings(settings)
        if tracing_enabled:
            instrument_sqlalchemy_engine(self.engine)
        self.session_factory = create_session_factory(self.engine)
        self.cipher: SecretCipher = FernetSecretCipher(settings.fernet_key())
        self.provider = DefaultConnectorProvider(self.cipher, settings)
        self.outbound_http = HttpOutboundClient()
        self.email_sender = SmtpEmailSender()

    @contextmanager
    def repository(self) -> Iterator[SqlAlchemyRepository]:
        repo = SqlAlchemyRepository(self.session_factory)
        try:
            yield repo
        finally:
            repo.close()


@contextmanager
def advisory_locked(runtime: Any, name: str) -> Iterator[SqlAlchemyRepository | None]:
    """Open a repository session and acquire the database scheduler lock for this task."""
    with runtime.repository() as repo:
        if not repo.try_advisory_lock(name):
            yield None
            return
        try:
            yield repo
        finally:
            repo.release_advisory_lock(name)


@lru_cache(maxsize=1)
def get_runtime() -> WorkerRuntime:
    settings = get_settings()
    configure_logging(settings.log_level, json_logs=settings.is_production)
    return WorkerRuntime(settings)


def reset_runtime_for_tests() -> None:
    get_runtime.cache_clear()


def redis_client() -> Any | None:
    """Best-effort Valkey/Redis client used only for scheduler/publisher locks."""
    settings = get_runtime().settings
    try:
        import redis

        client = redis.Redis.from_url(
            settings.celery_broker_url, socket_connect_timeout=2, socket_timeout=2
        )
        client.ping()
        return client
    except Exception:
        return None
