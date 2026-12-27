from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PageOut[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None


class ItemsOut[T](BaseModel):
    items: list[T]


# ---- auth / org / members ----
class OrganizationOut(ORMModel):
    id: str
    name: str
    slug: str
    created_at: datetime


class RetentionOut(BaseModel):
    completed_runs_days: int | None = None
    published_outbox_days: int | None = None
    asset_profiles_days: int | None = None
    metric_observations_days: int | None = None
    resolved_incidents_days: int | None = None
    audit_events_days: int | None = None


class RetentionIn(BaseModel):
    completed_runs_days: int | None = Field(default=None, ge=1, le=3650)
    published_outbox_days: int | None = Field(default=None, ge=1, le=3650)
    asset_profiles_days: int | None = Field(default=None, ge=1, le=3650)
    metric_observations_days: int | None = Field(default=None, ge=1, le=3650)
    resolved_incidents_days: int | None = Field(default=None, ge=1, le=3650)
    audit_events_days: int | None = Field(default=None, ge=30, le=3650)


class WorkspaceOut(BaseModel):
    id: str
    name: str
    slug: str
    created_at: datetime
    retention: RetentionOut


class WorkspaceRenameRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class WorkspaceRetentionUpdate(BaseModel):
    retention: RetentionIn = Field(default_factory=RetentionIn)


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class BootstrapRequest(BaseModel):
    organization_name: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=3, max_length=254)
    display_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8, max_length=256)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)
    organization_slug: str | None = Field(default=None, max_length=80)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=256)


class UpdateProfileRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)


class BootstrapStatusOut(BaseModel):
    bootstrapped: bool
    version: str


class UserOut(ORMModel):
    id: str
    email: str
    display_name: str
    created_at: datetime


class AuthResponse(BaseModel):
    user: UserOut
    organization: OrganizationOut
    role: str
    csrf_token: str


class OrganizationMembershipOut(BaseModel):
    id: str
    name: str
    slug: str
    role: str


class SwitchOrganizationRequest(BaseModel):
    organization_slug: str = Field(min_length=1, max_length=80)


class MeResponse(BaseModel):
    user_id: str
    email: str
    display_name: str
    role: str
    auth_type: str
    organization: OrganizationMembershipOut
    organizations: list[OrganizationMembershipOut]
    permissions: list[str]
    csrf_token: str | None = None


class InvitationCreate(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    role: str = Field(min_length=1, max_length=32)
    expires_in_days: int = Field(default=7, ge=1, le=30)


class InvitationOut(ORMModel):
    id: str
    organization_id: str
    email: str
    role: str
    expires_at: datetime
    accepted_at: datetime | None = None
    revoked_at: datetime | None = None
    created_by: str | None = None
    created_at: datetime


class InvitationCreated(InvitationOut):
    token: str
    email_sent: bool = False


class AcceptInvitationRequest(BaseModel):
    token: str = Field(min_length=1, max_length=512)
    password: str | None = Field(default=None, max_length=256)
    display_name: str | None = Field(default=None, max_length=120)


class MemberOut(BaseModel):
    user_id: str
    email: str
    display_name: str
    role: str
    created_at: datetime


class MemberCreate(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    display_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8, max_length=256)
    role: str


class MemberRoleUpdate(BaseModel):
    role: str


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] | None = None
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)
    role: str | None = None


class ApiKeyOut(ORMModel):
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


class ApiKeyCreated(ApiKeyOut):
    secret: str


class AuditEventOut(ORMModel):
    id: str
    actor_id: str | None
    action: str
    target_type: str
    target_id: str
    metadata_safe_json: dict[str, Any]
    created_at: datetime


# ---- sources ----
class DataSourceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    type: str
    config_safe: dict[str, Any] = Field(default_factory=dict)
    secret: dict[str, Any] | None = None


class DataSourceUpdate(BaseModel):
    expected_version: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    config_safe: dict[str, Any] | None = None
    secret: dict[str, Any] | None = None


class DataSourceOut(ORMModel):
    id: str
    name: str
    type: str
    config_safe_json: dict[str, Any]
    status: str
    last_tested_at: datetime | None
    version: int
    created_by: str | None
    created_at: datetime
    updated_at: datetime


class ConnectionTestOut(ORMModel):
    ok: bool
    message: str
    latency_ms: int
    server_version: str | None = None
    capabilities: dict[str, Any] | None = None


# ---- assets ----
class AssetOut(ORMModel):
    id: str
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


class AssetUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner: str | None = Field(default=None, max_length=128)
    tags: list[str] | None = Field(default=None, max_length=32)
    description: str | None = Field(default=None, max_length=2000)


class ProfileRunCreate(BaseModel):
    strategy: Literal["FULL", "SAMPLE", "INCREMENTAL"] = "FULL"
    sample_percent: float = Field(default=10.0, gt=0, le=100)
    timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    include_top_values: bool = False
    top_values_limit: int = Field(default=5, ge=1, le=20)
    excluded_columns: list[str] = Field(default_factory=list, max_length=200)
    incremental_column: str | None = Field(default=None, max_length=128)


class AssetProfileOut(ORMModel):
    id: str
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


class ProfileLatestOut(BaseModel):
    latest: AssetProfileOut | None


class SchemaSnapshotOut(ORMModel):
    id: str
    asset_id: str
    fingerprint: str
    schema_payload: dict[str, Any] = Field(alias="schema_json")
    observed_at: datetime


class BaselineOut(ORMModel):
    id: str
    asset_id: str
    metric_key: str
    strategy: str
    config_json: dict[str, Any]
    snapshot_json: dict[str, Any]
    version: str
    updated_at: datetime


# ---- contracts ----
class ContractDraft(BaseModel):
    yaml: str | None = None
    spec: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _one_of(self) -> ContractDraft:
        if (self.yaml is None) == (self.spec is None):
            raise ValueError("Provide exactly one of 'yaml' or 'spec'")
        return self

    def text_and_format(self) -> tuple[str, str]:
        import json

        if self.yaml is not None:
            return self.yaml, "yaml"
        return json.dumps(self.spec), "json"


class ValidationIssueOut(BaseModel):
    path: str
    message: str
    line: int | None = None
    column: int | None = None


class ValidationReportOut(BaseModel):
    valid: bool
    errors: list[ValidationIssueOut]
    spec: dict[str, Any] | None = None


class ContractCreate(ContractDraft):
    asset_id: str
    name: str = Field(min_length=1, max_length=160)


class ContractUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    yaml: str | None = None
    spec: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _one_of(self) -> ContractUpdate:
        if (self.yaml is None) == (self.spec is None):
            raise ValueError("Provide exactly one of 'yaml' or 'spec'")
        return self

    def text_and_format(self) -> tuple[str, str]:
        import json

        if self.yaml is not None:
            return self.yaml, "yaml"
        return json.dumps(self.spec), "json"


class ContractStatusUpdate(BaseModel):
    status: Literal["ACTIVE", "DISABLED"]


class CheckOut(ORMModel):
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


class ContractVersionOut(ORMModel):
    id: str
    contract_id: str
    version: int
    spec_json: dict[str, Any]
    created_by: str | None
    created_at: datetime
    checks: list[CheckOut] = Field(default_factory=list)


class ContractOut(ORMModel):
    id: str
    asset_id: str
    name: str
    status: str
    current_version: int
    created_by: str | None
    created_at: datetime
    updated_at: datetime
    current: ContractVersionOut | None = None


# ---- runs ----
class RunOut(ORMModel):
    id: str
    organization_id: str
    asset_id: str | None
    contract_version_id: str | None
    kind: str
    trigger_type: str
    status: str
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


class RunAcceptedOut(BaseModel):
    run_id: str
    status: str
    status_url: str
    idempotent_replay: bool = False


class CheckResultOut(ORMModel):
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


class CheckResultListOut(BaseModel):
    items: list[CheckResultOut]


# ---- incidents ----
class IncidentOut(ORMModel):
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


class IncidentEventOut(ORMModel):
    id: str
    incident_id: str
    event_type: str
    actor_id: str | None
    payload_safe_json: dict[str, Any]
    created_at: datetime


class IncidentDetailOut(BaseModel):
    incident: IncidentOut
    events: list[IncidentEventOut]
    asset: AssetOut | None
    current_run: RunOut | None


class IncidentAcknowledge(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class IncidentResolve(BaseModel):
    note: str = Field(min_length=1, max_length=1000)


# ---- notifications ----
class ChannelCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    type: str
    config: dict[str, Any] = Field(default_factory=dict)
    secret: dict[str, Any] | None = None


class ChannelUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int | None = Field(default=None, ge=1, strict=True)
    name: str | None = Field(default=None, max_length=120)
    enabled: bool | None = None
    config: dict[str, Any] | None = None
    secret: dict[str, Any] | None = None


class ChannelOut(ORMModel):
    id: str
    name: str
    type: str
    config_safe_json: dict[str, Any]
    enabled: bool
    version: int
    circuit_open_until: datetime | None = None
    created_at: datetime
    updated_at: datetime


class WebhookTestRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    signing_secret: str | None = Field(default=None, max_length=512)


class WebhookTestOut(BaseModel):
    ok: bool
    status_code: int | None
    message: str


class ChannelTestOut(BaseModel):
    ok: bool
    status_code: int | None
    message: str


class DeliveryOut(ORMModel):
    id: str
    incident_id: str
    channel_id: str
    event_type: str
    status: str
    attempt_count: int
    last_error: str | None
    created_at: datetime
    sent_at: datetime | None


class DeadLetterOut(ORMModel):
    id: str
    event_type: str
    aggregate_id: str
    attempts: int
    last_error: str | None
    created_at: datetime
    dead_lettered_at: datetime | None


class DeadLetterReplayOut(BaseModel):
    id: str
    replayed: bool


# ---- integrations ----
class DbtIngestRequest(BaseModel):
    manifest: dict[str, Any]
    run_results: dict[str, Any] | None = None
