"""Pinned-IP outbound HTTP client (SSRF-safe, no re-resolution)."""

from __future__ import annotations

import ssl
from typing import Any

import httpcore
from datasentinel_application.outbound import OutboundRequestError
from datasentinel_application.security import resolve_outbound_target


class PinnedNetworkBackend(httpcore.SyncBackend):
    """Connect only to the already-validated IP while preserving the URL host for SNI/Host."""

    def __init__(self, expected_host: str, pinned_ip: str) -> None:
        super().__init__()
        self.expected_host = expected_host
        self.pinned_ip = pinned_ip

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore.NetworkStream:
        target = self.pinned_ip if host == self.expected_host else host
        return super().connect_tcp(
            target,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )


class HttpOutboundClient:
    """POST JSON to a validated destination using the pinned IP from a single DNS lookup."""

    def post_json(
        self,
        url: str,
        *,
        body: bytes,
        headers: dict[str, str],
        timeout: float,
        allow_private_hosts: bool,
    ) -> int:
        target = resolve_outbound_target(url, allow_private_hosts=allow_private_hosts)
        backend = PinnedNetworkBackend(target.host, target.ip)
        pool = httpcore.ConnectionPool(
            network_backend=backend,
            max_connections=1,
            ssl_context=ssl.create_default_context(),
        )
        timeouts = {"connect": timeout, "read": timeout, "write": timeout, "pool": timeout}
        try:
            try:
                response = pool.request(
                    "POST",
                    target.url,
                    headers=[
                        (key.lower().encode(), value.encode()) for key, value in headers.items()
                    ],
                    content=body,
                    extensions={"timeout": timeouts},
                )
            except Exception as exc:
                raise OutboundRequestError(exc.__class__.__name__) from exc
            return int(response.status)
        finally:
            pool.close()
