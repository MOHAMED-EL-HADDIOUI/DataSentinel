"""Application-layer DTOs (plain dataclasses, independent of ORM and HTTP)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class Organization:
    id: str
    name: str
    slug: str
    created_at: datetime
    settings_json: dict[str, Any] = field(default_factory=dict)


@dataclass
class User:
    id: str
    email: str
    display_name: str
    password_hash: str
    status: str
    created_at: datetime
    updated_at: datetime


@dataclass
class Membership:
    organization_id: str
    user_id: str
    role: str
    created_at: datetime


@dataclass
class Invitation:
    id: str
    organization_id: str
    email: str
    role: str
    token_hash: str
    created_by: str | None
    expires_at: datetime
    accepted_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime


@dataclass
class SessionRecord:
    id: str
    user_id: str
    organization_id: str
    token_hash: str
    expires_at: datetime
    revoked_at: datetime | None
    created_at: datetime


@dataclass
class ApiKey:
    id: str
    organization_id: str
    name: str
    key_prefix: str
    role: str
    scopes: list[str]
    created_by: str | None
    expires_at: datetime | None
    revoked_at: datetime | None
    last_used_at: datetime | None
    created_at: datetime
    key_hash: str = ""


@dataclass
class DataSource:
    id: str
    organization_id: str
    name: str
    type: str
    config_safe_json: dict[str, Any]
    status: str
    last_tested_at: datetime | None
    version: int
    created_by: str | None
    created_at: datetime
    updated_at: datetime
    secret_encrypted: str | None = None


@dataclass
class DataAsset:
    id: str
    organization_id: str
    data_source_id: str
    qualified_name: str
    namespace: str | None
    asset_type: str
    owner: str | None
    tags: list[str]
    description: str | None
    last_discovered_at: datetime | None
    last_successful_check_at: datetime | None
    schema_fingerprint: str | None
    health_status: str
    created_at: datetime
    updated_at: datetime


@dataclass
class SchemaSnapshotRecord:
    id: str
    asset_id: str
    fingerprint: str
    schema_json: dict[str, Any]
    observed_at: datetime


@dataclass
class CheckDef:
    id: str
    check_key: str
    rule_type: str
    config_json: dict[str, Any]
    severity: str
    enabled: bool
    name: str | None
    owner: str | None
    remediation: str | None
    description: str | None
    sort_order: int


@dataclass
class ContractVersion:
    id: str
    contract_id: str
    version: int
    spec_json: dict[str, Any]
    created_by: str | None
    created_at: datetime
    checks: list[CheckDef] = field(default_factory=list)


@dataclass
class Contract:
    id: str
    organization_id: str
    asset_id: str
    name: str
    status: str
    current_version: int
    created_by: str | None
    created_at: datetime
    updated_at: datetime
    current: ContractVersion | None = None


@dataclass
class Run:
    id: str
    organization_id: str
    asset_id: str | None
    contract_version_id: str | None
    kind: str
    trigger_type: str
    status: str
    idempotency_key: str | None
    attempt_count: int
    max_attempts: int
    cancel_requested: bool
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    heartbeat_at: datetime | None
    error_code: str | None
    error_message: str | None
    summary_json: dict[str, Any]
    params_json: dict[str, Any]
    created_by: str | None
    created_at: datetime


@dataclass
class CheckResult:
    id: str
    run_id: str
    check_id: str | None
    check_key: str
    rule_type: str
    name: str | None
    severity: str
    status: str
    observed_json: dict[str, Any]
    expected_json: dict[str, Any]
    message: str | None
    duration_ms: int
    error_code: str | None
    created_at: datetime


@dataclass
class AssetProfileRecord:
    id: str
    organization_id: str
    asset_id: str
    run_id: str | None
    strategy: str
    is_exact: bool
    row_count: int
    column_count: int
    schema_fingerprint: str
    profile_json: dict[str, Any]
    duration_ms: int
    created_at: datetime


@dataclass
class MetricObservation:
    id: str
    organization_id: str
    asset_id: str
    metric_key: str
    value_numeric: float | None
    value_json: dict[str, Any] | None
    observed_at: datetime
    run_id: str | None
    is_valid: bool


@dataclass
class BaselineModel:
    id: str
    asset_id: str
    metric_key: str
    strategy: str
    config_json: dict[str, Any]
    snapshot_json: dict[str, Any]
    version: str
    updated_at: datetime


@dataclass
class Incident:
    id: str
    organization_id: str
    asset_id: str
    check_id: str | None
    check_key: str
    fingerprint: str
    title: str
    severity: str
    state: str
    first_seen_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None
    acknowledged_at: datetime | None
    acknowledged_by: str | None
    resolution_note: str | None
    current_run_id: str | None
    observed_json: dict[str, Any]
    expected_json: dict[str, Any]
    explanation: str | None
    event_count: int
    created_at: datetime
    updated_at: datetime


@dataclass
class IncidentEvent:
    id: str
    incident_id: str
    event_type: str
    actor_id: str | None
    payload_safe_json: dict[str, Any]
    created_at: datetime


@dataclass
class NotificationChannel:
    id: str
    organization_id: str
    name: str
    type: str
    config_safe_json: dict[str, Any]
    enabled: bool
    created_at: datetime
    updated_at: datetime
    secret_encrypted: str | None = None
    version: int = 1
    consecutive_failures: int = 0
    circuit_open_until: datetime | None = None


@dataclass
class NotificationDelivery:
    id: str
    incident_id: str
    channel_id: str
    event_type: str
    status: str
    attempt_count: int
    last_error: str | None
    created_at: datetime
    sent_at: datetime | None


@dataclass
class LineageNode:
    id: str
    organization_id: str
    namespace: str
    name: str
    node_type: str
    asset_id: str | None
    created_at: datetime
    updated_at: datetime


@dataclass
class LineageEdge:
    id: str
    organization_id: str
    upstream_node_id: str
    downstream_node_id: str
    last_run_id: str | None
    observed_at: datetime
    created_at: datetime


@dataclass
class AuditEvent:
    id: str
    organization_id: str
    actor_id: str | None
    action: str
    target_type: str
    target_id: str
    metadata_safe_json: dict[str, Any]
    created_at: datetime


@dataclass
class OutboxEvent:
    id: str
    organization_id: str | None
    event_type: str
    aggregate_id: str
    payload_json: dict[str, Any]
    attempts: int
    last_error: str | None
    created_at: datetime
    published_at: datetime | None
    dead_lettered_at: datetime | None = None
    traceparent: str | None = None


@dataclass
class Principal:
    """Authenticated caller scoped to exactly one organization."""

    organization_id: str
    organization_slug: str
    user_id: str
    email: str
    display_name: str
    role: str
    auth_type: str  # "session" | "api_key"
    scopes: list[str] | None = None
    session_id: str | None = None
    session_token_hash: str | None = None
    api_key_id: str | None = None


@dataclass
class UpsertSummary:
    discovered: int
    created: int
    updated: int
    schema_changes: int


@dataclass
class Page[T]:
    items: list[T]
    next_cursor: str | None = None
    total: int | None = None
