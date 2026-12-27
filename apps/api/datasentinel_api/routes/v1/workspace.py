from __future__ import annotations

import json

from datasentinel_application.models import Principal
from datasentinel_application.workspace import WorkspaceService
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from datasentinel_api.dependencies import get_principal, workspace_service
from datasentinel_api.schemas import (
    WorkspaceOut,
    WorkspaceRenameRequest,
    WorkspaceRetentionUpdate,
)

router = APIRouter(prefix="/api/v1", tags=["workspace"])


@router.get("/workspace", response_model=WorkspaceOut)
def get_workspace(
    principal: Principal = Depends(get_principal),
    workspace: WorkspaceService = Depends(workspace_service),
) -> WorkspaceOut:
    return WorkspaceOut.model_validate(workspace.get_workspace(principal))


@router.patch("/workspace", response_model=WorkspaceOut)
def rename_workspace(
    body: WorkspaceRenameRequest,
    principal: Principal = Depends(get_principal),
    workspace: WorkspaceService = Depends(workspace_service),
) -> WorkspaceOut:
    return WorkspaceOut.model_validate(workspace.rename_workspace(principal, body.name))


@router.patch("/workspace/retention", response_model=WorkspaceOut)
def update_workspace_retention(
    body: WorkspaceRetentionUpdate,
    principal: Principal = Depends(get_principal),
    workspace: WorkspaceService = Depends(workspace_service),
) -> WorkspaceOut:
    updates = {key: getattr(body.retention, key) for key in body.retention.model_fields_set}
    return WorkspaceOut.model_validate(workspace.update_retention(principal, updates))


@router.get("/workspace/export")
def export_workspace(
    limit: int = Query(default=500, ge=1, le=5000),
    principal: Principal = Depends(get_principal),
    workspace: WorkspaceService = Depends(workspace_service),
) -> JSONResponse:
    data = workspace.export_workspace(principal, limit)
    body = json.dumps(data, separators=(",", ":"), sort_keys=True).encode()
    return JSONResponse(
        content=json.loads(body),
        headers={
            "Content-Disposition": 'attachment; filename="datasentinel-workspace-export.json"'
        },
    )
