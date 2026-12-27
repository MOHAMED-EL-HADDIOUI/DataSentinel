"""mysql source type

Revision ID: a4c8b2e9f1d3
Revises: d9a1e6c4f2b7
Create Date: 2026-12-24 04:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "a4c8b2e9f1d3"
down_revision: str | None = "d9a1e6c4f2b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WITH_MYSQL = "type IN ('postgres', 'mysql', 'csv', 'parquet', 'jsonl', 'duckdb', 'sqlite', 's3')"
WITHOUT_MYSQL = "type IN ('postgres', 'csv', 'parquet', 'jsonl', 'duckdb', 'sqlite', 's3')"


def upgrade() -> None:
    op.drop_constraint("ck_data_sources_type", "data_sources", type_="check")
    op.create_check_constraint("ck_data_sources_type", "data_sources", WITH_MYSQL)


def downgrade() -> None:
    # Dropping mysql from the CHECK constraint cannot succeed while mysql rows exist;
    # fail before altering the schema so the transaction rolls back with a clear message.
    existing = (
        op.get_bind()
        .execute(sa.text("SELECT COUNT(*) FROM data_sources WHERE type = 'mysql'"))
        .scalar_one()
    )
    if existing:
        raise RuntimeError(
            "Cannot downgrade a4c8b2e9f1d3 while MySQL data sources exist; "
            "remove or migrate them first."
        )
    op.drop_constraint("ck_data_sources_type", "data_sources", type_="check")
    op.create_check_constraint("ck_data_sources_type", "data_sources", WITHOUT_MYSQL)
