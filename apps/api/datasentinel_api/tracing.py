"""FastAPI dependency binding active OpenTelemetry trace context for application use."""

from __future__ import annotations

from collections.abc import AsyncIterator

from datasentinel_application.trace_context import bind_traceparent
from datasentinel_observability import current_traceparent


async def bind_request_trace() -> AsyncIterator[None]:
    with bind_traceparent(current_traceparent()):
        yield
