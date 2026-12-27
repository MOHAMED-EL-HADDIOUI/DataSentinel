"""Bounded retry for PostgreSQL deadlock/serialization conflicts."""

from __future__ import annotations

import functools
import time
import uuid
from collections.abc import Callable
from typing import Any, ParamSpec, TypeVar, cast

from datasentinel_domain.errors import TransactionConflictError

P = ParamSpec("P")
R = TypeVar("R")
T = TypeVar("T")

MAX_TRANSACTION_RETRIES = 3


def retry_transaction_conflicts(func: Callable[P, R]) -> Callable[P, R]:
    """Retry a whole DB service operation after rolling back a transient transaction conflict.

    The retry is deliberately outside the repository commit: a failed PostgreSQL
    transaction cannot be resumed by re-calling ``commit()``; the service reads fresh
    state and replays its unit of work.
    """

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        for attempt in range(MAX_TRANSACTION_RETRIES):
            try:
                return func(*args, **kwargs)
            except TransactionConflictError:
                if attempt == MAX_TRANSACTION_RETRIES - 1:
                    raise
                owner = args[0] if args else None
                repo = getattr(owner, "repo", None)
                if repo is not None:
                    repo.rollback()
                # Short exponential delay with jitter (50ms, 100ms + 0-100ms).
                time.sleep(min(0.05 * (2**attempt), 0.5) + (uuid.uuid4().int % 100) / 1000.0)
        raise AssertionError("unreachable")  # pragma: no cover

    return wrapper


def transactional_service(cls: type[T]) -> type[T]:
    """Apply transaction-conflict retry to every public callable method on a service."""
    for name, attr in list(vars(cls).items()):
        if name.startswith("__") or not callable(attr):
            continue
        if isinstance(attr, (staticmethod, classmethod, property)):
            continue
        setattr(cls, name, retry_transaction_conflicts(cast(Callable[..., Any], attr)))
    return cls
