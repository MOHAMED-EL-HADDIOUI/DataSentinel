"""Shared host validation for source connectors that open outbound connections."""

from __future__ import annotations

import ipaddress
import socket

from datasentinel_connectors_base.errors import ConnectorPermanentError, ConnectorUnsafeError

_METADATA_IPS = {
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("169.254.170.2"),
    ipaddress.ip_address("fd00:ec2::254"),
}


def _unwrap(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _is_disallowed_private(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    ip = _unwrap(ip)
    return bool(
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def validate_source_host(host: str, port: int, *, allow_private_hosts: bool) -> str:
    """Resolve ``host`` and defend against SSRF / metadata endpoints.

    Returns the validated IP address to connect to so a second DNS lookup cannot
    silently rebind to a disallowed address (callers connect to this pinned IP).
    Raises ConnectorUnsafeError / ConnectorPermanentError.
    """
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
        candidates = [literal]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise ConnectorPermanentError(
                f"Could not resolve source host '{host}'", code="host_unresolved"
            ) from exc
        candidates = []
        for info in infos:
            addr = str(info[4][0])
            try:
                ip = ipaddress.ip_address(addr.split("%")[0])
            except ValueError:
                continue
            if ip not in candidates:
                candidates.append(ip)
    if not candidates:
        raise ConnectorPermanentError(
            f"Could not resolve source host '{host}'", code="host_unresolved"
        )
    first_allowed: str | None = None
    for ip in candidates:
        unwrapped = _unwrap(ip)
        if unwrapped in _METADATA_IPS or ip in _METADATA_IPS:
            raise ConnectorUnsafeError(
                "Connections to cloud metadata endpoints are always blocked", code="ssrf_blocked"
            )
        if _is_disallowed_private(unwrapped) and not allow_private_hosts:
            raise ConnectorUnsafeError(
                "Connections to loopback, private and link-local destinations are blocked. "
                "Ask an administrator to explicitly allow private source hosts.",
                code="ssrf_blocked",
            )
        if first_allowed is None:
            first_allowed = str(ip)
    if first_allowed is None:
        raise ConnectorUnsafeError(
            "No permitted address found for source host", code="ssrf_blocked"
        )
    return first_allowed


__all__ = ["validate_source_host"]
