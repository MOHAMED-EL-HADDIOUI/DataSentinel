"""Celery task trace spans and W3C traceparent binding."""

from __future__ import annotations

import functools
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import ParamSpec, TypeVar, cast

from datasentinel_application.trace_context import bind_traceparent
from datasentinel_observability import current_traceparent, extract_trace_context
from opentelemetry import trace

P = ParamSpec("P")
R = TypeVar("R")


@contextmanager
def task_trace(name: str, traceparent: str | None = None) -> Iterator[None]:
    parent = extract_trace_context(traceparent)
    tracer = trace.get_tracer("datasentinel.worker")
    with tracer.start_as_current_span(name, context=parent):
        active = current_traceparent()
        with bind_traceparent(active or traceparent):
            yield


def traced_task(name: str) -> Callable[[Callable[P, R]], Callable[P, R]]:
    def decorate(func: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(func)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            traceparent = kwargs.get("traceparent")
            with task_trace(name, traceparent if isinstance(traceparent, str) else None):
                return func(*args, **kwargs)

        return cast(Callable[P, R], wrapper)

    return decorate
