from __future__ import annotations

from typing import Any

from datasentinel_application.lineage import LineageService
from datasentinel_application.models import Principal
from fastapi import APIRouter, Body, Depends, Query, Request

from datasentinel_api.dependencies import get_principal, lineage_service
from datasentinel_api.rate_limit import enforce_rate_limit
from datasentinel_api.schemas import DbtIngestRequest

router = APIRouter(prefix="/api/v1", tags=["lineage"])


@router.get("/lineage")
def get_all_lineage(
    limit: int = Query(default=1000, ge=1, le=5000),
    principal: Principal = Depends(get_principal),
    lineage: LineageService = Depends(lineage_service),
) -> dict[str, Any]:
    return lineage.list_graph(principal, limit)


@router.get("/lineage/{asset_id}")
def get_asset_lineage(
    asset_id: str,
    limit: int = Query(default=1000, ge=1, le=5000),
    principal: Principal = Depends(get_principal),
    lineage: LineageService = Depends(lineage_service),
) -> dict[str, Any]:
    return lineage.get_lineage(principal, asset_id, limit)


@router.post("/integrations/openlineage/events")
def ingest_openlineage_event(
    request: Request,
    payload: dict[str, Any] = Body(...),
    principal: Principal = Depends(get_principal),
    lineage: LineageService = Depends(lineage_service),
) -> dict[str, Any]:
    enforce_rate_limit(request, f"openlineage:{principal.organization_id}", 600, 60)
    return lineage.ingest_openlineage(principal, payload)


@router.post("/integrations/dbt/artifacts")
def ingest_dbt_artifacts(
    body: DbtIngestRequest,
    request: Request,
    principal: Principal = Depends(get_principal),
    lineage: LineageService = Depends(lineage_service),
) -> dict[str, Any]:
    enforce_rate_limit(request, f"dbt:{principal.organization_id}", 60, 60)
    return lineage.ingest_dbt(principal, body.manifest, body.run_results)
