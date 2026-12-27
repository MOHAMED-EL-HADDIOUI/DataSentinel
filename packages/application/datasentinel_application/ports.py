"""Repository, connector-provider and job-queue ports (interfaces owned by the application)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from datasentinel_connectors_base.models import DiscoveredAsset
from datasentinel_connectors_base.protocol import DataConnector

from datasentinel_application.models import (
    ApiKey,
    AssetProfileRecord,
    AuditEvent,
    BaselineModel,
    CheckDef,
    CheckResult,
    Contract,
    ContractVersion,
    DataAsset,
    DataSource,
    Incident,
    IncidentEvent,
    Invitation,
    LineageEdge,
    LineageNode,
    Membership,
    MetricObservation,
    NotificationChannel,
    NotificationDelivery,
    Organization,
    OutboxEvent,
    Page,
    Run,
    SchemaSnapshotRecord,
    SessionRecord,
    UpsertSummary,
    User,
)


class Repository(Protocol):
    """Persistence port. Methods mutate the current unit of work and flush;
    the calling service decides when to call ``commit()``.
    """

    def commit(self) -> None: ...
    def rollback(self) -> None: ...
    def close(self) -> None: ...
    def try_advisory_lock(self, name: str) -> bool: ...
    def release_advisory_lock(self, name: str) -> None: ...

    # ---- Organizations, users, members, sessions ----
    def count_users(self) -> int: ...
    def create_organization_with_owner(
        self, name: str, slug: str, email: str, display_name: str, password_hash: str, now: datetime
    ) -> tuple[Organization, User, Membership]: ...
    def get_user_by_email(self, email: str) -> User | None: ...
    def get_user(self, user_id: str) -> User | None: ...
    def update_user_display_name(
        self, user_id: str, display_name: str, now: datetime
    ) -> User | None: ...
    def create_organization(
        self, name: str, slug: str, owner_user_id: str, now: datetime
    ) -> Organization: ...
    def get_organization(self, organization_id: str) -> Organization | None: ...
    def get_organization_by_slug(self, slug: str) -> Organization | None: ...
    def list_organizations(self, limit: int, cursor: str | None) -> Page[Organization]: ...
    def update_organization_settings(
        self, organization_id: str, settings_json: dict[str, Any]
    ) -> Organization | None: ...
    def update_organization_name(self, organization_id: str, name: str) -> Organization | None: ...
    def purge_organization_data(
        self, organization_id: str, cutoffs: dict[str, datetime | None]
    ) -> dict[str, int]: ...
    def list_memberships_for_user(self, user_id: str) -> list[tuple[Membership, Organization]]: ...
    def get_membership(self, user_id: str, organization_id: str) -> Membership | None: ...
    def count_members_with_role(self, organization_id: str, role: str) -> int: ...
    def list_members(self, organization_id: str, limit: int) -> list[tuple[Membership, User]]: ...
    def create_member(
        self,
        organization_id: str,
        email: str,
        display_name: str,
        password_hash: str,
        role: str,
        now: datetime,
    ) -> tuple[User, Membership]: ...
    def update_member_role(
        self, organization_id: str, user_id: str, role: str
    ) -> Membership | None: ...
    def create_invitation(
        self,
        organization_id: str,
        email: str,
        role: str,
        token_hash: str,
        created_by: str | None,
        expires_at: datetime,
        now: datetime,
    ) -> Invitation: ...
    def get_invitation(self, organization_id: str, invitation_id: str) -> Invitation | None: ...
    def get_invitation_by_token_hash(self, token_hash: str) -> Invitation | None: ...
    def list_invitations(self, organization_id: str, limit: int) -> list[Invitation]: ...
    def find_pending_invitation(
        self, organization_id: str, email: str, now: datetime
    ) -> Invitation | None: ...
    def revoke_invitation(
        self, organization_id: str, invitation_id: str, now: datetime
    ) -> Invitation | None: ...
    def accept_invitation_record(self, invitation_id: str, now: datetime) -> bool: ...
    def add_existing_user_membership(
        self, organization_id: str, user_id: str, role: str, now: datetime
    ) -> Membership | None: ...
    def create_session(
        self,
        user_id: str,
        organization_id: str,
        token_hash: str,
        expires_at: datetime,
        now: datetime,
    ) -> SessionRecord: ...
    def get_session_principal(
        self, token_hash: str, now: datetime
    ) -> tuple[SessionRecord, User, Organization, Membership] | None: ...
    def revoke_session(self, token_hash: str, now: datetime) -> None: ...
    def update_user_password(self, user_id: str, password_hash: str, now: datetime) -> None: ...
    def revoke_other_sessions(
        self, user_id: str, keep_session_id: str | None, now: datetime
    ) -> int: ...
    def switch_session_organization(
        self, session_id: str, organization_id: str
    ) -> SessionRecord | None: ...

    # ---- API keys ----
    def create_api_key(
        self,
        organization_id: str,
        name: str,
        key_prefix: str,
        key_hash: str,
        scopes: list[str],
        role: str,
        created_by: str | None,
        expires_at: datetime | None,
        now: datetime,
    ) -> ApiKey: ...
    def get_api_key_by_prefix(self, prefix: str) -> ApiKey | None: ...
    def touch_api_key(self, key_id: str, now: datetime) -> None: ...
    def list_api_keys(
        self, organization_id: str, limit: int, cursor: str | None
    ) -> Page[ApiKey]: ...
    def revoke_api_key(self, organization_id: str, key_id: str, now: datetime) -> ApiKey | None: ...

    # ---- Sources ----
    def create_data_source(
        self,
        organization_id: str,
        name: str,
        source_type: str,
        config_safe_json: dict[str, Any],
        secret_encrypted: str | None,
        created_by: str | None,
        now: datetime,
    ) -> DataSource: ...
    def list_data_sources(
        self, organization_id: str, limit: int, cursor: str | None
    ) -> Page[DataSource]: ...
    def get_data_source(self, organization_id: str, source_id: str) -> DataSource | None: ...
    def get_data_source_for_worker(self, source_id: str) -> DataSource | None: ...
    def update_data_source(
        self,
        organization_id: str,
        source_id: str,
        expected_version: int,
        name: str | None,
        config_safe_json: dict[str, Any] | None,
        secret_encrypted: str | None,
        now: datetime,
    ) -> DataSource | None: ...
    def set_data_source_status(
        self, source_id: str, status: str, tested_at: datetime | None
    ) -> None: ...

    # ---- Assets ----
    def upsert_assets(
        self,
        organization_id: str,
        source_id: str,
        lineage_namespace: str,
        assets: list[DiscoveredAsset],
        now: datetime,
    ) -> UpsertSummary: ...
    def list_assets(
        self,
        organization_id: str,
        *,
        q: str | None,
        health: str | None,
        source_id: str | None,
        asset_type: str | None,
        sort: str,
        limit: int,
        cursor: str | None,
    ) -> Page[DataAsset]: ...
    def get_asset(self, organization_id: str, asset_id: str) -> DataAsset | None: ...
    def get_asset_for_worker(self, asset_id: str) -> DataAsset | None: ...
    def find_asset_by_qualified_name(
        self, organization_id: str, qualified_name: str, *, data_source_id: str | None = None
    ) -> DataAsset | None: ...
    def update_asset_health(
        self,
        asset_id: str,
        health: str,
        last_successful_check_at: datetime | None,
        schema_fingerprint: str | None,
        now: datetime,
    ) -> None: ...
    def update_asset_metadata(
        self,
        organization_id: str,
        asset_id: str,
        owner: str | None,
        tags: list[str] | None,
        description: str | None,
        now: datetime,
    ) -> DataAsset | None: ...
    def list_schema_snapshots(self, asset_id: str, limit: int) -> list[SchemaSnapshotRecord]: ...
    def save_asset_profile(
        self,
        profile: AssetProfileRecord,
        schema_snapshot: SchemaSnapshotRecord | None,
    ) -> None: ...
    def get_latest_profile(self, asset_id: str) -> AssetProfileRecord | None: ...
    def list_profiles(self, asset_id: str, limit: int) -> list[AssetProfileRecord]: ...

    # ---- Contracts ----
    def create_contract(
        self,
        organization_id: str,
        asset_id: str,
        name: str,
        spec_json: dict[str, Any],
        checks: list[CheckDef],
        created_by: str | None,
        now: datetime,
    ) -> Contract: ...
    def add_contract_version(
        self,
        contract_id: str,
        spec_json: dict[str, Any],
        checks: list[CheckDef],
        created_by: str | None,
        now: datetime,
    ) -> ContractVersion: ...
    def get_contract(self, organization_id: str, contract_id: str) -> Contract | None: ...
    def list_contracts(
        self,
        organization_id: str,
        *,
        asset_id: str | None,
        status: str | None,
        limit: int,
        cursor: str | None,
    ) -> Page[Contract]: ...
    def list_contract_versions(
        self, contract_id: str, limit: int, cursor: str | None
    ) -> Page[ContractVersion]: ...
    def get_contract_version_for_worker(self, version_id: str) -> ContractVersion | None: ...
    def set_contract_status(
        self, contract_id: str, status: str, now: datetime
    ) -> Contract | None: ...
    def rename_contract(self, contract_id: str, name: str, now: datetime) -> Contract | None: ...
    def list_scheduled_contracts(self, limit: int, cursor: str | None) -> Page[Contract]: ...

    # ---- Runs ----
    def create_run(
        self, run: Run, outbox_event_type: str = "run.requested"
    ) -> tuple[Run, bool]: ...
    def save_ingested_validation_run(self, run: Run, results: list[CheckResult]) -> Run: ...
    def get_run(self, organization_id: str, run_id: str) -> Run | None: ...
    def get_run_for_worker(self, run_id: str) -> Run | None: ...
    def list_runs(
        self,
        organization_id: str,
        *,
        kind: str | None,
        status: str | None,
        asset_id: str | None,
        contract_version_id: str | None,
        limit: int,
        cursor: str | None,
    ) -> Page[Run]: ...
    def claim_run(self, run_id: str, now: datetime) -> bool: ...
    def heartbeat_run(self, run_id: str, now: datetime) -> None: ...
    def finish_run(
        self,
        run_id: str,
        status: str,
        summary_json: dict[str, Any],
        now: datetime,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> Run | None: ...
    def requeue_run(
        self, run_id: str, error_code: str, error_message: str, now: datetime
    ) -> Run | None: ...
    def request_cancel(self, organization_id: str, run_id: str, now: datetime) -> Run | None: ...
    def save_check_results(self, run_id: str, results: list[CheckResult]) -> None: ...
    def list_check_results(self, run_id: str) -> list[CheckResult]: ...
    def list_stuck_runs(self, cutoff: datetime, limit: int = 50) -> list[Run]: ...

    # ---- Metrics & baselines ----
    def add_metric_observation(self, observation: MetricObservation) -> None: ...
    def list_metric_observations(
        self,
        asset_id: str,
        metric_key: str,
        *,
        limit: int,
        before: datetime | None,
        valid_only: bool,
    ) -> list[MetricObservation]: ...
    def upsert_baseline_model(
        self,
        asset_id: str,
        metric_key: str,
        strategy: str,
        config_json: dict[str, Any],
        snapshot_json: dict[str, Any],
        version: str,
        now: datetime,
    ) -> None: ...
    def list_baseline_models(self, asset_id: str) -> list[BaselineModel]: ...

    # ---- Incidents ----
    def find_unresolved_incident(self, asset_id: str, fingerprint: str) -> Incident | None: ...
    def create_incident(self, incident: Incident, event: IncidentEvent) -> Incident: ...
    def add_incident_event(self, event: IncidentEvent) -> None: ...
    def update_incident_recurrence(
        self,
        incident_id: str,
        run_id: str,
        observed_json: dict[str, Any],
        expected_json: dict[str, Any],
        explanation: str | None,
        severity: str,
        now: datetime,
    ) -> Incident | None: ...
    def update_incident_state(
        self,
        incident_id: str,
        state: str,
        now: datetime,
        *,
        resolution_note: str | None = None,
        resolved_at: datetime | None = None,
        acknowledged_at: datetime | None = None,
        acknowledged_by: str | None = None,
    ) -> Incident | None: ...
    def list_incidents(
        self,
        organization_id: str,
        *,
        state: str | None,
        severity: str | None,
        asset_id: str | None,
        q: str | None,
        limit: int,
        cursor: str | None,
    ) -> Page[Incident]: ...
    def get_incident(self, organization_id: str, incident_id: str) -> Incident | None: ...
    def get_incident_for_worker(self, incident_id: str) -> Incident | None: ...
    def list_incident_events(self, incident_id: str, limit: int = 200) -> list[IncidentEvent]: ...
    def list_unresolved_incidents_for_asset(self, asset_id: str) -> list[Incident]: ...

    # ---- Notifications ----
    def create_channel(
        self,
        organization_id: str,
        name: str,
        channel_type: str,
        config_safe_json: dict[str, Any],
        secret_encrypted: str | None,
        enabled: bool,
        now: datetime,
    ) -> NotificationChannel: ...
    def list_channels(
        self, organization_id: str, limit: int, cursor: str | None
    ) -> Page[NotificationChannel]: ...
    def get_channel(self, organization_id: str, channel_id: str) -> NotificationChannel | None: ...
    def update_channel(
        self,
        organization_id: str,
        channel_id: str,
        *,
        expected_version: int,
        name: str,
        config_safe_json: dict[str, Any],
        secret_encrypted: str | None,
        enabled: bool,
        now: datetime,
    ) -> NotificationChannel | None: ...
    def delete_channel(self, organization_id: str, channel_id: str) -> bool: ...
    def list_enabled_channels(
        self, organization_id: str, limit: int, cursor: str | None
    ) -> Page[NotificationChannel]: ...
    def list_enabled_channels_by_type(
        self, channel_type: str, limit: int, cursor: str | None
    ) -> Page[NotificationChannel]: ...
    def record_channel_delivery_success(self, channel_id: str) -> None: ...
    def record_channel_delivery_failure(
        self, channel_id: str, now: datetime, *, threshold: int, cooldown_seconds: int
    ) -> bool: ...
    def ensure_delivery(
        self, incident_id: str, channel_id: str, event_type: str, now: datetime
    ) -> bool: ...
    def list_deliveries(self, organization_id: str, limit: int) -> list[NotificationDelivery]: ...
    def get_delivery_for_worker(self, delivery_id: str) -> NotificationDelivery | None: ...
    def get_delivery_for_organization(
        self, organization_id: str, delivery_id: str
    ) -> NotificationDelivery | None: ...
    def reset_failed_delivery_for_retry(
        self, organization_id: str, delivery_id: str
    ) -> NotificationDelivery | None: ...
    def get_delivery_context(
        self, delivery_id: str
    ) -> tuple[NotificationDelivery, Incident, NotificationChannel, DataAsset] | None: ...
    def mark_delivery_result(
        self,
        delivery_id: str,
        status: str,
        attempt_count: int,
        last_error: str | None,
        sent_at: datetime | None,
        now: datetime,
    ) -> None: ...

    # ---- Lineage ----
    def upsert_lineage_node(
        self,
        organization_id: str,
        namespace: str,
        name: str,
        node_type: str,
        asset_id: str | None,
        now: datetime,
    ) -> LineageNode: ...
    def upsert_lineage_edge(
        self,
        organization_id: str,
        upstream_node_id: str,
        downstream_node_id: str,
        run_id: str | None,
        observed_at: datetime,
        now: datetime,
    ) -> LineageEdge: ...
    def get_lineage_graph(
        self,
        organization_id: str,
        *,
        node_limit: int,
        edge_limit: int,
    ) -> tuple[list[LineageNode], list[LineageEdge], bool]: ...
    def get_lineage_node_for_asset(self, asset_id: str) -> LineageNode | None: ...

    # ---- Audit & outbox ----
    def add_audit_event(self, event: AuditEvent) -> None: ...
    def list_audit_events(
        self, organization_id: str, limit: int, cursor: str | None
    ) -> Page[AuditEvent]: ...
    def add_outbox_event(
        self,
        organization_id: str | None,
        event_type: str,
        aggregate_id: str,
        payload_json: dict[str, Any],
        now: datetime,
    ) -> OutboxEvent: ...
    def list_unpublished_outbox(self, limit: int) -> list[OutboxEvent]: ...
    def list_dead_lettered_outbox(
        self, organization_id: str, limit: int, cursor: str | None
    ) -> Page[OutboxEvent]: ...
    def get_dead_letter_for_organization(
        self, organization_id: str, event_id: str
    ) -> OutboxEvent | None: ...
    def replay_dead_lettered_outbox(
        self, organization_id: str, event_id: str
    ) -> OutboxEvent | None: ...
    def count_dead_lettered_outbox(self) -> int: ...
    def mark_outbox_published(self, event_id: str, now: datetime) -> None: ...
    def mark_outbox_attempt_failed(
        self, event_id: str, error: str, *, max_attempts: int, now: datetime
    ) -> bool: ...

    # ---- Overview / statistics ----
    def count_assets_by_health(self, organization_id: str) -> dict[str, int]: ...
    def count_incidents_by_state_and_severity(self, organization_id: str) -> dict[str, Any]: ...
    def check_outcomes_timeline(self, organization_id: str, days: int) -> list[dict[str, Any]]: ...
    def list_stale_assets(
        self, organization_id: str, older_than: datetime, limit: int
    ) -> list[DataAsset]: ...
    def count_sources(self, organization_id: str) -> int: ...
    def count_contracts(self, organization_id: str, status: str | None = None) -> int: ...
    def list_checks_due_summary(self, organization_id: str) -> dict[str, int]: ...


@runtime_checkable
class ConnectorProvider(Protocol):
    """Opens a connector for a registered data source (decrypting secrets internally)."""

    def open(self, source: DataSource) -> DataConnector: ...


@runtime_checkable
class SecretCipher(Protocol):
    def encrypt(self, plaintext: str) -> str: ...
    def decrypt(self, token: str) -> str: ...
