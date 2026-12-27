from __future__ import annotations

import hashlib

from datasentinel_domain.enums import (
    HealthStatus,
    IncidentEventType,
    IncidentState,
    Severity,
)

SEVERITY_RANK: dict[Severity, int] = {
    Severity.INFO: 1,
    Severity.WARNING: 2,
    Severity.ERROR: 3,
    Severity.CRITICAL: 4,
}


def max_severity(severities: list[Severity]) -> Severity | None:
    if not severities:
        return None
    return max(severities, key=lambda s: SEVERITY_RANK[s])


def incident_fingerprint(asset_id: str, check_key: str) -> str:
    """Stable deduplication key for an asset+check pair.

    One unresolved incident exists per fingerprint; recurrences update the
    existing incident rather than creating duplicates.
    """
    raw = f"{asset_id}:{check_key}".encode()
    return hashlib.sha256(raw).hexdigest()[:32]


def health_from_severities(severities: list[Severity]) -> HealthStatus:
    worst = max_severity(severities)
    if worst is None:
        return HealthStatus.HEALTHY
    if worst in (Severity.CRITICAL, Severity.ERROR):
        return HealthStatus.CRITICAL
    return HealthStatus.WARNING


def check_status_to_health(
    failed_severities: list[Severity], had_error: bool = False
) -> HealthStatus:
    """Compute asset health from currently open incident severities."""
    if had_error and not failed_severities:
        return HealthStatus.WARNING
    if not failed_severities:
        return HealthStatus.UNKNOWN if had_error else HealthStatus.HEALTHY
    return health_from_severities(failed_severities)


INCIDENT_TRANSITIONS: dict[IncidentState, frozenset[IncidentState]] = {
    IncidentState.OPEN: frozenset({IncidentState.ACKNOWLEDGED, IncidentState.RESOLVED}),
    IncidentState.ACKNOWLEDGED: frozenset({IncidentState.RESOLVED, IncidentState.OPEN}),
    IncidentState.RESOLVED: frozenset(),
}

INCIDENT_EVENT_FOR_TRANSITION: dict[tuple[IncidentState, IncidentState], IncidentEventType] = {
    (IncidentState.OPEN, IncidentState.ACKNOWLEDGED): IncidentEventType.ACKNOWLEDGED,
    (IncidentState.OPEN, IncidentState.RESOLVED): IncidentEventType.RESOLVED,
    (IncidentState.ACKNOWLEDGED, IncidentState.RESOLVED): IncidentEventType.RESOLVED,
    (IncidentState.ACKNOWLEDGED, IncidentState.OPEN): IncidentEventType.RECURRED,
}
