from __future__ import annotations

from datasentinel_application.models import Principal
from datasentinel_application.runs import RunService
from fastapi import APIRouter, Depends

from datasentinel_api.dependencies import get_principal, run_service
from datasentinel_api.schemas import CheckResultListOut, CheckResultOut, PageOut, RunOut

router = APIRouter(prefix="/api/v1/runs", tags=["runs"])


@router.get("", response_model=PageOut[RunOut])
def list_runs(
    kind: str | None = None,
    status: str | None = None,
    asset_id: str | None = None,
    contract_version_id: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
    principal: Principal = Depends(get_principal),
    runs: RunService = Depends(run_service),
) -> PageOut[RunOut]:
    page = runs.list(
        principal,
        kind=kind,
        status=status,
        asset_id=asset_id,
        contract_version_id=contract_version_id,
        limit=min(max(limit, 1), 200),
        cursor=cursor,
    )
    return PageOut[RunOut](
        items=[RunOut.model_validate(r) for r in page.items], next_cursor=page.next_cursor
    )


@router.get("/{run_id}", response_model=RunOut)
def get_run(
    run_id: str,
    principal: Principal = Depends(get_principal),
    runs: RunService = Depends(run_service),
) -> RunOut:
    return RunOut.model_validate(runs.get(principal, run_id))


@router.get("/{run_id}/results", response_model=CheckResultListOut)
def get_run_results(
    run_id: str,
    principal: Principal = Depends(get_principal),
    runs: RunService = Depends(run_service),
) -> CheckResultListOut:
    rows = runs.results(principal, run_id)
    return CheckResultListOut(items=[CheckResultOut.model_validate(r) for r in rows])


@router.post("/{run_id}/cancel", response_model=RunOut)
def cancel_run(
    run_id: str,
    principal: Principal = Depends(get_principal),
    runs: RunService = Depends(run_service),
) -> RunOut:
    return RunOut.model_validate(runs.cancel(principal, run_id))
