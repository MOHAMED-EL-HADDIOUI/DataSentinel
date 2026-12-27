from __future__ import annotations

import base64
import hashlib
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration. Validated at startup; secrets have no defaults in production."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", populate_by_name=True
    )

    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    public_base_url: str = "http://localhost:3000"
    api_base_url: str = "http://localhost:8000"
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )

    database_url: str = "postgresql+psycopg://datasentinel:datasentinel@localhost:5432/datasentinel"
    db_pool_size: int = Field(default=5, ge=1, le=100)
    db_statement_timeout_ms: int = Field(default=15000, ge=100, le=600000)

    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"
    rate_limit_backend: Literal["memory", "valkey"] = "memory"
    rate_limit_redis_url: str = ""

    session_secret: str = "dev-only-change-me"
    encryption_key: str = Field(
        default="", validation_alias=AliasChoices("DATASENTINEL_ENCRYPTION_KEY", "ENCRYPTION_KEY")
    )
    session_ttl_hours: int = Field(default=24, ge=1, le=720)
    allow_private_source_hosts: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS", "ALLOW_PRIVATE_SOURCE_HOSTS"
        ),
    )
    allowed_file_roots: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["examples/sample-data", "/tmp/datasentinel"],
        validation_alias=AliasChoices("DATASENTINEL_ALLOWED_FILE_ROOTS", "ALLOWED_FILE_ROOTS"),
    )
    metrics_enabled: bool = True
    metrics_token: str = Field(
        default="", validation_alias=AliasChoices("DATASENTINEL_METRICS_TOKEN", "METRICS_TOKEN")
    )

    otel_exporter_otlp_endpoint: str = ""
    otel_service_name: str = "datasentinel-api"

    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = "datasentinel@example.invalid"
    smtp_starttls: bool = True

    run_max_attempts: int = Field(default=3, ge=1, le=10)
    run_stuck_after_seconds: int = Field(default=300, ge=30, le=86400)
    run_timeout_seconds: int = Field(default=900, ge=30, le=86400)
    notification_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    notification_circuit_breaker_threshold: int = Field(default=5, ge=1, le=100)
    notification_circuit_breaker_cooldown_seconds: int = Field(default=60, ge=1, le=3600)
    outbox_max_attempts: int = Field(default=10, ge=1, le=100)

    @field_validator("cors_origins", "allowed_file_roots", mode="before")
    @classmethod
    def _split_csv(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    def fernet_key(self) -> bytes:
        """Return a Fernet key. Production requires an explicit DATASENTINEL_ENCRYPTION_KEY."""
        if self.encryption_key:
            return self.encryption_key.encode("utf-8")
        # Development/test fallback: derive deterministically from the session secret.
        digest = hashlib.sha256(f"datasentinel-dev-key:{self.session_secret}".encode()).digest()
        return base64.urlsafe_b64encode(digest)

    def validate_for_runtime(self) -> None:
        if not self.is_production:
            return
        problems: list[str] = []
        if (
            self.session_secret
            in {"dev-only-change-me", "change-me-in-production-please-use-a-long-random-value"}
            or len(self.session_secret) < 24
        ):
            problems.append("SESSION_SECRET must be set to a strong random value in production")
        if not self.encryption_key:
            problems.append("DATASENTINEL_ENCRYPTION_KEY must be set in production")
        if not self.cors_origins or "*" in self.cors_origins:
            problems.append("CORS_ORIGINS must be an explicit allowlist in production")
        if problems:
            raise RuntimeError("Invalid production configuration: " + "; ".join(problems))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
