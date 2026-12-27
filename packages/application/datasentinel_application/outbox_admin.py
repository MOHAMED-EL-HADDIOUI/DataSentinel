"""Operations use cases for inspecting and replaying dead-lettered outbox events."""

from __future__ import annotations

from datetime import UTC, datetime

from datasentinel_domain.enums import Permission
from datasentinel_domain.errors import ConflictError, NotFoundError

from datasentinel_application.access import require_permission
from datasentinel_application.audit import audit
from datasentinel_application.models import OutboxEvent, Page, Principal
from datasentinel_application.ports import Repository
from datasentinel_application.transactions import transactional_service


def _now() -> datetime:
    return datetime.now(UTC)


@transactional_service
class OutboxAdminService:
    def __init__(self, repo: Repository) -> None:
        self.repo = repo

    def list_dead_letters(
        self, principal: Principal, limit: int = 50, cursor: str | None = None
    ) -> Page[OutboxEvent]:
        require_permission(principal, Permission.AUDIT_READ)
        return self.repo.list_dead_lettered_outbox(
            principal.organization_id, min(max(limit, 1), 200), cursor
        )

    def replay_dead_letter(self, principal: Principal, event_id: str) -> OutboxEvent:
        require_permission(principal, Permission.AUDIT_READ)
        existing = self.repo.get_dead_letter_for_organization(principal.organization_id, event_id)
        if existing is None:
            raise NotFoundError("Dead-letter outbox event not found")
        replayed = self.repo.replay_dead_lettered_outbox(principal.organization_id, event_id)
        if replayed is None:
            raise ConflictError("Outbox event is no longer dead-lettered; refresh and retry")
        audit(
            self.repo,
            principal.organization_id,
            principal.user_id,
            "outbox_event.replayed",
            "outbox_event",
            event_id,
            {
                "event_type": existing.event_type,
                "aggregate_id": existing.aggregate_id,
                "previous_attempts": existing.attempts,
            },
            now=_now(),
        )
        self.repo.commit()
        return replayed
