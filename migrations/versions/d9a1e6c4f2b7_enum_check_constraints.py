"""enum check constraints

Revision ID: d9a1e6c4f2b7
Revises: c7e1a4b2d9f0
Create Date: 2026-12-23 19:00:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "d9a1e6c4f2b7"
down_revision: str | None = "c7e1a4b2d9f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLES = "role IN ('OWNER', 'ADMIN', 'DATA_ENGINEER', 'ANALYST', 'VIEWER')"
SEVERITIES = "severity IN ('INFO', 'WARNING', 'ERROR', 'CRITICAL')"
CHECKS = (
    ("ck_users_status", "users", "status IN ('ACTIVE', 'DISABLED')"),
    ("ck_organization_members_role", "organization_members", ROLES),
    ("ck_invitations_role", "invitations", ROLES),
    ("ck_api_keys_role", "api_keys", ROLES),
    (
        "ck_data_sources_type",
        "data_sources",
        "type IN ('postgres', 'csv', 'parquet', 'jsonl', 'duckdb', 'sqlite', 's3')",
    ),
    ("ck_data_sources_status", "data_sources", "status IN ('UNTESTED', 'OK', 'ERROR')"),
    (
        "ck_data_assets_asset_type",
        "data_assets",
        "asset_type IN ('table', 'view', 'file')",
    ),
    (
        "ck_data_assets_health_status",
        "data_assets",
        "health_status IN ('HEALTHY', 'WARNING', 'CRITICAL', 'UNKNOWN')",
    ),
    ("ck_contracts_status", "contracts", "status IN ('ACTIVE', 'DISABLED')"),
    ("ck_checks_severity", "checks", SEVERITIES),
    ("ck_runs_kind", "runs", "kind IN ('DISCOVERY', 'PROFILE', 'VALIDATION')"),
    (
        "ck_runs_trigger_type",
        "runs",
        "trigger_type IN ('MANUAL', 'SCHEDULE', 'API', 'CLI', 'SYSTEM')",
    ),
    (
        "ck_runs_status",
        "runs",
        "status IN ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED', 'TIMED_OUT')",
    ),
    ("ck_check_results_severity", "check_results", SEVERITIES),
    (
        "ck_check_results_status",
        "check_results",
        "status IN ('PASSED', 'FAILED', 'ERROR', 'SKIPPED')",
    ),
    (
        "ck_asset_profiles_strategy",
        "asset_profiles",
        "strategy IN ('FULL', 'SAMPLE', 'INCREMENTAL')",
    ),
    ("ck_incidents_severity", "incidents", SEVERITIES),
    ("ck_incidents_state", "incidents", "state IN ('OPEN', 'ACKNOWLEDGED', 'RESOLVED')"),
    (
        "ck_incident_events_event_type",
        "incident_events",
        "event_type IN ('OPENED', 'RECURRED', 'ACKNOWLEDGED', 'RESOLVED', 'AUTO_RESOLVED')",
    ),
    (
        "ck_notification_channels_type",
        "notification_channels",
        "type IN ('WEBHOOK', 'EMAIL', 'SLACK', 'TEAMS', 'PAGERDUTY')",
    ),
    (
        "ck_notification_deliveries_status",
        "notification_deliveries",
        "status IN ('PENDING', 'SENT', 'FAILED')",
    ),
    ("ck_lineage_nodes_node_type", "lineage_nodes", "node_type IN ('DATASET', 'JOB')"),
)


def upgrade() -> None:
    for name, table, condition in CHECKS:
        op.create_check_constraint(name, table, condition)


def downgrade() -> None:
    for name, table, _condition in reversed(CHECKS):
        op.drop_constraint(name, table, type_="check")
