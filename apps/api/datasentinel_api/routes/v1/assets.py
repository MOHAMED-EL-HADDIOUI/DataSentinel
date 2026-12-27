from __future__ import annotations

from datasentinel_application.assets import AssetService
from datasentinel_application.models import Principal
from fastapi import APIRouter, Depends, Request, status

from datasentinel_api.dependencies import asset_service, get_principal
from datasentinel_api.rate_limit import enforce_rate_limit
from datasentinel_api.schemas import (
    AssetOut,
    AssetProfileOut,
    AssetUpdate,
    BaselineOut,
    ItemsOut,
    PageOut,
    ProfileLatestOut,
    ProfileRunCreate,
    RunAcceptedOut,
    SchemaSnapshotOut,
)

router = APIRouter(prefix="/api/v1/assets", tags=["assets"])


@router.get("", response_model=PageOut[AssetOut])
def list_assets(
    q: str | None = None,
    health: str | None = None,
    source_id: str | None = None,
    asset_type: str | None = None,
    sort: str = "name",
    limit: int = 50,
    cursor: str | None = None,
    principal: Principal = Depends(get_principal),
    assets: AssetService = Depends(asset_service),
) -> PageOut[AssetOut]:
    page = assets.list(
        principal,
        q=q,
        health=health,
        source_id=source_id,
        asset_type=asset_type,
        sort=sort,
        limit=min(max(limit, 1), 200),
        cursor=cursor,
    )
    return PageOut[AssetOut](
        items=[AssetOut.model_validate(a) for a in page.items], next_cursor=page.next_cursor
    )


@router.get("/{asset_id}", response_model=AssetOut)
def get_asset(
    asset_id: str,
    principal: Principal = Depends(get_principal),
    assets: AssetService = Depends(asset_service),
) -> AssetOut:
    return AssetOut.model_validate(assets.get(principal, asset_id))


@router.patch("/{asset_id}", response_model=AssetOut)
def update_asset(
    asset_id: str,
    body: AssetUpdate,
    principal: Principal = Depends(get_principal),
    assets: AssetService = Depends(asset_service),
) -> AssetOut:
    updates = body.model_dump(exclude_unset=True)
    return AssetOut.model_validate(assets.update_metadata(principal, asset_id, updates))


@router.get("/{asset_id}/profile", response_model=ProfileLatestOut)
def latest_profile(
    asset_id: str,
    principal: Principal = Depends(get_principal),
    assets: AssetService = Depends(asset_service),
) -> ProfileLatestOut:
    profile = assets.latest_profile(principal, asset_id)
    return ProfileLatestOut(latest=AssetProfileOut.model_validate(profile) if profile else None)


@router.get("/{asset_id}/profiles", response_model=ItemsOut[AssetProfileOut])
def profile_history(
    asset_id: str,
    limit: int = 30,
    principal: Principal = Depends(get_principal),
    assets: AssetService = Depends(asset_service),
) -> ItemsOut[AssetProfileOut]:
    rows = assets.profile_history(principal, asset_id, limit)
    return ItemsOut[AssetProfileOut](items=[AssetProfileOut.model_validate(p) for p in rows])


@router.get("/{asset_id}/schema-history", response_model=ItemsOut[SchemaSnapshotOut])
def schema_history(
    asset_id: str,
    limit: int = 20,
    principal: Principal = Depends(get_principal),
    assets: AssetService = Depends(asset_service),
) -> ItemsOut[SchemaSnapshotOut]:
    rows = assets.schema_history(principal, asset_id, limit)
    return ItemsOut[SchemaSnapshotOut](items=[SchemaSnapshotOut.model_validate(s) for s in rows])


@router.get("/{asset_id}/baselines", response_model=ItemsOut[BaselineOut])
def baselines(
    asset_id: str,
    principal: Principal = Depends(get_principal),
    assets: AssetService = Depends(asset_service),
) -> ItemsOut[BaselineOut]:
    rows = assets.baselines(principal, asset_id)
    return ItemsOut[BaselineOut](items=[BaselineOut.model_validate(b) for b in rows])


@router.post(
    "/{asset_id}/profile-runs", response_model=RunAcceptedOut, status_code=status.HTTP_202_ACCEPTED
)
def start_profile_run(
    asset_id: str,
    body: ProfileRunCreate,
    request: Request,
    principal: Principal = Depends(get_principal),
    assets: AssetService = Depends(asset_service),
) -> RunAcceptedOut:
    enforce_rate_limit(request, f"profile-run:{principal.organization_id}", 30, 60)
    svc = assets
    run = svc.start_profile_run(principal, asset_id, body.model_dump())
    return RunAcceptedOut(run_id=run.id, status=run.status, status_url=f"/api/v1/runs/{run.id}")
