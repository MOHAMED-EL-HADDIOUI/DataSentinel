from __future__ import annotations

import hmac

from datasentinel_observability.metrics import metrics_payload, set_db_pool_metrics
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text

from datasentinel_api.dependencies import get_app_state
from datasentinel_api.version import APP_VERSION

router = APIRouter(tags=["system"])


@router.get("/health/live")
def health_live() -> dict[str, str]:
    return {"status": "alive", "service": "datasentinel-api", "version": APP_VERSION}


@router.get("/health/ready")
def health_ready(request: Request) -> JSONResponse:
    state = get_app_state(request)
    checks: dict[str, str] = {}
    ready = True
    try:
        with state.session_factory() as session:
            session.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "error"
        ready = False
    status_code = 200 if ready else 503
    return JSONResponse(
        status_code=status_code,
        content={"status": "ready" if ready else "not_ready", "checks": checks},
    )


@router.get("/system/metrics")
def system_metrics(request: Request) -> Response:
    state = get_app_state(request)
    settings = state.settings
    allowed = False
    if settings.metrics_token:
        supplied = request.headers.get("x-metrics-token", "")
        allowed = bool(supplied) and hmac.compare_digest(supplied, settings.metrics_token)
    elif not settings.is_production:
        allowed = True
    if not allowed:
        return JSONResponse(
            status_code=404,
            content={
                "error": {
                    "code": "not_found",
                    "message": "Not found",
                    "request_id": getattr(request.state, "request_id", None),
                }
            },
        )
    if not settings.metrics_enabled:
        return JSONResponse(
            status_code=404,
            content={
                "error": {
                    "code": "not_found",
                    "message": "Metrics are disabled",
                    "request_id": getattr(request.state, "request_id", None),
                }
            },
        )
    engine = getattr(request.app.state, "engine", None)
    if engine is not None:
        set_db_pool_metrics(engine.pool)
    payload, content_type = metrics_payload()
    return Response(content=payload, media_type=content_type)
