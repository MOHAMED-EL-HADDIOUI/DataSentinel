"""resilience observability and indexing

Revision ID: c7e1a4b2d9f0
Revises: b4d7e2f8a1c9
Create Date: 2026-12-22 20:00:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c7e1a4b2d9f0"
down_revision: str | None = "b4d7e2f8a1c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Notification channel optimistic concurrency + circuit breaker state.
    op.add_column(
        "notification_channels",
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "notification_channels",
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "notification_channels",
        sa.Column("circuit_open_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_notification_channels_org_created",
        "notification_channels",
        ["organization_id", "created_at", "id"],
        unique=False,
    )

    # Delivery tenant scope + created-order index.
    op.add_column(
        "notification_deliveries",
        sa.Column("organization_id", sa.String(length=36), nullable=True),
    )
    op.execute(
        "UPDATE notification_deliveries d SET organization_id = i.organization_id "
        "FROM incidents i WHERE i.id = d.incident_id"
    )
    op.alter_column("notification_deliveries", "organization_id", nullable=False)
    op.create_foreign_key(
        "fk_notification_deliveries_organization_id",
        "notification_deliveries",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_deliveries_org_created",
        "notification_deliveries",
        ["organization_id", "created_at", "id"],
        unique=False,
    )

    # Outbox dead-letter + trace context state and indexes.
    op.add_column(
        "outbox_events",
        sa.Column("dead_lettered_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "outbox_events",
        sa.Column("traceparent", sa.String(length=128), nullable=True),
    )
    op.drop_index("ix_outbox_unpublished", table_name="outbox_events")
    op.create_index(
        "ix_outbox_unpublished",
        "outbox_events",
        ["published_at", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_outbox_org_dead_lettered",
        "outbox_events",
        ["organization_id", "dead_lettered_at"],
        unique=False,
        postgresql_where=sa.text("dead_lettered_at IS NOT NULL"),
    )

    # Hot-path tenant list sorts.
    op.drop_index("ix_runs_org_created", table_name="runs")
    op.create_index(
        "ix_runs_org_created",
        "runs",
        ["organization_id", "created_at", "id"],
        unique=False,
    )
    op.drop_index("ix_audit_events_org_created", table_name="audit_events")
    op.create_index(
        "ix_audit_events_org_created",
        "audit_events",
        ["organization_id", "created_at", "id"],
        unique=False,
    )
    op.drop_index("ix_data_assets_org_health", table_name="data_assets")
    op.create_index(
        "ix_data_assets_org_health",
        "data_assets",
        ["organization_id", "health_status", "qualified_name", "id"],
        unique=False,
    )
    op.create_index(
        "ix_data_assets_org_name",
        "data_assets",
        ["organization_id", "qualified_name", "id"],
        unique=False,
    )
    op.execute(
        "CREATE INDEX ix_data_assets_org_discovered ON data_assets "
        "(organization_id, (COALESCE(last_discovered_at, created_at)), id)"
    )
    op.execute(
        "CREATE INDEX ix_data_assets_org_checked ON data_assets "
        "(organization_id, (COALESCE(last_successful_check_at, created_at)), id)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_data_assets_org_checked")
    op.execute("DROP INDEX IF EXISTS ix_data_assets_org_discovered")
    op.drop_index("ix_data_assets_org_name", table_name="data_assets")
    op.drop_index("ix_data_assets_org_health", table_name="data_assets")
    op.create_index(
        "ix_data_assets_org_health",
        "data_assets",
        ["organization_id", "health_status"],
        unique=False,
    )
    op.drop_index("ix_audit_events_org_created", table_name="audit_events")
    op.create_index(
        "ix_audit_events_org_created",
        "audit_events",
        ["organization_id", "created_at"],
        unique=False,
    )
    op.drop_index("ix_runs_org_created", table_name="runs")
    op.create_index(
        "ix_runs_org_created",
        "runs",
        ["organization_id", "created_at"],
        unique=False,
    )
    op.drop_index("ix_outbox_org_dead_lettered", table_name="outbox_events")
    op.drop_index("ix_outbox_unpublished", table_name="outbox_events")
    op.create_index(
        "ix_outbox_unpublished",
        "outbox_events",
        ["published_at", "created_at"],
        unique=False,
    )
    op.drop_column("outbox_events", "traceparent")
    op.drop_column("outbox_events", "dead_lettered_at")
    op.drop_index("ix_deliveries_org_created", table_name="notification_deliveries")
    op.drop_constraint(
        "fk_notification_deliveries_organization_id",
        "notification_deliveries",
        type_="foreignkey",
    )
    op.drop_column("notification_deliveries", "organization_id")
    op.drop_index("ix_notification_channels_org_created", table_name="notification_channels")
    op.drop_column("notification_channels", "circuit_open_until")
    op.drop_column("notification_channels", "consecutive_failures")
    op.drop_column("notification_channels", "version")
