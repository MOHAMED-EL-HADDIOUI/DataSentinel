from __future__ import annotations

from datasentinel_application.contracts import ContractService
from datasentinel_application.models import Principal
from datasentinel_application.runs import RunService
from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from datasentinel_api.dependencies import contract_service, get_principal, run_service
from datasentinel_api.schemas import (
    ContractCreate,
    ContractDraft,
    ContractOut,
    ContractStatusUpdate,
    ContractUpdate,
    ContractVersionOut,
    PageOut,
    RunAcceptedOut,
    ValidationReportOut,
)

router = APIRouter(prefix="/api/v1/contracts", tags=["contracts"])


@router.post("/validate", response_model=ValidationReportOut)
def validate_draft(
    body: ContractDraft,
    principal: Principal = Depends(get_principal),
    contracts: ContractService = Depends(contract_service),
) -> ValidationReportOut:
    text, fmt = body.text_and_format()
    report = contracts.validate_draft(principal, text, fmt)
    return ValidationReportOut.model_validate(report)


@router.get("", response_model=PageOut[ContractOut])
def list_contracts(
    asset_id: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = 50,
    cursor: str | None = None,
    principal: Principal = Depends(get_principal),
    contracts: ContractService = Depends(contract_service),
) -> PageOut[ContractOut]:
    page = contracts.list(
        principal,
        asset_id=asset_id,
        status=status_filter,
        limit=min(max(limit, 1), 200),
        cursor=cursor,
    )
    return PageOut[ContractOut](
        items=[ContractOut.model_validate(c) for c in page.items], next_cursor=page.next_cursor
    )


@router.post("", response_model=ContractOut, status_code=status.HTTP_201_CREATED)
def create_contract(
    body: ContractCreate,
    principal: Principal = Depends(get_principal),
    contracts: ContractService = Depends(contract_service),
) -> ContractOut:
    text, fmt = body.text_and_format()
    contract = contracts.create(principal, body.asset_id, body.name, text, fmt)
    return ContractOut.model_validate(contract)


@router.get("/{contract_id}", response_model=ContractOut)
def get_contract(
    contract_id: str,
    principal: Principal = Depends(get_principal),
    contracts: ContractService = Depends(contract_service),
) -> ContractOut:
    return ContractOut.model_validate(contracts.get(principal, contract_id))


@router.put("/{contract_id}", response_model=ContractOut)
def update_contract(
    contract_id: str,
    body: ContractUpdate,
    principal: Principal = Depends(get_principal),
    contracts: ContractService = Depends(contract_service),
) -> ContractOut:
    text, fmt = body.text_and_format()
    updated = contracts.update(principal, contract_id, text, fmt, name=body.name)
    return ContractOut.model_validate(updated)


@router.get("/{contract_id}/versions", response_model=PageOut[ContractVersionOut])
def list_versions(
    contract_id: str,
    limit: int = 50,
    cursor: str | None = None,
    principal: Principal = Depends(get_principal),
    contracts: ContractService = Depends(contract_service),
) -> PageOut[ContractVersionOut]:
    page = contracts.versions(principal, contract_id, min(max(limit, 1), 200), cursor)
    return PageOut[ContractVersionOut](
        items=[ContractVersionOut.model_validate(v) for v in page.items],
        next_cursor=page.next_cursor,
    )


@router.post("/{contract_id}/validate", response_model=ValidationReportOut)
def validate_for_contract(
    contract_id: str,
    body: ContractDraft,
    principal: Principal = Depends(get_principal),
    contracts: ContractService = Depends(contract_service),
) -> ValidationReportOut:
    text, fmt = body.text_and_format()
    report = contracts.validate_for_contract(principal, contract_id, text, fmt)
    return ValidationReportOut.model_validate(report)


@router.post("/{contract_id}/status", response_model=ContractOut)
def set_contract_status(
    contract_id: str,
    body: ContractStatusUpdate,
    principal: Principal = Depends(get_principal),
    contracts: ContractService = Depends(contract_service),
) -> ContractOut:
    updated = contracts.set_status(principal, contract_id, body.status)
    return ContractOut.model_validate(updated)


@router.post(
    "/{contract_id}/runs", response_model=RunAcceptedOut, status_code=status.HTTP_202_ACCEPTED
)
def start_contract_run(
    contract_id: str,
    response: Response,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    principal: Principal = Depends(get_principal),
    runs: RunService = Depends(run_service),
) -> RunAcceptedOut:
    run, created = runs.create_validation_run(
        principal, contract_id, idempotency_key=idempotency_key
    )
    if not created:
        response.headers["Idempotent-Replayed"] = "true"
    return RunAcceptedOut(
        run_id=run.id,
        status=run.status,
        status_url=f"/api/v1/runs/{run.id}",
        idempotent_replay=not created,
    )
