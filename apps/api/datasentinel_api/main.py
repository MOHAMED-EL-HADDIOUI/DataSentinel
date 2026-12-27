from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import structlog
from datasentinel_application.security import FernetSecretCipher
from datasentinel_application.settings import Settings, get_settings
from datasentinel_connectors_base.errors import ConnectorError
from datasentinel_contracts import ContractValidationError
from datasentinel_domain.errors import (
    ConflictError,
    DataSentinelError,
    NotFoundError,
    PermissionDeniedError,
    RuleError,
    StateTransitionError,
)
from datasentinel_observability import configure_logging, setup_tracing
from datasentinel_persistence import (
    create_engine_from_settings,
    create_session_factory,
    instrument_sqlalchemy_engine,
)
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from datasentinel_api.dependencies import AppState, error_body
from datasentinel_api.errors import ApiError
from datasentinel_api.middleware.request_context import RequestContextMiddleware
from datasentinel_api.rate_limit import build_rate_limiter
from datasentinel_api.routes import system as system_routes
from datasentinel_api.routes.v1 import assets as assets_routes
from datasentinel_api.routes.v1 import auth as auth_routes
from datasentinel_api.routes.v1 import contracts as contracts_routes
from datasentinel_api.routes.v1 import incidents as incidents_routes
from datasentinel_api.routes.v1 import lineage as lineage_routes
from datasentinel_api.routes.v1 import notifications as notifications_routes
from datasentinel_api.routes.v1 import operations as operations_routes
from datasentinel_api.routes.v1 import overview as overview_routes
from datasentinel_api.routes.v1 import runs as runs_routes
from datasentinel_api.routes.v1 import sources as sources_routes
from datasentinel_api.routes.v1 import workspace as workspace_routes
from datasentinel_api.tracing import bind_request_trace
from datasentinel_api.version import APP_VERSION

log = structlog.get_logger("datasentinel.api")


def _domain_status(exc: DataSentinelError) -> tuple[int, str]:
    if isinstance(exc, NotFoundError):
        return 404, "not_found"
    if isinstance(exc, ConflictError):
        return 409, "conflict"
    if isinstance(exc, PermissionDeniedError):
        return 403, "permission_denied"
    if isinstance(exc, StateTransitionError):
        return 409, "invalid_state_transition"
    if isinstance(exc, RuleError):
        return 422, exc.code if exc.code != "datasentinel_error" else "validation_error"
    return 400, exc.code


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    settings.validate_for_runtime()
    configure_logging(settings.log_level, json_logs=settings.is_production)
    tracing_enabled = bool(settings.otel_exporter_otlp_endpoint or settings.is_production)
    if tracing_enabled:
        setup_tracing(settings.otel_service_name, settings.otel_exporter_otlp_endpoint)

    engine = create_engine_from_settings(settings)
    if tracing_enabled:
        instrument_sqlalchemy_engine(engine)
    session_factory = create_session_factory(engine)
    cipher = FernetSecretCipher(settings.fernet_key())
    rate_limiter = build_rate_limiter(settings)
    if settings.is_production and settings.rate_limit_backend == "memory":
        log.warning(
            "rate_limit_in_memory",
            message="RATE_LIMIT_BACKEND=memory is per process; use valkey for multiple API replicas",
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        log.info(
            "api_started",
            environment=settings.app_env,
            version=APP_VERSION,
            rate_limit_backend=settings.rate_limit_backend,
        )
        try:
            yield
        finally:
            rate_limiter.close()
            engine.dispose()
            log.info("api_stopped")

    app = FastAPI(
        title="DataSentinel API",
        version=APP_VERSION,
        description=(
            "Open Data Quality & Observability Platform control plane. "
            "Detect data problems before they become business problems."
        ),
        lifespan=lifespan,
        docs_url="/api/docs" if not settings.is_production else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if not settings.is_production else None,
        dependencies=[Depends(bind_request_trace)],
    )
    app.state.app_state = AppState.build(settings, session_factory, cipher, rate_limiter)
    app.state.rate_limiter = app.state.app_state.rate_limiter
    app.state.engine = engine

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "Authorization",
            "X-CSRF-Token",
            "Idempotency-Key",
            "X-Request-ID",
        ],
        expose_headers=["X-Request-ID", "Idempotent-Replayed"],
        max_age=600,
    )
    app.add_middleware(RequestContextMiddleware)

    # ---- exception handlers (consistent error envelope) ----
    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_body(exc.code, exc.message, request, exc.field_errors),
            headers=exc.headers,
        )

    @app.exception_handler(DataSentinelError)
    async def _domain_error(request: Request, exc: DataSentinelError) -> JSONResponse:
        code, err_code = _domain_status(exc)
        return JSONResponse(status_code=code, content=error_body(err_code, exc.message, request))

    @app.exception_handler(ContractValidationError)
    async def _contract_error(request: Request, exc: ContractValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=error_body(
                "invalid_contract",
                "Contract validation failed",
                request,
                [issue.as_dict() for issue in exc.issues],
            ),
        )

    @app.exception_handler(ConnectorError)
    async def _connector_error(request: Request, exc: ConnectorError) -> JSONResponse:
        log.warning("connector_error", code=exc.code, category=exc.category)
        return JSONResponse(
            status_code=502, content=error_body("connector_error", exc.message, request)
        )

    @app.exception_handler(RequestValidationError)
    async def _request_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors: list[dict[str, Any]] = []
        for err in exc.errors():
            loc = ".".join(str(p) for p in err.get("loc", ()) if p != "body")
            errors.append({"path": loc, "message": str(err.get("msg", "Invalid value"))})
        return JSONResponse(
            status_code=422,
            content=error_body(
                "request_validation_failed", "Request validation failed", request, errors
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = "not_found" if exc.status_code == 404 else "http_error"
        message = "Not found" if exc.status_code == 404 else str(exc.detail)
        return JSONResponse(status_code=exc.status_code, content=error_body(code, message, request))

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled_error", path=request.url.path)
        return JSONResponse(
            status_code=500,
            content=error_body("internal_error", "Internal server error", request),
        )

    # ---- routes ----
    app.include_router(system_routes.router)
    app.include_router(auth_routes.router)
    app.include_router(sources_routes.router)
    app.include_router(assets_routes.router)
    app.include_router(contracts_routes.router)
    app.include_router(runs_routes.router)
    app.include_router(incidents_routes.router)
    app.include_router(lineage_routes.router)
    app.include_router(notifications_routes.router)
    app.include_router(operations_routes.router)
    app.include_router(overview_routes.router)
    app.include_router(workspace_routes.router)

    if tracing_enabled:
        try:
            from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

            FastAPIInstrumentor.instrument_app(app, excluded_urls="health,metrics")
        except Exception:
            log.warning("tracing_instrumentation_failed")
    return app


def __getattr__(name: str) -> Any:
    if name == "app":
        return create_app()
    raise AttributeError(name)
