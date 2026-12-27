from __future__ import annotations

from datetime import datetime
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class Model(BaseModel):
    model_config = ConfigDict(extra="allow")


class User(Model):
    id: str
    email: str
    display_name: str
    created_at: datetime | None = None


class Organization(Model):
    id: str
    name: str
    slug: str
    created_at: datetime | None = None


class Source(Model):
    id: str
    name: str
    type: str
    config_safe_json: dict[str, Any] = Field(default_factory=dict)
    status: str
    version: int = 1
    last_tested_at: datetime | None = None


class ConnectionTest(Model):
    ok: bool
    message: str
    latency_ms: int = 0
    server_version: str | None = None


class Asset(Model):
    id: str
    data_source_id: str
    qualified_name: str
    namespace: str | None = None
    asset_type: str = "table"
    owner: str | None = None
    tags: list[str] = Field(default_factory=list)
    description: str | None = None
    health_status: str = "UNKNOWN"
    last_successful_check_at: datetime | None = None
    last_discovered_at: datetime | None = None
    schema_fingerprint: str | None = None


class ValidationIssue(Model):
    path: str
    message: str
    line: int | None = None
    column: int | None = None


class ValidationReport(Model):
    valid: bool
    errors: list[ValidationIssue] = Field(default_factory=list)
    spec: dict[str, Any] | None = None


class ContractVersion(Model):
    id: str
    contract_id: str
    version: int
    spec_json: dict[str, Any] = Field(default_factory=dict)
    checks: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime | None = None


class Contract(Model):
    id: str
    asset_id: str
    name: str
    status: str
    current_version: int = 1
    current: ContractVersion | None = None


class RunAccepted(Model):
    run_id: str
    status: str
    status_url: str | None = None
    idempotent_replay: bool = False


class Run(Model):
    id: str
    asset_id: str | None = None
    contract_version_id: str | None = None
    kind: str
    trigger_type: str
    status: str
    attempt_count: int = 0
    max_attempts: int = 1
    queued_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error_code: str | None = None
    error_message: str | None = None
    summary_json: dict[str, Any] = Field(default_factory=dict)
    params_json: dict[str, Any] = Field(default_factory=dict)


class CheckResult(Model):
    id: str
    run_id: str
    check_id: str | None = None
    check_key: str
    rule_type: str
    name: str | None = None
    severity: str
    status: str
    observed_json: dict[str, Any] = Field(default_factory=dict)
    expected_json: dict[str, Any] = Field(default_factory=dict)
    message: str | None = None
    duration_ms: int = 0
    error_code: str | None = None


class Page(Model, Generic[T]):
    items: list[T] = Field(default_factory=list)
    next_cursor: str | None = None


class Incident(Model):
    id: str
    asset_id: str
    check_key: str
    title: str
    severity: str
    state: str
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None
    resolved_at: datetime | None = None
    explanation: str | None = None
    event_count: int = 1
    observed_json: dict[str, Any] = Field(default_factory=dict)
    expected_json: dict[str, Any] = Field(default_factory=dict)
    current_run_id: str | None = None


class NotificationChannel(Model):
    id: str
    name: str
    type: str
    config_safe_json: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    version: int = 1
    circuit_open_until: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class NotificationDelivery(Model):
    id: str
    incident_id: str
    channel_id: str
    event_type: str
    status: str
    attempt_count: int = 0
    last_error: str | None = None
    created_at: datetime | None = None
    sent_at: datetime | None = None


class ChannelTestResult(Model):
    ok: bool
    status_code: int | None = None
    message: str


class DeadLetterEvent(Model):
    id: str
    event_type: str
    aggregate_id: str
    attempts: int = 0
    last_error: str | None = None
    created_at: datetime | None = None
    dead_lettered_at: datetime | None = None


class DeadLetterReplay(Model):
    id: str
    replayed: bool
