from __future__ import annotations

from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

from datasentinel_application.execution import RetryLater, RunExecutor
from datasentinel_application.models import OutboxEvent
from datasentinel_application.notifications import DeliveryRetryableError, NotificationService
from datasentinel_outbound import HttpOutboundClient, SmtpEmailSender
from datasentinel_persistence import SqlAlchemyRepository
from fastapi.testclient import TestClient


class ApiClient:
    """Small stateful test client wrapping TestClient with CSRF handling."""

    def __init__(self, tc: TestClient) -> None:
        self.tc = tc
        self.csrf: str | None = None

    def _headers(self, extra: dict[str, str] | None = None, csrf: bool = True) -> dict[str, str]:
        headers: dict[str, str] = {}
        if csrf and self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        if extra:
            headers.update(extra)
        return headers

    def capture_csrf(self) -> None:
        self.csrf = self.tc.cookies.get("ds_csrf")

    def request(self, method: str, url: str, *, csrf: bool = True, **kwargs: Any):
        kwargs.setdefault("headers", {})
        kwargs["headers"] = self._headers(kwargs["headers"], csrf=csrf)
        return self.tc.request(method, url, **kwargs)

    def get(self, url: str, **kwargs: Any):
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any):
        return self.request("POST", url, **kwargs)

    def put(self, url: str, **kwargs: Any):
        return self.request("PUT", url, **kwargs)

    def patch(self, url: str, **kwargs: Any):
        return self.request("PATCH", url, **kwargs)

    def delete(self, url: str, **kwargs: Any):
        return self.request("DELETE", url, **kwargs)

    def bootstrap(
        self, email: str = "owner@example.com", password: str = "correct-horse-battery"
    ) -> dict[str, Any]:
        resp = self.request(
            "POST",
            "/api/v1/auth/bootstrap",
            json={
                "organization_name": "Test Org",
                "email": email,
                "display_name": "Owner",
                "password": password,
            },
            csrf=False,
        )
        assert resp.status_code == 201, resp.text
        self.capture_csrf()
        return resp.json()

    def login(
        self, email: str, password: str, organization_slug: str | None = None
    ) -> dict[str, Any]:
        resp = self.request(
            "POST",
            "/api/v1/auth/login",
            json={"email": email, "password": password, "organization_slug": organization_slug},
            csrf=False,
        )
        assert resp.status_code == 200, resp.text
        self.capture_csrf()
        return resp.json()


class WorkerHarness:
    """Drives outbox events through the real application executor in-process.

    Mirrors the Celery tasks (execute_run, deliver_notification, outbox publication)
    without needing a separate worker process, so tests exercise the same code.
    """

    def __init__(self, settings: Any, session_factory: Any, provider: Any, cipher: Any) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.provider = provider
        self.cipher = cipher
        self.outbound_http = HttpOutboundClient()
        self.email_sender = SmtpEmailSender()

    def _repo(self) -> SqlAlchemyRepository:
        return SqlAlchemyRepository(self.session_factory)

    def execute_run(self, run_id: str) -> str:
        repo = self._repo()
        try:
            executor = RunExecutor(repo, self.provider, self.settings)
            return executor.execute(run_id)
        finally:
            repo.close()

    def purge_retention(self) -> dict[str, dict[str, int]]:
        from datasentinel_application.workspace import WorkspaceService

        repo = self._repo()
        try:
            return WorkspaceService(repo).purge_all()
        finally:
            repo.close()

    def deliver(self, delivery_id: str) -> str:
        repo = self._repo()
        try:
            service = NotificationService(
                repo,
                self.cipher,
                self.settings,
                outbound_http=self.outbound_http,
                email_sender=self.email_sender,
            )
            return service.deliver(delivery_id)
        finally:
            repo.close()

    def _dispatch(self, event: OutboxEvent) -> None:
        if event.event_type in {"run.requested", "run.requeued"}:
            run_id = event.payload_json.get("run_id") or event.aggregate_id
            with suppress(RetryLater):
                self.execute_run(run_id)
        elif event.event_type == "notification.deliver":
            delivery_id = event.payload_json.get("delivery_id") or event.aggregate_id
            with suppress(DeliveryRetryableError):
                self.deliver(delivery_id)

    def drain(self, max_events: int = 200) -> dict[str, int]:
        processed = {"runs": 0, "deliveries": 0, "published": 0}
        for _ in range(max_events):
            repo = self._repo()
            try:
                events = repo.list_unpublished_outbox(20)
                if not events:
                    break
                for event in events:
                    try:
                        self._dispatch(event)
                    finally:
                        repo.mark_outbox_published(event.id, datetime.now(UTC))
                        repo.commit()
                    if event.event_type in {"run.requested", "run.requeued"}:
                        processed["runs"] += 1
                    else:
                        processed["deliveries"] += 1
                    processed["published"] += 1
            finally:
                repo.close()
        return processed

    def pending_outbox(self) -> list[OutboxEvent]:
        repo = self._repo()
        try:
            return repo.list_unpublished_outbox(500)
        finally:
            repo.close()

    def all_deliveries(self, org_id: str) -> list[Any]:
        repo = self._repo()
        try:
            return repo.list_deliveries(org_id, 200)
        finally:
            repo.close()
