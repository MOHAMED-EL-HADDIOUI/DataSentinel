from __future__ import annotations

import socket
import ssl
import struct
import threading
from types import TracebackType

import pytest
from datasentinel_connectors_mysql import MySQLConnector
from datasentinel_connectors_mysql.connector import MySQLConfig, _mysql_ssl_kwargs

pytestmark = pytest.mark.unit

CLIENT_PROTOCOL_41 = 0x00000200
CLIENT_SSL = 0x00000800
CLIENT_SECURE_CONNECTION = 0x00008000
CLIENT_PLUGIN_AUTH = 0x00080000


def _handshake_packet(*, advertise_ssl: bool = False) -> bytes:
    capabilities = CLIENT_PROTOCOL_41 | CLIENT_SECURE_CONNECTION | CLIENT_PLUGIN_AUTH
    if advertise_ssl:
        capabilities |= CLIENT_SSL
    salt = b"12345678abcdefghijkl"
    payload = (
        b"\x0a"
        + b"8.0.0-fake\x00"
        + struct.pack("<I", 1)
        + salt[:8]
        + b"\x00"
        + struct.pack("<H", capabilities & 0xFFFF)
        + bytes([0x21])
        + struct.pack("<H", 0x0002)
        + struct.pack("<H", (capabilities >> 16) & 0xFFFF)
        + bytes([21])
        + b"\x00" * 10
        + salt[8:20]
        + b"\x00"
        + b"mysql_native_password\x00"
    )
    length = len(payload)
    return packet(length) + payload


def packet(length: int) -> bytes:
    return bytes([length & 0xFF, (length >> 8) & 0xFF, (length >> 16) & 0xFF, 0])


class _FakeMySQLServer:
    """Accepts one connection, sends a handshake without CLIENT_SSL, records packets."""

    def __init__(self, *, advertise_ssl: bool = False) -> None:
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(1)
        self._listener.settimeout(5.0)
        self.port = int(self._listener.getsockname()[1])
        self._advertise_ssl = advertise_ssl
        self.received = b""
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self) -> _FakeMySQLServer:
        self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._thread.join(timeout=5.0)
        self._listener.close()

    def _run(self) -> None:
        client: socket.socket | None = None
        try:
            client, _ = self._listener.accept()
            client.settimeout(1.5)
            client.sendall(_handshake_packet(advertise_ssl=self._advertise_ssl))
            try:
                self.received = client.recv(4096)
            except TimeoutError:
                self.received = b""
        except OSError:
            self.received = b""
        finally:
            if client is not None:
                client.close()


def _config(sslmode: str) -> MySQLConfig:
    return MySQLConfig(
        host="127.0.0.1",
        port=3306,
        database="analytics",
        user="reader",
        sslmode=sslmode,
    )


def test_mysql_ssl_kwargs_require_explicit_tls_contexts() -> None:
    prefer = _mysql_ssl_kwargs(_config("prefer"))
    assert prefer == {}  # PyMySQL PREFERRED: upgrades when supported, plaintext fallback
    assert _mysql_ssl_kwargs(_config("disable")) == {"ssl_disabled": True}

    require = _mysql_ssl_kwargs(_config("require"))["ssl"]
    assert isinstance(require, ssl.SSLContext)
    assert require.verify_mode == ssl.CERT_NONE and require.check_hostname is False

    verify_ca = _mysql_ssl_kwargs(_config("verify-ca"))["ssl"]
    assert isinstance(verify_ca, ssl.SSLContext)
    assert verify_ca.verify_mode == ssl.CERT_REQUIRED and verify_ca.check_hostname is False

    verify_full = _mysql_ssl_kwargs(_config("verify-full"))["ssl"]
    assert isinstance(verify_full, ssl.SSLContext)
    assert verify_full.verify_mode == ssl.CERT_REQUIRED and verify_full.check_hostname is True


@pytest.mark.parametrize("sslmode", ["require", "verify-ca", "verify-full"])
def test_mysql_tls_required_modes_fail_before_login_without_server_tls(sslmode: str) -> None:
    with _FakeMySQLServer() as server:
        conn = MySQLConnector(
            {
                "host": "127.0.0.1",
                "port": server.port,
                "database": "analytics",
                "user": "reader",
                "sslmode": sslmode,
                "connect_timeout_seconds": 2,
            },
            {"password": "super-secret-value"},
            allow_private_hosts=True,
        )
        try:
            result = conn.test_connection()
        finally:
            conn.close()
        assert result.ok is False
        assert "TLS" in result.message
        assert "super-secret-value" not in result.message
    assert server.received == b"", (
        "client must refuse before sending a login packet when TLS is required and unavailable"
    )


def test_mysql_prefer_plaintext_fallback_is_intentional() -> None:
    with _FakeMySQLServer() as server:
        conn = MySQLConnector(
            {
                "host": "127.0.0.1",
                "port": server.port,
                "database": "analytics",
                "user": "reader",
                "sslmode": "prefer",
                "connect_timeout_seconds": 2,
            },
            {"password": "pw"},
            allow_private_hosts=True,
        )
        try:
            conn.test_connection()
        finally:
            conn.close()
    assert server.received != b"", "prefer is documented to allow a plaintext fallback"
