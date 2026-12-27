from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


def _id() -> Mapped[str]:
    return mapped_column(String(36), primary_key=True)


def _ts() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[str] = _id()
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    settings_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = _ts()


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("status IN ('ACTIVE', 'DISABLED')", name="ck_users_status"),)

    id: Mapped[str] = _id()
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class OrganizationMember(Base):
    __tablename__ = "organization_members"
    __table_args__ = (
        CheckConstraint(
            "role IN ('OWNER', 'ADMIN', 'DATA_ENGINEER', 'ANALYST', 'VIEWER')",
            name="ck_organization_members_role",
        ),
    )

    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = _ts()


class InvitationRow(Base):
    __tablename__ = "invitations"
    __table_args__ = (
        Index(
            "uq_invitation_pending_email",
            "organization_id",
            "email",
            unique=True,
            postgresql_where=text("accepted_at IS NULL AND revoked_at IS NULL"),
        ),
        Index("ix_invitations_org_created", "organization_id", "created_at"),
        CheckConstraint(
            "role IN ('OWNER', 'ADMIN', 'DATA_ENGINEER', 'ANALYST', 'VIEWER')",
            name="ck_invitations_role",
        ),
    )

    id: Mapped[str] = _id()
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = _ts()


class SessionRow(Base):
    __tablename__ = "sessions"

    id: Mapped[str] = _id()
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = _ts()


class ApiKeyRow(Base):
    __tablename__ = "api_keys"
    __table_args__ = (
        CheckConstraint(
            "role IN ('OWNER', 'ADMIN', 'DATA_ENGINEER', 'ANALYST', 'VIEWER')",
            name="ck_api_keys_role",
        ),
    )

    id: Mapped[str] = _id()
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(16), nullable=False, unique=True)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    scopes: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    created_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = _ts()


class DataSourceRow(Base):
    __tablename__ = "data_sources"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_data_sources_org_name"),
        CheckConstraint(
            "type IN ('postgres', 'mysql', 'csv', 'parquet', 'jsonl', 'duckdb', 'sqlite', 's3')",
            name="ck_data_sources_type",
        ),
        CheckConstraint("status IN ('UNTESTED', 'OK', 'ERROR')", name="ck_data_sources_status"),
    )

    id: Mapped[str] = _id()
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    type: Mapped[str] = mapped_column(String(20), nullable=False)
    config_safe_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    secret_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="UNTESTED")
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class DataAssetRow(Base):
    __tablename__ = "data_assets"
    __table_args__ = (
        UniqueConstraint(
            "data_source_id", "qualified_name", name="uq_data_assets_source_qualified"
        ),
        Index(
            "ix_data_assets_org_health",
            "organization_id",
            "health_status",
            "qualified_name",
            "id",
        ),
        Index("ix_data_assets_org_name", "organization_id", "qualified_name", "id"),
        Index(
            "ix_data_assets_org_discovered",
            "organization_id",
            text("(COALESCE(last_discovered_at, created_at))"),
            "id",
        ),
        Index(
            "ix_data_assets_org_checked",
            "organization_id",
            text("(COALESCE(last_successful_check_at, created_at))"),
            "id",
        ),
        CheckConstraint(
            "asset_type IN ('table', 'view', 'file')", name="ck_data_assets_asset_type"
        ),
        CheckConstraint(
            "health_status IN ('HEALTHY', 'WARNING', 'CRITICAL', 'UNKNOWN')",
            name="ck_data_assets_health_status",
        ),
    )

    id: Mapped[str] = _id()
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    data_source_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    qualified_name: Mapped[str] = mapped_column(String(512), nullable=False)
    namespace: Mapped[str | None] = mapped_column(String(256), nullable=True)
    asset_type: Mapped[str] = mapped_column(String(20), nullable=False, default="table")
    owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    tags: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_discovered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_successful_check_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    schema_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    health_status: Mapped[str] = mapped_column(String(20), nullable=False, default="UNKNOWN")
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class AssetSchemaSnapshotRow(Base):
    __tablename__ = "asset_schema_snapshots"
    __table_args__ = (Index("ix_schema_snapshots_asset_observed", "asset_id", "observed_at"),)

    id: Mapped[str] = _id()
    asset_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("data_assets.id", ondelete="CASCADE"), nullable=False
    )
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    schema_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    observed_at: Mapped[datetime] = _ts()


class ContractRow(Base):
    __tablename__ = "contracts"
    __table_args__ = (
        UniqueConstraint("organization_id", "asset_id", "name", name="uq_contracts_org_asset_name"),
        CheckConstraint("status IN ('ACTIVE', 'DISABLED')", name="ck_contracts_status"),
    )

    id: Mapped[str] = _id()
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    asset_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("data_assets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class ContractVersionRow(Base):
    __tablename__ = "contract_versions"
    __table_args__ = (
        UniqueConstraint("contract_id", "version", name="uq_contract_versions_contract_version"),
    )

    id: Mapped[str] = _id()
    contract_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("contracts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    spec_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = _ts()


class CheckRow(Base):
    __tablename__ = "checks"
    __table_args__ = (
        UniqueConstraint("contract_version_id", "check_key", name="uq_checks_version_key"),
        CheckConstraint(
            "severity IN ('INFO', 'WARNING', 'ERROR', 'CRITICAL')", name="ck_checks_severity"
        ),
    )

    id: Mapped[str] = _id()
    contract_version_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("contract_versions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    check_key: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_type: Mapped[str] = mapped_column(String(40), nullable=False)
    config_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    remediation: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class RunRow(Base):
    __tablename__ = "runs"
    __table_args__ = (
        Index("ix_runs_org_created", "organization_id", "created_at", "id"),
        Index("ix_runs_org_status", "organization_id", "status"),
        Index("ix_runs_asset_created", "asset_id", "created_at"),
        Index("ix_runs_status_heartbeat", "status", "heartbeat_at"),
        CheckConstraint("kind IN ('DISCOVERY', 'PROFILE', 'VALIDATION')", name="ck_runs_kind"),
        CheckConstraint(
            "trigger_type IN ('MANUAL', 'SCHEDULE', 'API', 'CLI', 'SYSTEM')",
            name="ck_runs_trigger_type",
        ),
        CheckConstraint(
            "status IN ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED', 'TIMED_OUT')",
            name="ck_runs_status",
        ),
    )

    id: Mapped[str] = _id()
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    asset_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("data_assets.id", ondelete="SET NULL"), nullable=True
    )
    contract_version_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("contract_versions.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    trigger_type: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(220), nullable=True, unique=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    queued_at: Mapped[datetime] = _ts()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    params_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = _ts()


class CheckResultRow(Base):
    __tablename__ = "check_results"
    __table_args__ = (
        UniqueConstraint("run_id", "check_key", name="uq_check_results_run_key"),
        Index("ix_check_results_run", "run_id"),
        CheckConstraint(
            "severity IN ('INFO', 'WARNING', 'ERROR', 'CRITICAL')",
            name="ck_check_results_severity",
        ),
        CheckConstraint(
            "status IN ('PASSED', 'FAILED', 'ERROR', 'SKIPPED')",
            name="ck_check_results_status",
        ),
    )

    id: Mapped[str] = _id()
    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("runs.id", ondelete="CASCADE"), nullable=False
    )
    check_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("checks.id", ondelete="SET NULL"), nullable=True
    )
    check_key: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_type: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    observed_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    expected_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = _ts()


class AssetProfileRow(Base):
    __tablename__ = "asset_profiles"
    __table_args__ = (
        Index("ix_asset_profiles_asset_created", "asset_id", "created_at"),
        CheckConstraint(
            "strategy IN ('FULL', 'SAMPLE', 'INCREMENTAL')", name="ck_asset_profiles_strategy"
        ),
    )

    id: Mapped[str] = _id()
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    asset_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("data_assets.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    strategy: Mapped[str] = mapped_column(String(16), nullable=False)
    is_exact: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    row_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    column_count: Mapped[int] = mapped_column(Integer, nullable=False)
    schema_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    profile_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = _ts()


class MetricObservationRow(Base):
    __tablename__ = "metric_observations"
    __table_args__ = (
        Index("ix_metric_obs_asset_metric_observed", "asset_id", "metric_key", "observed_at"),
    )

    id: Mapped[str] = _id()
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    asset_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("data_assets.id", ondelete="CASCADE"), nullable=False
    )
    metric_key: Mapped[str] = mapped_column(String(200), nullable=False)
    value_numeric: Mapped[float | None] = mapped_column(Float, nullable=True)
    value_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    is_valid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class BaselineModelRow(Base):
    __tablename__ = "baseline_models"
    __table_args__ = (
        UniqueConstraint("asset_id", "metric_key", name="uq_baseline_models_asset_metric"),
    )

    id: Mapped[str] = _id()
    asset_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("data_assets.id", ondelete="CASCADE"), nullable=False
    )
    metric_key: Mapped[str] = mapped_column(String(200), nullable=False)
    strategy: Mapped[str] = mapped_column(String(40), nullable=False)
    config_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    snapshot_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    version: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    updated_at: Mapped[datetime] = _ts()


class IncidentRow(Base):
    __tablename__ = "incidents"
    __table_args__ = (
        Index(
            "uq_incidents_unresolved",
            "asset_id",
            "fingerprint",
            unique=True,
            postgresql_where=text("state IN ('OPEN', 'ACKNOWLEDGED')"),
        ),
        Index("ix_incidents_org_state_severity", "organization_id", "state", "severity"),
        Index("ix_incidents_org_last_seen", "organization_id", "last_seen_at"),
        CheckConstraint(
            "severity IN ('INFO', 'WARNING', 'ERROR', 'CRITICAL')", name="ck_incidents_severity"
        ),
        CheckConstraint("state IN ('OPEN', 'ACKNOWLEDGED', 'RESOLVED')", name="ck_incidents_state"),
    )

    id: Mapped[str] = _id()
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    asset_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("data_assets.id", ondelete="CASCADE"), nullable=False
    )
    check_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    check_key: Mapped[str] = mapped_column(String(64), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(400), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    state: Mapped[str] = mapped_column(String(20), nullable=False, default="OPEN")
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    current_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    observed_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    expected_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    event_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class IncidentEventRow(Base):
    __tablename__ = "incident_events"
    __table_args__ = (
        Index("ix_incident_events_incident_created", "incident_id", "created_at"),
        CheckConstraint(
            "event_type IN ('OPENED', 'RECURRED', 'ACKNOWLEDGED', 'RESOLVED', 'AUTO_RESOLVED')",
            name="ck_incident_events_event_type",
        ),
    )

    id: Mapped[str] = _id()
    incident_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    payload_safe_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = _ts()


class NotificationChannelRow(Base):
    __tablename__ = "notification_channels"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_notification_channels_org_name"),
        Index("ix_notification_channels_org_created", "organization_id", "created_at", "id"),
        CheckConstraint(
            "type IN ('WEBHOOK', 'EMAIL', 'SLACK', 'TEAMS', 'PAGERDUTY')",
            name="ck_notification_channels_type",
        ),
    )

    id: Mapped[str] = _id()
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    type: Mapped[str] = mapped_column(String(20), nullable=False)
    config_safe_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    secret_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    circuit_open_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class NotificationDeliveryRow(Base):
    __tablename__ = "notification_deliveries"
    __table_args__ = (
        UniqueConstraint(
            "incident_id", "channel_id", "event_type", name="uq_delivery_incident_channel_event"
        ),
        Index("ix_deliveries_status", "status"),
        Index("ix_deliveries_org_created", "organization_id", "created_at", "id"),
        CheckConstraint(
            "status IN ('PENDING', 'SENT', 'FAILED')", name="ck_notification_deliveries_status"
        ),
    )

    id: Mapped[str] = _id()
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    incident_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False
    )
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("notification_channels.id", ondelete="CASCADE"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = _ts()
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class LineageNodeRow(Base):
    __tablename__ = "lineage_nodes"
    __table_args__ = (
        UniqueConstraint("organization_id", "namespace", "name", name="uq_lineage_nodes_identity"),
        CheckConstraint("node_type IN ('DATASET', 'JOB')", name="ck_lineage_nodes_node_type"),
    )

    id: Mapped[str] = _id()
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    namespace: Mapped[str] = mapped_column(String(512), nullable=False)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    node_type: Mapped[str] = mapped_column(String(16), nullable=False)
    asset_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("data_assets.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class LineageEdgeRow(Base):
    __tablename__ = "lineage_edges"
    __table_args__ = (
        UniqueConstraint("upstream_node_id", "downstream_node_id", name="uq_lineage_edges_pair"),
    )

    id: Mapped[str] = _id()
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    upstream_node_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("lineage_nodes.id", ondelete="CASCADE"), nullable=False
    )
    downstream_node_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("lineage_nodes.id", ondelete="CASCADE"), nullable=False
    )
    last_run_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    observed_at: Mapped[datetime] = _ts()
    created_at: Mapped[datetime] = _ts()


class AuditEventRow(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_org_created", "organization_id", "created_at", "id"),)

    id: Mapped[str] = _id()
    organization_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    actor_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    target_type: Mapped[str] = mapped_column(String(40), nullable=False)
    target_id: Mapped[str] = mapped_column(String(128), nullable=False)
    metadata_safe_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = _ts()


class OutboxEventRow(Base):
    __tablename__ = "outbox_events"
    __table_args__ = (
        Index("ix_outbox_unpublished", "published_at", "created_at", "id"),
        Index(
            "ix_outbox_org_dead_lettered",
            "organization_id",
            "dead_lettered_at",
            postgresql_where=text("dead_lettered_at IS NOT NULL"),
        ),
    )

    id: Mapped[str] = _id()
    organization_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_id: Mapped[str] = mapped_column(String(128), nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = _ts()
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dead_lettered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    traceparent: Mapped[str | None] = mapped_column(String(128), nullable=True)
