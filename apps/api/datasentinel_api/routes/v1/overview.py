from __future__ import annotations

from typing import Any

from datasentinel_application.models import Principal
from datasentinel_application.overview import OverviewService
from fastapi import APIRouter, Depends

from datasentinel_api.dependencies import get_principal, overview_service
from datasentinel_api.schemas import RunOut

router = APIRouter(prefix="/api/v1", tags=["overview"])


@router.get("/overview")
def get_overview(
    principal: Principal = Depends(get_principal),
    overview: OverviewService = Depends(overview_service),
) -> dict[str, Any]:
    data = overview.overview(principal)
    data["recent_runs"] = [
        RunOut.model_validate(r).model_dump(mode="json") for r in data["recent_runs"]
    ]
    return data
