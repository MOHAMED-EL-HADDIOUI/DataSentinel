from __future__ import annotations

import os
import shutil
import tempfile
import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from datasentinel_application.security import FernetSecretCipher
from datasentinel_application.settings import Settings
from datasentinel_connectors_factory import DefaultConnectorProvider
from datasentinel_persistence import create_engine_from_settings, create_session_factory
from datasentinel_persistence.models import Base
from fastapi.testclient import TestClient

from datasentinel_api.main import create_app
from tests.integration.helpers import ApiClient, WorkerHarness

ROOT = Path(__file__).resolve().parents[2]
SAMPLE_DIR = ROOT / "examples" / "sample-data"
TEST_DB_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://datasentinel:datasentinel@localhost:5432/datasentinel_test",
)
TEST_FERNET_KEY = Fernet.generate_key().decode()


def _psycopg_conninfo(url: str) -> tuple[str, str]:
    """Return (admin conninfo for the postgres db, target db name) from a SQLAlchemy URL."""
    raw = url.replace("postgresql+psycopg://", "postgresql://")
    base, _, dbname = raw.rpartition("/")
    return f"{base}/postgres", dbname


def _ensure_test_database() -> None:
    admin_dsn, dbname = _psycopg_conninfo(TEST_DB_URL)
    try:
        admin = psycopg.connect(admin_dsn, autocommit=True, connect_timeout=3)
    except psycopg.Error as exc:  # pragma: no cover - infra dependent
        pytest.skip(
            f"PostgreSQL test infrastructure is not available: {exc}", allow_module_level=True
        )
    exists = admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", [dbname]).fetchone()
    if not exists:
        from psycopg import sql

        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
    admin.close()
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = TEST_DB_URL
    try:
        cfg = Config(str(ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(ROOT / "migrations"))
        command.upgrade(cfg, "head")
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous


@pytest.fixture(scope="session")
def files_root() -> Iterator[Path]:
    root = Path(tempfile.mkdtemp(prefix="datasentinel-test-files-"))
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="session")
def db_ready() -> None:
    _ensure_test_database()


@pytest.fixture(scope="session")
def test_settings(db_ready: None, files_root: Path) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        log_level="WARNING",
        database_url=TEST_DB_URL,
        session_secret="test-session-secret-that-is-long-enough",
        encryption_key=TEST_FERNET_KEY,
        allow_private_source_hosts=True,
        allowed_file_roots=[str(SAMPLE_DIR), str(files_root), "/tmp/datasentinel"],
        session_ttl_hours=24,
        run_max_attempts=3,
        run_stuck_after_seconds=60,
        public_base_url="http://testserver",
    )


@pytest.fixture()
def clean_db(test_settings: Settings) -> Iterator[None]:
    engine = create_engine_from_settings(test_settings)
    tables = ", ".join(f'"{t.name}"' for t in reversed(Base.metadata.sorted_tables))
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE")
        yield
    finally:
        engine.dispose()


@pytest.fixture()
def app(test_settings: Settings, clean_db: None):
    application = create_app(test_settings)
    yield application
    application.state.engine.dispose()


@pytest.fixture()
def tc(app) -> Iterator[TestClient]:
    with TestClient(app) as client:
        yield client


@pytest.fixture()
def api(tc: TestClient) -> ApiClient:
    return ApiClient(tc)


@pytest.fixture()
def owner(api: ApiClient) -> ApiClient:
    api.bootstrap()
    return api


@pytest.fixture()
def worker(test_settings: Settings) -> WorkerHarness:
    engine = create_engine_from_settings(test_settings)
    session_factory = create_session_factory(engine)
    cipher = FernetSecretCipher(test_settings.fernet_key())
    provider = DefaultConnectorProvider(cipher, test_settings)
    harness = WorkerHarness(test_settings, session_factory, provider, cipher)
    harness.engine = engine  # type: ignore[attr-defined]
    yield harness
    engine.dispose()


def unique(prefix: str = "s") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def register_file_source(
    api: ApiClient, name: str = "files", source_type: str = "csv", path: str | None = None
) -> dict:
    resp = api.post(
        "/api/v1/data-sources",
        json={"name": name, "type": source_type, "config_safe": {"path": path or str(SAMPLE_DIR)}},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def discover_and_run(api: ApiClient, worker: WorkerHarness, source_id: str) -> str:
    resp = api.post(f"/api/v1/data-sources/{source_id}/discover")
    assert resp.status_code == 202, resp.text
    run_id = resp.json()["run_id"]
    worker.drain()
    detail = api.get(f"/api/v1/runs/{run_id}")
    assert detail.status_code == 200
    return run_id
