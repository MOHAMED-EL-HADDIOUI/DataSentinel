from __future__ import annotations

from opentelemetry import propagate, trace
from opentelemetry.context import Context
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor


def setup_tracing(service_name: str, otlp_endpoint: str = "", *, enabled: bool = True) -> None:
    """Configure a global TracerProvider. OTLP export is enabled when an endpoint is set."""
    if not enabled:
        return
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    if otlp_endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        exporter = OTLPSpanExporter(endpoint=otlp_endpoint)
        provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)


def current_traceparent() -> str | None:
    """Return the active W3C traceparent header value, if a valid span is active."""
    carrier: dict[str, str] = {}
    propagate.inject(carrier)
    return carrier.get("traceparent")


def extract_trace_context(traceparent: str | None) -> Context | None:
    """Extract a remote parent context from a persisted W3C traceparent."""
    if not traceparent:
        return None
    return propagate.extract({"traceparent": traceparent})
