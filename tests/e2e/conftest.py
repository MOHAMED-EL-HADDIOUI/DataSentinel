"""End-to-end tests reuse the integration fixtures (real PostgreSQL + in-process worker)."""

from tests.integration.conftest import (  # noqa: F401
    api,
    app,
    clean_db,
    db_ready,
    discover_and_run,
    files_root,
    owner,
    register_file_source,
    tc,
    test_settings,
    worker,
)
