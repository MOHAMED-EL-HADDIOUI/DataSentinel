from __future__ import annotations

import json
import warnings
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = ROOT / "apps" / "web" / "lib" / "api" / "openapi.json"


def test_committed_openapi_snapshot_matches_api() -> None:
    """The TypeScript client is generated from this snapshot; drift must fail CI."""
    warnings.filterwarnings("ignore")
    from datasentinel_application.settings import Settings

    from datasentinel_api.main import create_app

    app = create_app(Settings(_env_file=None, app_env="test"))
    try:
        current = app.openapi()
    finally:
        app.state.engine.dispose()
    assert SNAPSHOT.is_file(), "Run scripts/export_openapi.py and `pnpm --filter web generate:api`"
    committed = json.loads(SNAPSHOT.read_text())
    assert current == committed, (
        "OpenAPI schema drifted from apps/web/lib/api/openapi.json. "
        "Run `uv run python scripts/export_openapi.py && pnpm --filter web generate:api`."
    )


def test_openapi_contains_required_contract_paths() -> None:
    committed = json.loads(SNAPSHOT.read_text())
    paths = committed["paths"]
    required = {
        "/health/live": "get",
        "/health/ready": "get",
        "/system/metrics": "get",
        "/api/v1/auth/bootstrap": "post",
        "/api/v1/auth/login": "post",
        "/api/v1/auth/logout": "post",
        "/api/v1/organizations": "post",
        "/api/v1/data-sources": "get",
        "/api/v1/data-sources/{source_id}/test": "post",
        "/api/v1/data-sources/{source_id}/discover": "post",
        "/api/v1/assets": "get",
        "/api/v1/assets/{asset_id}/profile": "get",
        "/api/v1/assets/{asset_id}/profile-runs": "post",
        "/api/v1/contracts": "get",
        "/api/v1/contracts/{contract_id}/validate": "post",
        "/api/v1/contracts/{contract_id}/runs": "post",
        "/api/v1/runs": "get",
        "/api/v1/runs/{run_id}/results": "get",
        "/api/v1/runs/{run_id}/cancel": "post",
        "/api/v1/incidents": "get",
        "/api/v1/incidents/{incident_id}/acknowledge": "post",
        "/api/v1/incidents/{incident_id}/resolve": "post",
        "/api/v1/lineage/{asset_id}": "get",
        "/api/v1/integrations/openlineage/events": "post",
        "/api/v1/webhooks/test": "post",
    }
    for path, method in required.items():
        assert path in paths, f"Missing OpenAPI path {path}"
        assert method in paths[path], f"Missing {method.upper()} {path}"
    # Error envelope fields are documented on at least one 4xx response? At minimum schemas exist.
    schemas = committed["components"]["schemas"]
    assert {"ContractOut", "RunOut", "IncidentOut", "AssetOut", "ValidationReportOut"} <= set(
        schemas
    )
