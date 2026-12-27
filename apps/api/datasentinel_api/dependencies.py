from __future__ import annotations

import hmac
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from datasentinel_application.assets import AssetService
from datasentinel_application.auth import AuthService
from datasentinel_application.contracts import ContractService
from datasentinel_application.incidents import IncidentService
from datasentinel_application.lineage import LineageService
from datasentinel_application.models import Principal
from datasentinel_application.notifications import NotificationService
from datasentinel_application.outbox_admin import OutboxAdminService
from datasentinel_application.overview import OverviewService
from datasentinel_application.runs import RunService
from datasentinel_application.security import FernetSecretCipher
from datasentinel_application.settings import Settings
from datasentinel_application.sources import SourceService
from datasentinel_application.workspace import WorkspaceService
from datasentinel_connectors_factory import DefaultConnectorProvider
from datasentinel_outbound import HttpOutboundClient, SmtpEmailSender
from datasentinel_persistence import SqlAlchemyRepository
from fastapi import Request

from datasentinel_api.errors import ApiError

SESSION_COOKIE = "ds_session"
CSRF_COOKIE = "ds_csrf"
_MUTATING = {"POST", "PUT", "PATCH", "DELETE"}


@dataclass
class AppState:
    settings: Settings
    session_factory: Any
    cipher: FernetSecretCipher
    provider: DefaultConnectorProvider
    rate_limiter: Any
    outbound_http: Any
    email_sender: Any

    @classmethod
    def build(
        cls, settings: Settings, session_factory: Any, cipher: FernetSecretCipher, rate_limiter: Any
    ) -> AppState:
        provider = DefaultConnectorProvider(cipher, settings)
        return cls(
            settings=settings,
            session_factory=session_factory,
            cipher=cipher,
            provider=provider,
            rate_limiter=rate_limiter,
            outbound_http=HttpOutboundClient(),
            email_sender=SmtpEmailSender(),
        )


def get_app_state(request: Request) -> AppState:
    state: AppState = request.app.state.app_state
    return state


@contextmanager
def _auth_service_scope(request: Request) -> Iterator[AuthService]:
    """Short-lived AuthService scope; closes its repository before route services run."""
    state = get_app_state(request)
    repo = SqlAlchemyRepository(state.session_factory)
    try:
        yield AuthService(
            repo,
            session_ttl_hours=state.settings.session_ttl_hours,
            settings=state.settings,
            email_sender=state.email_sender,
        )
    finally:
        repo.close()


# Concrete dependency factories (FastAPI resolves `Depends(...)` callables).
def auth_service(request: Request) -> Iterator[AuthService]:
    with _auth_service_scope(request) as service:
        yield service


def source_service(request: Request) -> Iterator[SourceService]:
    state = get_app_state(request)
    repo = SqlAlchemyRepository(state.session_factory)
    try:
        yield SourceService(
            repo, state.provider, state.cipher, run_max_attempts=state.settings.run_max_attempts
        )
    finally:
        repo.close()


def asset_service(request: Request) -> Iterator[AssetService]:
    state = get_app_state(request)
    repo = SqlAlchemyRepository(state.session_factory)
    try:
        yield AssetService(repo, run_max_attempts=state.settings.run_max_attempts)
    finally:
        repo.close()


def contract_service(request: Request) -> Iterator[ContractService]:
    state = get_app_state(request)
    repo = SqlAlchemyRepository(state.session_factory)
    try:
        yield ContractService(repo)
    finally:
        repo.close()


def run_service(request: Request) -> Iterator[RunService]:
    state = get_app_state(request)
    repo = SqlAlchemyRepository(state.session_factory)
    try:
        yield RunService(repo, run_max_attempts=state.settings.run_max_attempts)
    finally:
        repo.close()


def incident_service(request: Request) -> Iterator[IncidentService]:
    state = get_app_state(request)
    repo = SqlAlchemyRepository(state.session_factory)
    try:
        yield IncidentService(repo)
    finally:
        repo.close()


def lineage_service(request: Request) -> Iterator[LineageService]:
    state = get_app_state(request)
    repo = SqlAlchemyRepository(state.session_factory)
    try:
        yield LineageService(repo)
    finally:
        repo.close()


def notification_service(request: Request) -> Iterator[NotificationService]:
    state = get_app_state(request)
    repo = SqlAlchemyRepository(state.session_factory)
    try:
        yield NotificationService(
            repo,
            state.cipher,
            state.settings,
            outbound_http=state.outbound_http,
            email_sender=state.email_sender,
        )
    finally:
        repo.close()


def outbox_admin_service(request: Request) -> Iterator[OutboxAdminService]:
    state = get_app_state(request)
    repo = SqlAlchemyRepository(state.session_factory)
    try:
        yield OutboxAdminService(repo)
    finally:
        repo.close()


def workspace_service(request: Request) -> Iterator[WorkspaceService]:
    state = get_app_state(request)
    repo = SqlAlchemyRepository(state.session_factory)
    try:
        yield WorkspaceService(repo)
    finally:
        repo.close()


def overview_service(request: Request) -> Iterator[OverviewService]:
    state = get_app_state(request)
    repo = SqlAlchemyRepository(state.session_factory)
    try:
        yield OverviewService(repo)
    finally:
        repo.close()


def _extract_bearer(request: Request) -> str | None:
    header = request.headers.get("authorization")
    if not header:
        return None
    parts = header.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1].strip() or None


def _resolve_optional_principal(request: Request, auth: AuthService) -> Principal | None:
    bearer = _extract_bearer(request)
    if bearer:
        if not bearer.startswith("ds_"):
            raise ApiError(401, "invalid_api_key", "Invalid API key")
        principal = auth.authenticate_api_key(bearer)
        if principal is None:
            raise ApiError(401, "invalid_api_key", "Invalid, expired or revoked API key")
        return principal
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        return auth.authenticate_session(token)
    return None


def _resolve_optional_principal_for_request(request: Request) -> Principal | None:
    # Authentication uses its own short-lived session so that a request which also
    # opens a route-level service does not hold two pooled connections at once.
    with _auth_service_scope(request) as auth:
        return _resolve_optional_principal(request, auth)


def get_optional_principal(request: Request) -> Principal | None:
    """Resolve a session/API-key principal when present, without requiring authentication."""
    return _resolve_optional_principal_for_request(request)


def get_principal(request: Request) -> Principal:
    """Authenticate the caller via API key (Bearer) or HttpOnly session cookie.

    Cookie-authenticated mutating requests must also present the double-submit
    CSRF token from the ``ds_csrf`` cookie in the ``X-CSRF-Token`` header.
    """
    principal = _resolve_optional_principal_for_request(request)
    if principal is None:
        raise ApiError(401, "unauthenticated", "Authentication required")
    if principal.auth_type == "session" and request.method.upper() in _MUTATING:
        header_token = request.headers.get("x-csrf-token", "")
        cookie_token = request.cookies.get(CSRF_COOKIE, "")
        if (
            not header_token
            or not cookie_token
            or not hmac.compare_digest(header_token, cookie_token)
        ):
            raise ApiError(403, "csrf_failed", "Missing or invalid CSRF token")
    return principal


def error_body(
    code: str, message: str, request: Request, field_errors: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "error": {
            "code": code,
            "message": message,
            "request_id": getattr(request.state, "request_id", None),
        }
    }
    if field_errors:
        body["error"]["field_errors"] = field_errors
    return body


def new_id() -> str:
    return str(uuid.uuid4())


def parse_json_cookie(value: str | None) -> str | None:
    return value if value else None


__all__ = [
    "CSRF_COOKIE",
    "SESSION_COOKIE",
    "AppState",
    "asset_service",
    "auth_service",
    "contract_service",
    "error_body",
    "get_app_state",
    "get_principal",
    "incident_service",
    "lineage_service",
    "notification_service",
    "overview_service",
    "run_service",
    "source_service",
    "workspace_service",
]
