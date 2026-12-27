from __future__ import annotations

from datasentinel_application.models import Principal
from datasentinel_application.outbox_admin import OutboxAdminService
from fastapi import APIRouter, Depends

from datasentinel_api.dependencies import get_principal, outbox_admin_service
from datasentinel_api.schemas import (
    DeadLetterOut,
    DeadLetterReplayOut,
    PageOut,
)

router = APIRouter(prefix="/api/v1", tags=["operations"])


@router.get("/outbox/dead-letters", response_model=PageOut[DeadLetterOut])
def list_dead_letters(
    limit: int = 50,
    cursor: str | None = None,
    principal: Principal = Depends(get_principal),
    outbox: OutboxAdminService = Depends(outbox_admin_service),
) -> PageOut[DeadLetterOut]:
    page = outbox.list_dead_letters(principal, limit, cursor)
    return PageOut[DeadLetterOut](
        items=[DeadLetterOut.model_validate(event) for event in page.items],
        next_cursor=page.next_cursor,
    )


@router.post("/outbox/dead-letters/{event_id}/replay", response_model=DeadLetterReplayOut)
def replay_dead_letter(
    event_id: str,
    principal: Principal = Depends(get_principal),
    outbox: OutboxAdminService = Depends(outbox_admin_service),
) -> DeadLetterReplayOut:
    replayed = outbox.replay_dead_letter(principal, event_id)
    return DeadLetterReplayOut(id=replayed.id, replayed=True)
