from __future__ import annotations

import ipaddress
import socket
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from datasentinel_domain.errors import RuleError

_METADATA_IPS = {
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("169.254.170.2"),
    ipaddress.ip_address("fd00:ec2::254"),
}


class SecretDecryptionError(RuntimeError):
    pass


class FernetSecretCipher:
    """Authenticated symmetric encryption for source/channel secrets at rest."""

    def __init__(self, key: bytes) -> None:
        try:
            self._fernet = Fernet(key)
        except Exception as exc:
            raise ValueError("Invalid DATASENTINEL_ENCRYPTION_KEY (expected a Fernet key)") from exc

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            raise SecretDecryptionError("Stored secret could not be decrypted") from exc


def _unwrap(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


@dataclass(frozen=True)
class OutboundTarget:
    url: str
    host: str
    port: int
    ip: str


def resolve_outbound_target(url: str, *, allow_private_hosts: bool) -> OutboundTarget:
    """Validate and resolve one outbound URL, returning the pinned destination IP."""
    if not isinstance(url, str) or not url.strip() or len(url) > 2048:
        raise RuleError("Webhook URL is required and must be at most 2048 characters")
    clean_url = url.strip()
    parsed = urlsplit(clean_url)
    if parsed.scheme not in {"http", "https"}:
        raise RuleError("Webhook URL must use http:// or https://")
    if parsed.username or parsed.password:
        raise RuleError("Webhook URL must not embed credentials")
    host = parsed.hostname
    if not host:
        raise RuleError("Webhook URL must include a hostname")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise RuleError("Webhook URL has an invalid port") from exc
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
        candidates: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [literal]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise RuleError(f"Webhook host '{host}' could not be resolved") from exc
        candidates = []
        for info in infos:
            try:
                ip = ipaddress.ip_address(str(info[4][0]).split("%")[0])
            except ValueError:
                continue
            if ip not in candidates:
                candidates.append(ip)
    if not candidates:
        raise RuleError(f"Webhook host '{host}' could not be resolved")
    for ip in candidates:
        if ip in _METADATA_IPS or _unwrap(ip) in _METADATA_IPS:
            raise RuleError("Webhook destinations may not target cloud metadata endpoints")
        private = bool(
            ip.is_loopback
            or ip.is_private
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        )
        if private and not allow_private_hosts:
            raise RuleError(
                "Webhook destinations on loopback, private or link-local networks are blocked. "
                "Ask an administrator to allow private destinations explicitly."
            )
    return OutboundTarget(url=clean_url, host=host, port=port, ip=str(candidates[0]))


def validate_outbound_url(url: str, *, allow_private_hosts: bool) -> str:
    """Validate a webhook destination URL against SSRF and credential-smuggling."""
    return resolve_outbound_target(url, allow_private_hosts=allow_private_hosts).url


def redact_text(text: str, secrets: Iterable[str]) -> str:
    """Remove known secret values from a string before logging or returning it."""
    result = text
    for secret in secrets:
        if secret and len(secret) >= 3:
            result = result.replace(secret, "***REDACTED***")
    return result
