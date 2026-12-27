from __future__ import annotations


class ConnectorError(Exception):
    """Base connector error carrying a stable code and retry classification.

    Messages must always be safe to log/surface: callers construct sanitized
    messages and the API/UI never sees raw driver exceptions or secrets.
    """

    category = "permanent"
    retryable = False

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        else:
            self.code = self.__class__.__name__.lower()


class ConnectorTransientError(ConnectorError):
    """Temporary infrastructure failure: safe to retry with backoff."""

    category = "transient"
    retryable = True


class ConnectorTimeoutError(ConnectorTransientError):
    category = "timeout"
    retryable = True


class ConnectorPermanentError(ConnectorError):
    """Configuration or data error: retrying will not help."""

    category = "permanent"
    retryable = False


class ConnectorAuthError(ConnectorPermanentError):
    category = "auth"


class ConnectorNotFoundError(ConnectorPermanentError):
    category = "not_found"


class ConnectorUnsafeError(ConnectorPermanentError):
    category = "unsafe"
