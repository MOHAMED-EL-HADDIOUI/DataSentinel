from __future__ import annotations

from datasentinel_domain.enums import TERMINAL_RUN_STATUSES, IncidentState, RunStatus
from datasentinel_domain.errors import StateTransitionError
from datasentinel_domain.incidents import INCIDENT_TRANSITIONS

RUN_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    RunStatus.QUEUED: frozenset(
        {RunStatus.RUNNING, RunStatus.CANCELLED, RunStatus.FAILED, RunStatus.TIMED_OUT}
    ),
    RunStatus.RUNNING: frozenset(
        {
            RunStatus.QUEUED,  # requeue on transient failure / stuck-run recovery
            RunStatus.SUCCEEDED,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
            RunStatus.TIMED_OUT,
        }
    ),
    RunStatus.SUCCEEDED: frozenset(),
    RunStatus.FAILED: frozenset(),
    RunStatus.CANCELLED: frozenset(),
    RunStatus.TIMED_OUT: frozenset(),
}


def can_transition_run(current: RunStatus, target: RunStatus) -> bool:
    if current in TERMINAL_RUN_STATUSES:
        return False
    return target in RUN_TRANSITIONS[current]


def validate_run_transition(current: RunStatus, target: RunStatus) -> None:
    if not can_transition_run(current, target):
        raise StateTransitionError(f"Illegal run transition {current.value} -> {target.value}")


def can_transition_incident(current: IncidentState, target: IncidentState) -> bool:
    return target in INCIDENT_TRANSITIONS.get(current, frozenset())
