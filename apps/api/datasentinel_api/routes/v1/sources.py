from __future__ import annotations

from datasentinel_application.models import Principal
from datasentinel_application.sources import SourceService
from fastapi import APIRouter, Depends, Request, status

from datasentinel_api.dependencies import get_principal, source_service
from datasentinel_api.rate_limit import enforce_rate_limit
from datasentinel_api.schemas import (
    ConnectionTestOut,
    DataSourceCreate,
    DataSourceOut,
    DataSourceUpdate,
    PageOut,
    RunAcceptedOut,
)

router = APIRouter(prefix="/api/v1/data-sources", tags=["sources"])


@router.get("", response_model=PageOut[DataSourceOut])
def list_sources(
    limit: int = 50,
    cursor: str | None = None,
    principal: Principal = Depends(get_principal),
    sources: SourceService = Depends(source_service),
) -> PageOut[DataSourceOut]:
    page = sources.list(principal, min(max(limit, 1), 200), cursor)
    return PageOut[DataSourceOut](
        items=[DataSourceOut.model_validate(s) for s in page.items], next_cursor=page.next_cursor
    )


@router.post("", response_model=DataSourceOut, status_code=status.HTTP_201_CREATED)
def create_source(
    body: DataSourceCreate,
    principal: Principal = Depends(get_principal),
    sources: SourceService = Depends(source_service),
) -> DataSourceOut:
    source = sources.register(principal, body.name, body.type, body.config_safe, body.secret)
    return DataSourceOut.model_validate(source)


@router.get("/{source_id}", response_model=DataSourceOut)
def get_source(
    source_id: str,
    principal: Principal = Depends(get_principal),
    sources: SourceService = Depends(source_service),
) -> DataSourceOut:
    return DataSourceOut.model_validate(sources.get(principal, source_id))


@router.patch("/{source_id}", response_model=DataSourceOut)
def update_source(
    source_id: str,
    body: DataSourceUpdate,
    principal: Principal = Depends(get_principal),
    sources: SourceService = Depends(source_service),
) -> DataSourceOut:
    updated = sources.update(
        principal,
        source_id,
        expected_version=body.expected_version,
        name=body.name,
        config_safe=body.config_safe,
        secret=body.secret,
    )
    return DataSourceOut.model_validate(updated)


@router.post("/{source_id}/test", response_model=ConnectionTestOut)
def test_source(
    source_id: str,
    request: Request,
    principal: Principal = Depends(get_principal),
    sources: SourceService = Depends(source_service),
) -> ConnectionTestOut:
    enforce_rate_limit(request, f"source-test:{principal.organization_id}", 30, 60)
    result = sources.test(principal, source_id)
    return ConnectionTestOut.model_validate(result.model_dump(mode="json"))


@router.post(
    "/{source_id}/discover", response_model=RunAcceptedOut, status_code=status.HTTP_202_ACCEPTED
)
def discover_source(
    source_id: str,
    principal: Principal = Depends(get_principal),
    sources: SourceService = Depends(source_service),
) -> RunAcceptedOut:
    run = sources.request_discovery(principal, source_id)
    return RunAcceptedOut(run_id=run.id, status=run.status, status_url=f"/api/v1/runs/{run.id}")
