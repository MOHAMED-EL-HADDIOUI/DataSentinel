from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from datasentinel_application.models import AuditEvent
from datasentinel_application.ports import Repository


def audit(
    repo: Repository,
    organization_id: str,
    actor_id: str | None,
    action: str,
    target_type: str,
    target_id: str,
    metadata: dict[str, Any] | None = None,
    *,
    now: datetime | None = None,
) -> None:
    """Record a sensitive administrative action. Metadata must never contain secrets."""
    repo.add_audit_event(
        AuditEvent(
            id=str(uuid.uuid4()),
            organization_id=organization_id,
            actor_id=actor_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata_safe_json=metadata or {},
            created_at=now or datetime.now(UTC),
        )
    )
