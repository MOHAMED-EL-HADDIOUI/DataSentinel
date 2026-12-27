"""Outbound transport ports owned by the application layer."""

from __future__ import annotations

from typing import Protocol


class OutboundRequestError(RuntimeError):
    """Safe network failure carrying only the exception class name."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class OutboundEmailError(RuntimeError):
    """Safe SMTP failure carrying only the exception class name."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class OutboundHttp(Protocol):
    def post_json(
        self,
        url: str,
        *,
        body: bytes,
        headers: dict[str, str],
        timeout: float,
        allow_private_hosts: bool,
    ) -> int: ...


class OutboundEmailSender(Protocol):
    def send(
        self,
        *,
        host: str,
        port: int,
        starttls: bool,
        username: str,
        password: str,
        from_addr: str,
        recipients: list[str],
        subject: str,
        body: str,
    ) -> None: ...
