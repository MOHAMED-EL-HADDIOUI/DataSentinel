"""S3-compatible object storage connector.

Objects are scanned lazily by DuckDB through short-lived pre-signed HTTPS
GET URLs generated with the source credentials (boto3). Credentials never
enter DuckDB configuration or query text, and generated URLs are scrubbed
from every surfaced message. Discovery/profile/checks therefore only ever
fetch aggregate results out of the source, exactly like the local-files
connector. Access is confined to one configured bucket + optional prefix.
"""

from __future__ import annotations

import ipaddress
import re
import time
import urllib.parse
from pathlib import Path
from typing import Any

import boto3
import duckdb
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError
from datasentinel_connectors_base.errors import (
    ConnectorError,
    ConnectorNotFoundError,
    ConnectorPermanentError,
    ConnectorTransientError,
    ConnectorUnsafeError,
)
from datasentinel_connectors_base.models import (
    AssetRef,
    CheckOutcome,
    CompiledCheck,
    ConnectionTestResult,
    ConnectorCapabilities,
    DiscoveredAsset,
    ExecutionOptions,
    ProfileOptions,
    ProfileResult,
    SchemaSnapshot,
    new_schema_snapshot,
)
from datasentinel_connectors_base.rule_sql import SUPPORTED_RULES
from datasentinel_connectors_duckdb.connector import DuckDBRunner, quote_sql_string
from datasentinel_domain.enums import SourceType

_SUFFIX_KIND: dict[str, str] = {
    ".csv": "csv",
    ".parquet": "parquet",
    ".jsonl": "jsonl",
    ".ndjson": "jsonl",
}
_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.\-]{1,61}[a-z0-9]$")
_REGION_RE = re.compile(r"^[a-z0-9][a-z0-9\-]*$")
_SIGNATURE_RE = re.compile(r"(AWSAccessKeyId|X-Amz-Signature|Signature)=[^&\s'\"]+")
_METADATA_HOSTS = {"metadata.google.internal", "metadata"}
_METADATA_IPS = {
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("169.254.170.2"),
    ipaddress.ip_address("fd00:ec2::254"),
}


def _safe_message(exc: Exception) -> str:
    text = str(exc).strip().splitlines()[0] if str(exc).strip() else exc.__class__.__name__
    return text[:240]


def _validate_endpoint_url(url: str, *, allow_private_hosts: bool) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ConnectorPermanentError(
            "S3 endpoint_url must be an http(s) URL with a host", code="invalid_config"
        )
    if parsed.username or parsed.password or parsed.fragment:
        raise ConnectorPermanentError(
            "S3 endpoint_url must not contain credentials or a fragment",
            code="invalid_config",
        )
    if parsed.hostname.lower() in _METADATA_HOSTS:
        raise ConnectorUnsafeError("S3 endpoint host is a cloud metadata endpoint")
    try:
        literal = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        literal = None
    if literal is not None:
        candidate = literal
        if isinstance(literal, ipaddress.IPv6Address) and literal.ipv4_mapped is not None:
            candidate = literal.ipv4_mapped
        if candidate in _METADATA_IPS:
            raise ConnectorUnsafeError("S3 endpoint is a cloud metadata endpoint")
        if not allow_private_hosts and (
            candidate.is_loopback
            or candidate.is_private
            or candidate.is_link_local
            or candidate.is_reserved
            or candidate.is_multicast
            or candidate.is_unspecified
        ):
            raise ConnectorUnsafeError(
                "S3 endpoint resolves to a private/loopback address; "
                "set DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS=true for local endpoints"
            )
    return url.rstrip("/")


class S3Connector:
    """Connector for CSV/Parquet/JSONL objects in an S3-compatible bucket.

    Config: ``{"bucket": ..., "prefix": "data/", "region": "us-east-1",
    "endpoint_url": "https://s3.example.com"}`` (only ``bucket`` required).
    Secret: ``{"access_key_id": ..., "secret_access_key": ...,
    "session_token": ... (optional)}`` — always encrypted at rest by the
    platform and never placed in DuckDB/SQL.
    """

    def __init__(
        self,
        config: dict[str, Any],
        secret: dict[str, Any] | None,
        *,
        allow_private_hosts: bool = False,
    ) -> None:
        bucket = str(config.get("bucket") or "").strip()
        if not bucket or not _BUCKET_RE.match(bucket):
            raise ConnectorPermanentError(
                "S3 source requires a valid 'bucket' name", code="invalid_config"
            )
        self.bucket = bucket
        prefix = str(config.get("prefix") or "").strip().lstrip("/")
        if "\x00" in prefix or any(part == ".." for part in prefix.split("/")):
            raise ConnectorPermanentError("Invalid S3 'prefix'", code="invalid_config")
        self.prefix = (prefix.rstrip("/") + "/") if prefix else ""
        region = str(config.get("region") or "us-east-1").strip()
        if not _REGION_RE.match(region):
            raise ConnectorPermanentError("Invalid S3 'region'", code="invalid_config")
        self.region = region
        endpoint = str(config.get("endpoint_url") or "").strip()
        self.endpoint_url = (
            _validate_endpoint_url(endpoint, allow_private_hosts=allow_private_hosts)
            if endpoint
            else None
        )
        secret = secret or {}
        unknown = set(secret) - {"access_key_id", "secret_access_key", "session_token"}
        if unknown:
            raise ConnectorPermanentError(
                f"Unknown S3 secret keys: {', '.join(sorted(unknown))}",
                code="invalid_config",
            )
        access_key = str(secret.get("access_key_id") or "")
        secret_key = str(secret.get("secret_access_key") or "")
        if not access_key or len(access_key) > 512 or not secret_key or len(secret_key) > 512:
            raise ConnectorPermanentError(
                "S3 sources require 'access_key_id' and 'secret_access_key' in the encrypted secret",
                code="invalid_config",
            )
        self._access_key_id = access_key
        self._secret_access_key = secret_key
        session_token = secret.get("session_token")
        self._session_token = (
            str(session_token) if session_token and len(str(session_token)) <= 8192 else None
        )
        if session_token and self._session_token is None:
            raise ConnectorPermanentError(
                "S3 'session_token' secret is too long", code="invalid_config"
            )
        self._client: Any = None
        self._runner: DuckDBRunner | None = None
        self._issued_urls: list[str] = []

    # -- internals --------------------------------------------------------------
    def _s3(self) -> Any:
        if self._client is None:
            self._client = boto3.client(
                "s3",
                aws_access_key_id=self._access_key_id,
                aws_secret_access_key=self._secret_access_key,
                aws_session_token=self._session_token,
                region_name=self.region,
                endpoint_url=self.endpoint_url,
                config=BotoConfig(
                    connect_timeout=10,
                    read_timeout=60,
                    retries={"max_attempts": 3, "mode": "standard"},
                ),
            )
        return self._client

    def _scrub(self, text: str) -> str:
        scrubbed = text
        for url in self._issued_urls:
            scrubbed = scrubbed.replace(url, "<presigned-s3-url>")
        scrubbed = _SIGNATURE_RE.sub(r"\1=<redacted>", scrubbed)
        if self._access_key_id:
            scrubbed = scrubbed.replace(self._access_key_id, "<redacted-access-key>")
        return scrubbed

    def _key_for(self, qualified_name: str) -> str:
        name = (qualified_name or "").strip()
        parts = Path(name).parts if name else ()
        if (
            not name
            or "\x00" in name
            or name.startswith("/")
            or "\\" in name
            or any(part in ("..", ".", "") for part in parts)
        ):
            raise ConnectorNotFoundError("Asset not found", code="asset_not_found")
        return f"{self.prefix}{name}"

    def _head(self, key: str) -> dict[str, Any]:
        try:
            return self._s3().head_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code") or "")
            if code in {"404", "NoSuchKey", "NotFound"}:
                raise ConnectorNotFoundError(
                    f"Asset '{key[len(self.prefix) :] if self.prefix and key.startswith(self.prefix) else key}' "
                    "was not found in the bucket",
                    code="asset_not_found",
                ) from exc
            if code in {"403", "AccessDenied"}:
                raise ConnectorPermanentError(
                    "S3 access denied for this object (check credentials/permissions)",
                    code="query_failed",
                ) from exc
            raise ConnectorPermanentError(
                f"S3 head_object failed: {self._scrub(_safe_message(exc))}",
                code="query_failed",
            ) from exc
        except BotoCoreError as exc:
            raise ConnectorTransientError(
                f"S3 endpoint unavailable: {exc.__class__.__name__}", code="source_io"
            ) from exc

    def _presigned_url(self, key: str, expires_seconds: int = 900) -> str:
        url = self._s3().generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=max(60, min(int(expires_seconds), 3600)),
        )
        self._issued_urls.append(url)
        if len(self._issued_urls) > 50:
            self._issued_urls = self._issued_urls[-50:]
        return url

    def _scan_sql(self, qualified_name: str) -> str:
        key = self._key_for(qualified_name)
        suffix = Path(qualified_name).suffix.lower()
        kind = _SUFFIX_KIND.get(suffix)
        if kind is None:
            raise ConnectorPermanentError(
                f"Unsupported S3 object type for '{qualified_name}' "
                "(expected .csv, .parquet, .jsonl or .ndjson)",
                code="invalid_config",
            )
        self._head(key)
        literal = quote_sql_string(self._presigned_url(key))
        if kind == "csv":
            return f"read_csv_auto({literal})"
        if kind == "parquet":
            return f"read_parquet({literal})"
        return f"read_json_auto({literal})"

    def _connect_runner(self) -> DuckDBRunner:
        if self._runner is None:
            try:
                conn = duckdb.connect(":memory:")
            except duckdb.Error as exc:
                raise ConnectorTransientError(
                    "Unable to initialise local DuckDB engine", code="connect_failed"
                ) from exc
            self._runner = DuckDBRunner(conn)
        return self._runner

    def close(self) -> None:
        if self._runner is not None:
            self._runner.close()
            self._runner = None
        self._client = None

    def _scrubbed_error(self, exc: ConnectorError) -> ConnectorError:
        message = self._scrub(exc.message)
        if isinstance(exc, ConnectorNotFoundError):
            return ConnectorNotFoundError(message, code=exc.code)
        if isinstance(exc, ConnectorTransientError):
            return ConnectorTransientError(message, code=exc.code)
        return ConnectorPermanentError(message, code=exc.code)

    # -- protocol ---------------------------------------------------------------
    def get_capabilities(self) -> ConnectorCapabilities:
        return ConnectorCapabilities(
            source_type=SourceType.S3,
            sql_pushdown=True,
            sampling=True,
            approximate_distinct=False,
            read_only_transactions=True,
            query_cancellation=True,
            schema_inspection=True,
            profile_strategies=["FULL", "SAMPLE"],
            check_rules=sorted(SUPPORTED_RULES),
            notes=(
                "Objects are scanned lazily by DuckDB via short-lived presigned "
                "HTTPS URLs; credentials never enter DuckDB or SQL. Access is "
                "confined to the configured bucket/prefix."
            ),
        )

    def test_connection(self) -> ConnectionTestResult:
        started = time.perf_counter()
        try:
            self._s3().head_bucket(Bucket=self.bucket)
            return ConnectionTestResult(
                ok=True,
                message=f"Connected to S3 bucket '{self.bucket}' (read-only via presigned URLs)",
                latency_ms=int((time.perf_counter() - started) * 1000),
                capabilities=self.get_capabilities(),
            )
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code") or "")
            if code in {"404", "NoSuchBucket"}:
                message = f"Bucket '{self.bucket}' was not found"
            elif code in {"403", "AccessDenied"}:
                message = "S3 access denied (check credentials/permissions)"
            else:
                message = f"S3 head_bucket failed with HTTP {code or 'error'}"
            return ConnectionTestResult(
                ok=False,
                message=self._scrub(message),
                latency_ms=int((time.perf_counter() - started) * 1000),
                capabilities=self.get_capabilities(),
            )
        except BotoCoreError as exc:
            return ConnectionTestResult(
                ok=False,
                message=f"S3 endpoint unreachable: {exc.__class__.__name__}",
                latency_ms=int((time.perf_counter() - started) * 1000),
                capabilities=self.get_capabilities(),
            )

    def discover_assets(self) -> list[DiscoveredAsset]:
        try:
            paginator = self._s3().get_paginator("list_objects_v2")
            keys: list[str] = []
            for page in paginator.paginate(Bucket=self.bucket, Prefix=self.prefix):
                for item in page.get("Contents") or []:
                    key = str(item.get("Key") or "")
                    if key.endswith("/") or Path(key).suffix.lower() not in _SUFFIX_KIND:
                        continue
                    keys.append(key)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code") or "")
            if code in {"404", "NoSuchBucket"}:
                raise ConnectorPermanentError(
                    f"Bucket '{self.bucket}' was not found", code="invalid_config"
                ) from exc
            raise ConnectorPermanentError(
                f"S3 list_objects failed: {self._scrub(_safe_message(exc))}",
                code="query_failed",
            ) from exc
        except BotoCoreError as exc:
            raise ConnectorTransientError(
                f"S3 endpoint unavailable: {exc.__class__.__name__}", code="source_io"
            ) from exc
        if not keys:
            raise ConnectorNotFoundError(
                "No readable objects found under the configured bucket/prefix",
                code="no_files",
            )
        assets: list[DiscoveredAsset] = []
        for key in sorted(keys):
            qualified = key[len(self.prefix) :] if self.prefix else key
            namespace = str(Path(qualified).parent.as_posix())
            ref = AssetRef(
                qualified_name=qualified,
                namespace="" if namespace == "." else namespace,
                asset_type="file",
            )
            try:
                snapshot = self.inspect_schema(ref)
            except ConnectorError:
                snapshot = None
            assets.append(
                DiscoveredAsset(
                    qualified_name=qualified,
                    namespace=None if namespace == "." else namespace,
                    asset_type="file",
                    schema_snapshot=snapshot,
                )
            )
        return assets

    def inspect_schema(self, asset: AssetRef) -> SchemaSnapshot:
        try:
            scan = self._scan_sql(asset.qualified_name)
            runner = self._connect_runner()
            columns = runner.describe(scan, timeout=20)
        except ConnectorNotFoundError:
            raise
        except ConnectorError as exc:
            raise self._scrubbed_error(exc) from exc
        if not columns:
            raise ConnectorNotFoundError(
                f"Asset '{asset.qualified_name}' has no discoverable columns",
                code="asset_not_found",
            )
        return new_schema_snapshot(columns)

    def profile(self, asset: AssetRef, options: ProfileOptions) -> ProfileResult:
        schema = self.inspect_schema(asset)
        size_bytes: int | None = None
        try:
            head = self._head(self._key_for(asset.qualified_name))
            size_bytes = int(head["ContentLength"]) if head.get("ContentLength") else None
        except ConnectorError:
            size_bytes = None
        runner = self._connect_runner()
        try:
            return runner.profile_from_source(
                self._scan_sql(asset.qualified_name),
                schema,
                options,
                connector_name="s3",
                size_bytes=size_bytes,
            )
        except ConnectorError as exc:
            raise self._scrubbed_error(exc) from exc

    def from_clause_for(self, qualified_name: str) -> str:
        return self._scan_sql(qualified_name)

    def execute_check(
        self, asset: AssetRef, check: CompiledCheck, options: ExecutionOptions
    ) -> CheckOutcome:
        runner = self._connect_runner()
        try:
            scan = self._scan_sql(asset.qualified_name)
            outcome = runner.execute_check_from_source(
                asset, scan, check, options, from_resolver=self.from_clause_for
            )
        except ConnectorNotFoundError:
            raise
        except ConnectorError as exc:
            raise self._scrubbed_error(exc) from exc
        if outcome.message:
            outcome.message = self._scrub(outcome.message)
        return outcome
