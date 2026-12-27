from __future__ import annotations

import contextlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from datasentinel_connectors_base.errors import ConnectorError
from datasentinel_connectors_base.models import ConnectionTestResult
from datasentinel_domain.enums import (
    Permission,
    RunKind,
    RunStatus,
    RunTrigger,
    SourceStatus,
    SourceType,
)
from datasentinel_domain.errors import ConflictError, NotFoundError, RuleError

from datasentinel_application.access import require_permission
from datasentinel_application.audit import audit
from datasentinel_application.models import (
    DataSource,
    Page,
    Principal,
    Run,
)
from datasentinel_application.ports import ConnectorProvider, Repository, SecretCipher
from datasentinel_application.transactions import transactional_service

_SECRET_KEY_HINTS = ("password", "secret", "token", "passphrase", "credential", "private_key")


def _now() -> datetime:
    return datetime.now(UTC)


def _check_safe_config(config: Any) -> dict[str, Any]:
    """Ensure non-secret config is a JSON object without secret-looking keys."""
    if config is None:
        return {}
    if not isinstance(config, dict):
        raise RuleError("config_safe must be a JSON object")
    try:
        encoded = json.dumps(config)
    except (TypeError, ValueError) as exc:
        raise RuleError("config_safe must be JSON-serialisable") from exc
    if len(encoded) > 10_000:
        raise RuleError("config_safe is too large")
    for key in config:
        lowered = str(key).lower()
        if any(hint in lowered for hint in _SECRET_KEY_HINTS):
            raise RuleError(
                f"Field '{key}' looks like a secret; store secrets in the encrypted secret field instead"
            )
    return dict(config)


def _check_secret(secret: Any) -> dict[str, Any] | None:
    if secret is None:
        return None
    if not isinstance(secret, dict):
        raise RuleError("secret must be a JSON object of secret values")
    encoded = json.dumps(secret)
    if len(encoded) > 20_000:
        raise RuleError("secret payload is too large")
    return {str(k): v for k, v in secret.items() if v is not None and v != ""} or None


@transactional_service
class SourceService:
    def __init__(
        self,
        repo: Repository,
        provider: ConnectorProvider,
        cipher: SecretCipher,
        *,
        run_max_attempts: int = 3,
    ) -> None:
        self.repo = repo
        self.provider = provider
        self.cipher = cipher
        self.run_max_attempts = run_max_attempts

    def _encrypt_secret(self, secret: dict[str, Any] | None) -> str | None:
        if not secret:
            return None
        return self.cipher.encrypt(json.dumps(secret))

    def register(
        self,
        principal: Principal,
        name: str,
        source_type: str,
        config_safe: dict[str, Any] | None,
        secret: dict[str, Any] | None,
    ) -> DataSource:
        require_permission(principal, Permission.SOURCES_WRITE)
        name = (name or "").strip()
        if not name or len(name) > 120:
            raise RuleError("Source name is required and must be at most 120 characters")
        try:
            stype = SourceType(source_type)
        except ValueError as exc:
            allowed = ", ".join(t.value for t in SourceType)
            raise RuleError(
                f"Unsupported source type '{source_type}'. Supported: {allowed}"
            ) from exc
        safe_config = _check_safe_config(config_safe)
        checked_secret = _check_secret(secret)
        now = _now()
        source = self.repo.create_data_source(
            principal.organization_id,
            name,
            stype.value,
            safe_config,
            self._encrypt_secret(checked_secret),
            principal.user_id,
            now,
        )
        audit(
            self.repo,
            principal.organization_id,
            principal.user_id,
            "source.created",
            "data_source",
            source.id,
            {"name": name, "type": stype.value},
            now=now,
        )
        self.repo.commit()
        return source

    def list(self, principal: Principal, limit: int, cursor: str | None) -> Page[DataSource]:
        require_permission(principal, Permission.SOURCES_READ)
        return self.repo.list_data_sources(principal.organization_id, limit, cursor)

    def get(self, principal: Principal, source_id: str) -> DataSource:
        require_permission(principal, Permission.SOURCES_READ)
        source = self.repo.get_data_source(principal.organization_id, source_id)
        if source is None:
            raise NotFoundError("Data source not found")
        return source

    def update(
        self,
        principal: Principal,
        source_id: str,
        *,
        expected_version: int,
        name: str | None = None,
        config_safe: dict[str, Any] | None = None,
        secret: dict[str, Any] | None = None,
    ) -> DataSource:
        require_permission(principal, Permission.SOURCES_WRITE)
        existing = self.repo.get_data_source(principal.organization_id, source_id)
        if existing is None:
            raise NotFoundError("Data source not found")
        if existing.version != expected_version:
            raise ConflictError("Data source was modified by someone else; refresh and retry")
        if name is not None:
            name = name.strip()
            if not name or len(name) > 120:
                raise RuleError("Source name is required and must be at most 120 characters")
        safe_config = _check_safe_config(config_safe) if config_safe is not None else None
        checked_secret = _check_secret(secret)
        encrypted = self._encrypt_secret(checked_secret) if checked_secret is not None else None
        now = _now()
        updated = self.repo.update_data_source(
            principal.organization_id,
            source_id,
            expected_version,
            name,
            safe_config,
            encrypted,
            now,
        )
        if updated is None:
            raise ConflictError("Data source was modified concurrently; refresh and retry")
        audit(
            self.repo,
            principal.organization_id,
            principal.user_id,
            "source.updated",
            "data_source",
            source_id,
            {"secret_rotated": checked_secret is not None},
            now=now,
        )
        self.repo.commit()
        return updated

    def test(self, principal: Principal, source_id: str) -> ConnectionTestResult:
        require_permission(principal, Permission.SOURCES_WRITE)
        source = self.repo.get_data_source(principal.organization_id, source_id)
        if source is None:
            raise NotFoundError("Data source not found")
        result: ConnectionTestResult
        connector = None
        try:
            connector = self.provider.open(source)
            result = connector.test_connection()
        except ConnectorError as exc:
            result = ConnectionTestResult(ok=False, message=exc.message)
        finally:
            if connector is not None:
                with contextlib.suppress(Exception):
                    connector.close()
        now = _now()
        self.repo.set_data_source_status(
            source_id, SourceStatus.OK.value if result.ok else SourceStatus.ERROR.value, now
        )
        audit(
            self.repo,
            principal.organization_id,
            principal.user_id,
            "source.tested",
            "data_source",
            source_id,
            {"ok": result.ok, "latency_ms": result.latency_ms},
            now=now,
        )
        self.repo.commit()
        return result

    def request_discovery(self, principal: Principal, source_id: str) -> Run:
        require_permission(principal, Permission.SOURCES_WRITE)
        source = self.repo.get_data_source(principal.organization_id, source_id)
        if source is None:
            raise NotFoundError("Data source not found")
        now = _now()
        run = Run(
            id=str(uuid.uuid4()),
            organization_id=principal.organization_id,
            asset_id=None,
            contract_version_id=None,
            kind=RunKind.DISCOVERY.value,
            trigger_type=RunTrigger.MANUAL.value,
            status=RunStatus.QUEUED.value,
            idempotency_key=None,
            attempt_count=0,
            max_attempts=self.run_max_attempts,
            cancel_requested=False,
            queued_at=now,
            started_at=None,
            finished_at=None,
            heartbeat_at=None,
            error_code=None,
            error_message=None,
            summary_json={},
            params_json={"source_id": source_id},
            created_by=principal.user_id,
            created_at=now,
        )
        created_run, _ = self.repo.create_run(run)
        audit(
            self.repo,
            principal.organization_id,
            principal.user_id,
            "discovery.requested",
            "data_source",
            source_id,
            {"run_id": created_run.id},
            now=now,
        )
        self.repo.commit()
        return created_run
