from __future__ import annotations

import os
import uuid
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql

from tests.integration.conftest import TEST_DB_URL as TEST_DATABASE_URL

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
HEAD = "a4c8b2e9f1d3"
PREVIOUS = "d9a1e6c4f2b7"


def test_mysql_migration_downgrade_guard_with_existing_source(db_ready: None) -> None:
    raw_test_url = TEST_DATABASE_URL.replace("postgresql+psycopg://", "postgresql://")
    raw_base, _, _ = raw_test_url.rpartition("/")
    scratch = f"ds_mysql_migration_{uuid.uuid4().hex[:8]}"
    scratch_raw = f"{raw_base}/{scratch}"
    scratch_sa = scratch_raw.replace("postgresql://", "postgresql+psycopg://", 1)
    admin = psycopg.connect(f"{raw_base}/postgres", autocommit=True, connect_timeout=3)
    admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(scratch)))
    previous_url = os.environ.get("DATABASE_URL")
    previous_migration_url = os.environ.get("MIGRATION_DATABASE_URL")
    os.environ["DATABASE_URL"] = scratch_sa
    os.environ.pop("MIGRATION_DATABASE_URL", None)
    try:
        cfg = Config(str(ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(ROOT / "migrations"))
        command.upgrade(cfg, "head")
        with psycopg.connect(scratch_raw, autocommit=True) as conn:
            conn.execute(
                "INSERT INTO organizations (id, name, slug, created_at) "
                "VALUES ('org-mysql-migration', 'Org', 'org-mysql-migration', now())"
            )
            conn.execute(
                "INSERT INTO data_sources "
                "(id, organization_id, name, type, config_safe_json, status, version, "
                "created_at, updated_at) VALUES "
                "('src-mysql-migration', 'org-mysql-migration', 'mysql-src', 'mysql', "
                "'{}'::jsonb, 'UNTESTED', 1, now(), now())"
            )
        with pytest.raises(RuntimeError, match="MySQL data sources exist"):
            command.downgrade(cfg, PREVIOUS)
        with psycopg.connect(scratch_raw, autocommit=True) as conn:
            version = conn.execute("SELECT version_num FROM alembic_version").fetchone()
            assert version is not None and version[0] == HEAD
            assert conn.execute(
                "SELECT COUNT(*) FROM data_sources WHERE type = 'mysql'"
            ).fetchone() == (1,)
            constraint = conn.execute(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = 'ck_data_sources_type'"
            ).fetchone()
            assert constraint is not None and "mysql" in constraint[0]
            conn.execute("DELETE FROM data_sources WHERE type = 'mysql'")
        command.downgrade(cfg, PREVIOUS)
        with psycopg.connect(scratch_raw, autocommit=True) as conn:
            version = conn.execute("SELECT version_num FROM alembic_version").fetchone()
            assert version is not None and version[0] == PREVIOUS
            constraint = conn.execute(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = 'ck_data_sources_type'"
            ).fetchone()
            assert constraint is not None and "mysql" not in constraint[0]
        command.upgrade(cfg, "head")
        with psycopg.connect(scratch_raw, autocommit=True) as conn:
            version = conn.execute("SELECT version_num FROM alembic_version").fetchone()
            assert version is not None and version[0] == HEAD
            constraint = conn.execute(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = 'ck_data_sources_type'"
            ).fetchone()
            assert constraint is not None and "mysql" in constraint[0]
    finally:
        if previous_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous_url
        if previous_migration_url is None:
            os.environ.pop("MIGRATION_DATABASE_URL", None)
        else:
            os.environ["MIGRATION_DATABASE_URL"] = previous_migration_url
        admin.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(scratch))
        )
        admin.close()
