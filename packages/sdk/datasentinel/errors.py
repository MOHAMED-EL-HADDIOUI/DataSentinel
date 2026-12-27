from __future__ import annotations

from typing import Any


class DataSentinelError(Exception):
    """Base exception for SDK errors."""


class APIConnectionError(DataSentinelError):
    """The API could not be reached or timed out."""


class APIError(DataSentinelError):
    """The API returned an error envelope."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        field_errors: list[dict[str, Any]] | None = None,
        request_id: str | None = None,
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.status_code = status_code
        self.code = code
        self.message = message
        self.field_errors = field_errors or []
        self.request_id = request_id
