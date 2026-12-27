from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx

from datasentinel.errors import APIConnectionError, APIError, DataSentinelError
from datasentinel.models import (
    Asset,
    ChannelTestResult,
    CheckResult,
    ConnectionTest,
    Contract,
    ContractVersion,
    DeadLetterEvent,
    DeadLetterReplay,
    Incident,
    NotificationChannel,
    NotificationDelivery,
    Organization,
    Page,
    Run,
    RunAccepted,
    Source,
    ValidationReport,
)

TERMINAL_RUN_STATUSES = {"SUCCEEDED", "FAILED", "CANCELLED", "TIMED_OUT"}


class _UnsetType:
    __slots__ = ()


UNSET = _UnsetType()


class _BaseAPI:
    def __init__(self, client: DataSentinelClient) -> None:
        self._client = client


class AuthAPI(_BaseAPI):
    def bootstrap_status(self) -> dict[str, Any]:
        return self._client._request("GET", "/api/v1/auth/bootstrap-status")

    def bootstrap(
        self, organization_name: str, email: str, display_name: str, password: str
    ) -> dict[str, Any]:
        data = self._client._request(
            "POST",
            "/api/v1/auth/bootstrap",
            json={
                "organization_name": organization_name,
                "email": email,
                "display_name": display_name,
                "password": password,
            },
        )
        self._client._capture_session(data)
        return data

    def login(
        self, email: str, password: str, organization_slug: str | None = None
    ) -> dict[str, Any]:
        data = self._client._request(
            "POST",
            "/api/v1/auth/login",
            json={"email": email, "password": password, "organization_slug": organization_slug},
        )
        self._client._capture_session(data)
        return data

    def logout(self) -> None:
        self._client._request("POST", "/api/v1/auth/logout")
        self._client._clear_session()

    def me(self) -> dict[str, Any]:
        return self._client._request("GET", "/api/v1/auth/me")

    def update_profile(self, display_name: str) -> dict[str, Any]:
        return self._client._request(
            "PATCH", "/api/v1/auth/me", json={"display_name": display_name}
        )

    def change_password(self, current_password: str, new_password: str) -> None:
        self._client._request(
            "POST",
            "/api/v1/auth/change-password",
            json={
                "current_password": current_password,
                "new_password": new_password,
            },
        )


class SourcesAPI(_BaseAPI):
    def list(self, limit: int = 50, cursor: str | None = None) -> Page[Source]:
        data = self._client._request(
            "GET", "/api/v1/data-sources", params={"limit": limit, "cursor": cursor}
        )
        return Page[Source].model_validate(data)

    def create(
        self,
        name: str,
        source_type: str,
        config_safe: dict[str, Any] | None = None,
        secret: dict[str, Any] | None = None,
    ) -> Source:
        return Source.model_validate(
            self._client._request(
                "POST",
                "/api/v1/data-sources",
                json={
                    "name": name,
                    "type": source_type,
                    "config_safe": config_safe or {},
                    "secret": secret,
                },
            )
        )

    def get(self, source_id: str) -> Source:
        return Source.model_validate(
            self._client._request("GET", f"/api/v1/data-sources/{source_id}")
        )

    def test(self, source_id: str) -> ConnectionTest:
        return ConnectionTest.model_validate(
            self._client._request("POST", f"/api/v1/data-sources/{source_id}/test")
        )

    def discover(self, source_id: str) -> RunAccepted:
        return RunAccepted.model_validate(
            self._client._request("POST", f"/api/v1/data-sources/{source_id}/discover")
        )


class AssetsAPI(_BaseAPI):
    def list(self, **params: Any) -> Page[Asset]:
        clean = {k: v for k, v in params.items() if v is not None}
        data = self._client._request("GET", "/api/v1/assets", params=clean)
        return Page[Asset].model_validate(data)

    def get(self, asset_id: str) -> Asset:
        return Asset.model_validate(self._client._request("GET", f"/api/v1/assets/{asset_id}"))

    def update_metadata(
        self,
        asset_id: str,
        *,
        owner: str | _UnsetType | None = UNSET,
        tags: list[str] | _UnsetType | None = UNSET,
        description: str | _UnsetType | None = UNSET,
    ) -> Asset:
        body: dict[str, Any] = {}
        if owner is not UNSET:
            body["owner"] = owner
        if tags is not UNSET:
            body["tags"] = tags
        if description is not UNSET:
            body["description"] = description
        return Asset.model_validate(
            self._client._request("PATCH", f"/api/v1/assets/{asset_id}", json=body)
        )

    def find_by_name(self, qualified_name: str, source_name: str | None = None) -> Asset | None:
        page = self.list(q=qualified_name, limit=200)
        candidates = [a for a in page.items if a.qualified_name == qualified_name]
        if source_name and len(candidates) > 1:
            sources = {s.name: s.id for s in self._client.sources.list(limit=200).items}
            source_id = sources.get(source_name)
            candidates = [a for a in candidates if a.data_source_id == source_id]
        return candidates[0] if candidates else None

    def latest_profile(self, asset_id: str) -> dict[str, Any] | None:
        data = self._client._request("GET", f"/api/v1/assets/{asset_id}/profile")
        return data.get("latest")

    def start_profile_run(self, asset_id: str, **options: Any) -> RunAccepted:
        return RunAccepted.model_validate(
            self._client._request("POST", f"/api/v1/assets/{asset_id}/profile-runs", json=options)
        )


class ContractsAPI(_BaseAPI):
    def validate(self, yaml_text: str) -> ValidationReport:
        return ValidationReport.model_validate(
            self._client._request("POST", "/api/v1/contracts/validate", json={"yaml": yaml_text})
        )

    def create(self, asset_id: str, name: str, yaml_text: str) -> Contract:
        return Contract.model_validate(
            self._client._request(
                "POST",
                "/api/v1/contracts",
                json={"asset_id": asset_id, "name": name, "yaml": yaml_text},
            )
        )

    def get(self, contract_id: str) -> Contract:
        return Contract.model_validate(
            self._client._request("GET", f"/api/v1/contracts/{contract_id}")
        )

    def update(self, contract_id: str, yaml_text: str, name: str | None = None) -> Contract:
        body: dict[str, Any] = {"yaml": yaml_text}
        if name:
            body["name"] = name
        return Contract.model_validate(
            self._client._request("PUT", f"/api/v1/contracts/{contract_id}", json=body)
        )

    def list(
        self, asset_id: str | None = None, status: str | None = None, limit: int = 50
    ) -> Page[Contract]:
        params: dict[str, Any] = {"limit": limit}
        if asset_id:
            params["asset_id"] = asset_id
        if status:
            params["status"] = status
        return Page[Contract].model_validate(
            self._client._request("GET", "/api/v1/contracts", params=params)
        )

    def versions(self, contract_id: str, limit: int = 50) -> Page[ContractVersion]:
        return Page[ContractVersion].model_validate(
            self._client._request(
                "GET", f"/api/v1/contracts/{contract_id}/versions", params={"limit": limit}
            )
        )

    def validate_for_contract(self, contract_id: str, yaml_text: str) -> ValidationReport:
        return ValidationReport.model_validate(
            self._client._request(
                "POST", f"/api/v1/contracts/{contract_id}/validate", json={"yaml": yaml_text}
            )
        )

    def set_status(self, contract_id: str, status: str) -> Contract:
        return Contract.model_validate(
            self._client._request(
                "POST", f"/api/v1/contracts/{contract_id}/status", json={"status": status}
            )
        )

    def start_run(self, contract_id: str, idempotency_key: str | None = None) -> RunAccepted:
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        return RunAccepted.model_validate(
            self._client._request("POST", f"/api/v1/contracts/{contract_id}/runs", headers=headers)
        )

    def run_and_wait(
        self, contract_id: str, timeout: float = 120.0, idempotency_key: str | None = None
    ) -> Run:
        accepted = self.start_run(contract_id, idempotency_key=idempotency_key)
        return self._client.runs.wait(accepted.run_id, timeout=timeout)


class RunsAPI(_BaseAPI):
    def get(self, run_id: str) -> Run:
        return Run.model_validate(self._client._request("GET", f"/api/v1/runs/{run_id}"))

    def list(self, **params: Any) -> Page[Run]:
        clean = {k: v for k, v in params.items() if v is not None}
        return Page[Run].model_validate(self._client._request("GET", "/api/v1/runs", params=clean))

    def results(self, run_id: str) -> list[CheckResult]:
        data = self._client._request("GET", f"/api/v1/runs/{run_id}/results")
        return [CheckResult.model_validate(item) for item in data.get("items", [])]

    def cancel(self, run_id: str) -> Run:
        return Run.model_validate(self._client._request("POST", f"/api/v1/runs/{run_id}/cancel"))

    def wait(
        self,
        run_id: str,
        timeout: float = 120.0,
        poll_interval: float = 0.5,
        on_poll: Callable[[Run], None] | None = None,
    ) -> Run:
        deadline = time.monotonic() + timeout
        last: Run | None = None
        while True:
            last = self.get(run_id)
            if on_poll:
                on_poll(last)
            if last.status in TERMINAL_RUN_STATUSES:
                return last
            if time.monotonic() >= deadline:
                raise DataSentinelError(
                    f"Run {run_id} did not finish within {timeout:g}s (last status: {last.status})"
                )
            time.sleep(poll_interval)


class IncidentsAPI(_BaseAPI):
    def list(self, **params: Any) -> Page[Incident]:
        clean = {k: v for k, v in params.items() if v is not None}
        return Page[Incident].model_validate(
            self._client._request("GET", "/api/v1/incidents", params=clean)
        )

    def get(self, incident_id: str) -> dict[str, Any]:
        return self._client._request("GET", f"/api/v1/incidents/{incident_id}")

    def acknowledge(self, incident_id: str, note: str | None = None) -> Incident:
        return Incident.model_validate(
            self._client._request(
                "POST", f"/api/v1/incidents/{incident_id}/acknowledge", json={"note": note}
            )
        )

    def resolve(self, incident_id: str, note: str) -> Incident:
        return Incident.model_validate(
            self._client._request(
                "POST", f"/api/v1/incidents/{incident_id}/resolve", json={"note": note}
            )
        )


class NotificationsAPI(_BaseAPI):
    def list(self, limit: int = 50, cursor: str | None = None) -> Page[NotificationChannel]:
        data = self._client._request(
            "GET",
            "/api/v1/notification-channels",
            params={"limit": limit, "cursor": cursor},
        )
        return Page[NotificationChannel].model_validate(data)

    def get(self, channel_id: str) -> NotificationChannel:
        return NotificationChannel.model_validate(
            self._client._request("GET", f"/api/v1/notification-channels/{channel_id}")
        )

    def create(
        self,
        name: str,
        channel_type: str,
        config: dict[str, Any] | None = None,
        secret: dict[str, Any] | None = None,
    ) -> NotificationChannel:
        return NotificationChannel.model_validate(
            self._client._request(
                "POST",
                "/api/v1/notification-channels",
                json={
                    "name": name,
                    "type": channel_type,
                    "config": config or {},
                    "secret": secret,
                },
            )
        )

    def update(
        self,
        channel_id: str,
        *,
        expected_version: int | None = None,
        name: str | _UnsetType = UNSET,
        enabled: bool | _UnsetType = UNSET,
        config: dict[str, Any] | _UnsetType = UNSET,
        secret: dict[str, Any] | _UnsetType | None = UNSET,
    ) -> NotificationChannel:
        body: dict[str, Any] = {}
        if expected_version is not None:
            body["expected_version"] = expected_version
        if name is not UNSET:
            body["name"] = name
        if enabled is not UNSET:
            body["enabled"] = enabled
        if config is not UNSET:
            body["config"] = config
        if secret is not UNSET:
            body["secret"] = secret
        return NotificationChannel.model_validate(
            self._client._request("PATCH", f"/api/v1/notification-channels/{channel_id}", json=body)
        )

    def test(self, channel_id: str) -> ChannelTestResult:
        return ChannelTestResult.model_validate(
            self._client._request("POST", f"/api/v1/notification-channels/{channel_id}/test")
        )

    def delete(self, channel_id: str) -> None:
        self._client._request("DELETE", f"/api/v1/notification-channels/{channel_id}")

    def deliveries(self, limit: int = 50) -> list[NotificationDelivery]:
        data = self._client._request(
            "GET", "/api/v1/notification-deliveries", params={"limit": limit}
        )
        return [NotificationDelivery.model_validate(item) for item in data.get("items", [])]

    def retry_delivery(self, delivery_id: str) -> NotificationDelivery:
        return NotificationDelivery.model_validate(
            self._client._request("POST", f"/api/v1/notification-deliveries/{delivery_id}/retry")
        )


class OperationsAPI(_BaseAPI):
    def dead_letters(self, limit: int = 50, cursor: str | None = None) -> Page[DeadLetterEvent]:
        data = self._client._request(
            "GET",
            "/api/v1/outbox/dead-letters",
            params={"limit": limit, "cursor": cursor},
        )
        return Page[DeadLetterEvent].model_validate(data)

    def replay_dead_letter(self, event_id: str) -> DeadLetterReplay:
        return DeadLetterReplay.model_validate(
            self._client._request("POST", f"/api/v1/outbox/dead-letters/{event_id}/replay")
        )


class LineageAPI(_BaseAPI):
    def get(self, asset_id: str) -> dict[str, Any]:
        return self._client._request("GET", f"/api/v1/lineage/{asset_id}")

    def get_all(self) -> dict[str, Any]:
        return self._client._request("GET", "/api/v1/lineage")

    def ingest_openlineage(self, event: dict[str, Any]) -> dict[str, Any]:
        return self._client._request("POST", "/api/v1/integrations/openlineage/events", json=event)

    def ingest_dbt(
        self, manifest: dict[str, Any], run_results: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"manifest": manifest}
        if run_results is not None:
            body["run_results"] = run_results
        return self._client._request("POST", "/api/v1/integrations/dbt/artifacts", json=body)


class DataSentinelClient:
    """Typed synchronous client for the DataSentinel REST API.

    Compatibility policy: the client matches the ``/api/v1`` surface of the same
    minor release; error envelopes and response shapes are covered by contract tests.
    """

    def __init__(
        self,
        base_url: str = "http://localhost:8000",
        api_key: str | None = None,
        *,
        timeout: float = 30.0,
        cookies: dict[str, str] | None = None,
        csrf_token: str | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.csrf_token = csrf_token
        self._owns_http = http_client is None
        self._http = http_client or httpx.Client(timeout=timeout, follow_redirects=False)
        if cookies:
            for name, value in cookies.items():
                self._http.cookies.set(name, value)
        self._timeout = timeout
        self.auth = AuthAPI(self)
        self.sources = SourcesAPI(self)
        self.assets = AssetsAPI(self)
        self.contracts = ContractsAPI(self)
        self.runs = RunsAPI(self)
        self.incidents = IncidentsAPI(self)
        self.notifications = NotificationsAPI(self)
        self.operations = OperationsAPI(self)
        self.lineage = LineageAPI(self)

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> DataSentinelClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # ---- session helpers (used by CLI login) ----
    def _capture_session(self, data: dict[str, Any]) -> None:
        if data.get("csrf_token"):
            self.csrf_token = str(data["csrf_token"])
        self.api_key = None

    def _clear_session(self) -> None:
        self._http.cookies.clear()
        self.csrf_token = None

    def session_state(self) -> dict[str, Any]:
        return {
            "cookies": dict(self._http.cookies),
            "csrf_token": self.csrf_token,
        }

    # ---- core HTTP ----
    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> Any:
        url = f"{self.base_url}{path}"
        merged: dict[str, str] = {}
        if self.api_key:
            merged["Authorization"] = f"Bearer {self.api_key}"
        if self.csrf_token and method.upper() not in {"GET", "HEAD"}:
            merged["X-CSRF-Token"] = self.csrf_token
        if headers:
            merged.update(headers)
        attempts = 3 if method.upper() == "GET" else 1
        response: httpx.Response | None = None
        for attempt in range(attempts):
            try:
                response = self._http.request(
                    method,
                    url,
                    params=params,
                    json=json,
                    headers=merged,
                    timeout=timeout or self._timeout,
                )
            except httpx.HTTPError as exc:
                if attempt < attempts - 1:
                    time.sleep(0.25 * (2**attempt))
                    continue
                raise APIConnectionError(
                    f"Could not reach DataSentinel API at {self.base_url}: {exc.__class__.__name__}"
                ) from exc
            if response.status_code >= 500 and attempt < attempts - 1:
                time.sleep(0.25 * (2**attempt))
                continue
            break
        assert response is not None
        if response.status_code >= 400:
            try:
                envelope = response.json().get("error", {})
            except Exception:
                envelope = {}
            raise APIError(
                response.status_code,
                str(envelope.get("code") or "http_error"),
                str(envelope.get("message") or f"Request failed with HTTP {response.status_code}"),
                field_errors=envelope.get("field_errors"),
                request_id=envelope.get("request_id"),
            )
        if response.status_code == 204 or not response.content:
            return None
        return response.json()

    # ---- top-level convenience ----
    def health(self) -> dict[str, Any]:
        return self._request("GET", "/health/ready")

    def overview(self) -> dict[str, Any]:
        return self._request("GET", "/api/v1/overview")

    def organizations(self) -> list[Organization]:
        data = self._request("GET", "/api/v1/organizations")
        return [Organization.model_validate(item) for item in data]
