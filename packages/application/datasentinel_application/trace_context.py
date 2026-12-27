"""Request/task trace correlation carried across application and adapter layers."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_TRACEPARENT: ContextVar[str | None] = ContextVar("datasentinel_traceparent", default=None)


def current_traceparent() -> str | None:
    """Return the active W3C traceparent, if tracing is bound to this execution."""
    return _TRACEPARENT.get()


@contextmanager
def bind_traceparent(value: str | None) -> Iterator[None]:
    previous = _TRACEPARENT.get()
    token = _TRACEPARENT.set(value)
    try:
        yield
    finally:
        try:
            _TRACEPARENT.reset(token)
        except ValueError:
            # Sync FastAPI generator dependencies may enter/exit in different
            # threadpool contexts; setting the prior value keeps cleanup safe.
            _TRACEPARENT.set(previous)
