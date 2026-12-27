from __future__ import annotations

import re
import time
import uuid

import structlog
from datasentinel_observability.metrics import API_REQUEST_DURATION, API_REQUESTS_TOTAL
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

log = structlog.get_logger("datasentinel.api")
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assigns a request ID, binds log context, records metrics and adds headers."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        incoming = request.headers.get("x-request-id", "")
        request_id = incoming if _REQUEST_ID_RE.match(incoming) else uuid.uuid4().hex
        request.state.request_id = request_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
        finally:
            duration = time.perf_counter() - started
            route = request.scope.get("route")
            route_path = getattr(route, "path", None) or "unmatched"
            if (
                route_path.startswith("/api/v1")
                or route_path.startswith("/health")
                or route_path == "/system/metrics"
            ):
                API_REQUESTS_TOTAL.labels(
                    method=request.method, route=route_path, status=str(status_code)
                ).inc()
                API_REQUEST_DURATION.labels(method=request.method, route=route_path).observe(
                    duration
                )
            if status_code >= 500:
                log.error(
                    "request_completed",
                    method=request.method,
                    route=route_path,
                    status=status_code,
                    duration_ms=round(duration * 1000, 2),
                )
            else:
                log.info(
                    "request_completed",
                    method=request.method,
                    route=route_path,
                    status=status_code,
                    duration_ms=round(duration * 1000, 2),
                )
        response.headers["X-Request-ID"] = request_id
        # API responses are user/tenant-scoped or operational data; never let a
        # browser, proxy or CDN store them without revalidation.
        response.headers.setdefault("Cache-Control", "no-store")
        for key, value in _SECURITY_HEADERS.items():
            response.headers.setdefault(key, value)
        # JSON API responses never render as documents; the interactive docs
        # page (development only) needs its CDN assets, so skip it there.
        if not request.url.path.startswith("/api/docs"):
            response.headers.setdefault(
                "Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'; sandbox"
            )
        return response
