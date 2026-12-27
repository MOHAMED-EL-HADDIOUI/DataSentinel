from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from datasentinel_domain.enums import (
    HealthStatus,
    IncidentEventType,
    IncidentState,
    Permission,
    Severity,
)
from datasentinel_domain.errors import ConflictError, NotFoundError, RuleError, StateTransitionError
from datasentinel_domain.incidents import health_from_severities
from datasentinel_domain.state_machines import can_transition_incident

from datasentinel_application.access import require_permission
from datasentinel_application.audit import audit
from datasentinel_application.models import (
    DataAsset,
    Incident,
    IncidentEvent,
    Page,
    Principal,
    Run,
)
from datasentinel_application.ports import Repository
from datasentinel_application.transactions import transactional_service


def _now() -> datetime:
    return datetime.now(UTC)


@transactional_service
class IncidentService:
    def __init__(self, repo: Repository) -> None:
        self.repo = repo

    def _get(self, principal: Principal, incident_id: str) -> Incident:
        incident = self.repo.get_incident(principal.organization_id, incident_id)
        if incident is None:
            raise NotFoundError("Incident not found")
        return incident

    def list(
        self,
        principal: Principal,
        *,
        state: str | None = None,
        severity: str | None = None,
        asset_id: str | None = None,
        q: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> Page[Incident]:
        require_permission(principal, Permission.INCIDENTS_READ)
        if state is not None:
            try:
                state = IncidentState(state.upper()).value
            except ValueError as exc:
                raise RuleError("Invalid incident state filter") from exc
        if severity is not None:
            try:
                severity = Severity(severity.upper()).value
            except ValueError as exc:
                raise RuleError("Invalid incident severity filter") from exc
        return self.repo.list_incidents(
            principal.organization_id,
            state=state,
            severity=severity,
            asset_id=asset_id,
            q=q,
            limit=limit,
            cursor=cursor,
        )

    def get(self, principal: Principal, incident_id: str) -> Incident:
        require_permission(principal, Permission.INCIDENTS_READ)
        return self._get(principal, incident_id)

    def events(self, principal: Principal, incident_id: str) -> list[IncidentEvent]:
        require_permission(principal, Permission.INCIDENTS_READ)
        self._get(principal, incident_id)
        return self.repo.list_incident_events(incident_id)

    def detail(self, principal: Principal, incident_id: str) -> dict[str, Any]:
        require_permission(principal, Permission.INCIDENTS_READ)
        incident = self._get(principal, incident_id)
        events = self.repo.list_incident_events(incident_id)
        asset: DataAsset | None = self.repo.get_asset(principal.organization_id, incident.asset_id)
        current_run: Run | None = None
        if incident.current_run_id:
            current_run = self.repo.get_run(principal.organization_id, incident.current_run_id)
        return {
            "incident": incident,
            "events": events,
            "asset": asset,
            "current_run": current_run,
        }

    def acknowledge(
        self, principal: Principal, incident_id: str, note: str | None = None
    ) -> Incident:
        require_permission(principal, Permission.INCIDENTS_WRITE)
        incident = self._get(principal, incident_id)
        current = IncidentState(incident.state)
        if current != IncidentState.OPEN:
            raise ConflictError(
                f"Only OPEN incidents can be acknowledged (current state: {current.value})"
            )
        if not can_transition_incident(current, IncidentState.ACKNOWLEDGED):
            raise StateTransitionError("Illegal incident state transition")
        if note is not None and len(note) > 1000:
            raise RuleError("Note must be at most 1000 characters")
        now = _now()
        updated = self.repo.update_incident_state(
            incident.id,
            IncidentState.ACKNOWLEDGED.value,
            now,
            acknowledged_at=now,
            acknowledged_by=principal.user_id if principal.auth_type == "session" else None,
        )
        if updated is None:
            raise NotFoundError("Incident not found")
        self.repo.add_incident_event(
            IncidentEvent(
                id=str(uuid.uuid4()),
                incident_id=incident.id,
                event_type=IncidentEventType.ACKNOWLEDGED.value,
                actor_id=principal.user_id,
                payload_safe_json={"note": (note or "").strip()[:1000]},
                created_at=now,
            )
        )
        audit(
            self.repo,
            principal.organization_id,
            principal.user_id,
            "incident.acknowledged",
            "incident",
            incident.id,
            {"note": (note or "").strip()[:200]},
            now=now,
        )
        self.repo.commit()
        return self._get(principal, incident_id)

    def resolve(self, principal: Principal, incident_id: str, note: str) -> Incident:
        require_permission(principal, Permission.INCIDENTS_WRITE)
        incident = self._get(principal, incident_id)
        note = (note or "").strip()
        if not note:
            raise RuleError("A resolution note is required")
        if len(note) > 1000:
            raise RuleError("Resolution note must be at most 1000 characters")
        current = IncidentState(incident.state)
        if current == IncidentState.RESOLVED:
            raise ConflictError("Incident is already RESOLVED")
        if not can_transition_incident(current, IncidentState.RESOLVED):
            raise StateTransitionError("Illegal incident state transition")
        now = _now()
        updated = self.repo.update_incident_state(
            incident.id,
            IncidentState.RESOLVED.value,
            now,
            resolution_note=note,
            resolved_at=now,
        )
        if updated is None:
            raise NotFoundError("Incident not found")
        self.repo.add_incident_event(
            IncidentEvent(
                id=str(uuid.uuid4()),
                incident_id=incident.id,
                event_type=IncidentEventType.RESOLVED.value,
                actor_id=principal.user_id,
                payload_safe_json={"note": note},
                created_at=now,
            )
        )
        remaining = self.repo.list_unresolved_incidents_for_asset(incident.asset_id)
        if remaining:
            health = health_from_severities([Severity(i.severity) for i in remaining])
        else:
            health = HealthStatus.HEALTHY
        self.repo.update_asset_health(incident.asset_id, health.value, None, None, now)
        audit(
            self.repo,
            principal.organization_id,
            principal.user_id,
            "incident.resolved",
            "incident",
            incident.id,
            {"note": note[:200]},
            now=now,
        )
        self.repo.commit()
        return self._get(principal, incident_id)
