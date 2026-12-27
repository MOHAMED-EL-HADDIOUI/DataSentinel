from __future__ import annotations


class DataSentinelError(Exception):
    """Base class for expected, safe-to-surface domain errors."""

    code = "datasentinel_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code:
            self.code = code


class NotFoundError(DataSentinelError):
    code = "not_found"


class ConflictError(DataSentinelError):
    code = "conflict"


class TransactionConflictError(ConflictError):
    """Retryable PostgreSQL deadlock/serialization failure; concrete adapters translate."""

    code = "transaction_conflict"


class PermissionDeniedError(DataSentinelError):
    code = "permission_denied"


class RuleError(DataSentinelError):
    code = "rule_error"


class StateTransitionError(DataSentinelError):
    code = "invalid_state_transition"
