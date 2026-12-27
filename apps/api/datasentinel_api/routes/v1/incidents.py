from __future__ import annotations

from datasentinel_application.incidents import IncidentService
from datasentinel_application.models import Principal
from fastapi import APIRouter, Depends

from datasentinel_api.dependencies import get_principal, incident_service
from datasentinel_api.schemas import (
    IncidentAcknowledge,
    IncidentDetailOut,
    IncidentOut,
    IncidentResolve,
    PageOut,
)

router = APIRouter(prefix="/api/v1/incidents", tags=["incidents"])


@router.get("", response_model=PageOut[IncidentOut])
def list_incidents(
    state: str | None = None,
    severity: str | None = None,
    asset_id: str | None = None,
    q: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
    principal: Principal = Depends(get_principal),
    incidents: IncidentService = Depends(incident_service),
) -> PageOut[IncidentOut]:
    page = incidents.list(
        principal,
        state=state,
        severity=severity,
        asset_id=asset_id,
        q=q,
        limit=min(max(limit, 1), 200),
        cursor=cursor,
    )
    return PageOut[IncidentOut](
        items=[IncidentOut.model_validate(i) for i in page.items], next_cursor=page.next_cursor
    )


@router.get("/{incident_id}", response_model=IncidentDetailOut)
def get_incident(
    incident_id: str,
    principal: Principal = Depends(get_principal),
    incidents: IncidentService = Depends(incident_service),
) -> IncidentDetailOut:
    detail = incidents.detail(principal, incident_id)
    return IncidentDetailOut.model_validate(detail)


@router.post("/{incident_id}/acknowledge", response_model=IncidentOut)
def acknowledge_incident(
    incident_id: str,
    body: IncidentAcknowledge,
    principal: Principal = Depends(get_principal),
    incidents: IncidentService = Depends(incident_service),
) -> IncidentOut:
    updated = incidents.acknowledge(principal, incident_id, body.note)
    return IncidentOut.model_validate(updated)


@router.post("/{incident_id}/resolve", response_model=IncidentOut)
def resolve_incident(
    incident_id: str,
    body: IncidentResolve,
    principal: Principal = Depends(get_principal),
    incidents: IncidentService = Depends(incident_service),
) -> IncidentOut:
    updated = incidents.resolve(principal, incident_id, body.note)
    return IncidentOut.model_validate(updated)
