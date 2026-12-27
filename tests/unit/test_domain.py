from __future__ import annotations

import uuid

import pytest
from datasentinel_domain.enums import (
    IncidentState,
    Permission,
    Role,
    RunStatus,
    Severity,
    role_has_permission,
)
from datasentinel_domain.errors import StateTransitionError
from datasentinel_domain.incidents import (
    check_status_to_health,
    health_from_severities,
    incident_fingerprint,
    max_severity,
)
from datasentinel_domain.state_machines import (
    can_transition_incident,
    can_transition_run,
    validate_run_transition,
)

pytestmark = pytest.mark.unit


def test_rbac_matrix_is_strict() -> None:
    # Viewer can read but never mutate anything.
    for perm in Permission:
        if perm in {Permission.APIKEYS_READ, Permission.AUDIT_READ}:
            assert not role_has_permission(Role.VIEWER, perm)
        elif perm.value.endswith(":read"):
            assert role_has_permission(Role.VIEWER, perm)
        else:
            assert not role_has_permission(Role.VIEWER, perm), perm
    # Analyst can run and acknowledge but cannot change sources/contracts.
    assert role_has_permission(Role.ANALYST, Permission.RUNS_CREATE)
    assert role_has_permission(Role.ANALYST, Permission.INCIDENTS_WRITE)
    assert not role_has_permission(Role.ANALYST, Permission.SOURCES_WRITE)
    assert not role_has_permission(Role.ANALYST, Permission.ASSETS_WRITE)
    assert not role_has_permission(Role.ANALYST, Permission.CONTRACTS_WRITE)
    # Data engineer can manage sources, assets & contracts but not members/API keys beyond read.
    assert role_has_permission(Role.DATA_ENGINEER, Permission.ASSETS_WRITE)
    assert role_has_permission(Role.DATA_ENGINEER, Permission.CONTRACTS_WRITE)
    assert role_has_permission(Role.DATA_ENGINEER, Permission.SOURCES_WRITE)
    assert not role_has_permission(Role.DATA_ENGINEER, Permission.MEMBERS_WRITE)
    assert role_has_permission(Role.DATA_ENGINEER, Permission.APIKEYS_WRITE)
    # Admin cannot change organization-level settings; owner can.
    assert not role_has_permission(Role.ADMIN, Permission.ORGANIZATION_WRITE)
    assert role_has_permission(Role.OWNER, Permission.ORGANIZATION_WRITE)
    for perm in Permission:
        assert role_has_permission(Role.OWNER, perm)


def test_run_state_transitions() -> None:
    assert can_transition_run(RunStatus.QUEUED, RunStatus.RUNNING)
    assert can_transition_run(RunStatus.QUEUED, RunStatus.CANCELLED)
    assert can_transition_run(RunStatus.RUNNING, RunStatus.SUCCEEDED)
    assert can_transition_run(RunStatus.RUNNING, RunStatus.QUEUED)  # requeue on transient failure
    assert can_transition_run(RunStatus.RUNNING, RunStatus.TIMED_OUT)
    for terminal in (
        RunStatus.SUCCEEDED,
        RunStatus.FAILED,
        RunStatus.CANCELLED,
        RunStatus.TIMED_OUT,
    ):
        for target in RunStatus:
            assert not can_transition_run(terminal, target)
    with pytest.raises(StateTransitionError):
        validate_run_transition(RunStatus.SUCCEEDED, RunStatus.RUNNING)
    validate_run_transition(RunStatus.QUEUED, RunStatus.RUNNING)


def test_incident_state_transitions() -> None:
    assert can_transition_incident(IncidentState.OPEN, IncidentState.ACKNOWLEDGED)
    assert can_transition_incident(IncidentState.OPEN, IncidentState.RESOLVED)
    assert can_transition_incident(IncidentState.ACKNOWLEDGED, IncidentState.RESOLVED)
    assert can_transition_incident(IncidentState.ACKNOWLEDGED, IncidentState.OPEN)
    assert not can_transition_incident(IncidentState.RESOLVED, IncidentState.OPEN)
    assert not can_transition_incident(IncidentState.RESOLVED, IncidentState.ACKNOWLEDGED)


def test_incident_fingerprint_is_stable_and_scoped() -> None:
    asset = str(uuid.uuid4())
    fp1 = incident_fingerprint(asset, "orders-id-not-null")
    fp2 = incident_fingerprint(asset, "orders-id-not-null")
    assert fp1 == fp2
    assert fp1 != incident_fingerprint(asset, "orders-id-unique")
    assert fp1 != incident_fingerprint(str(uuid.uuid4()), "orders-id-not-null")
    assert len(fp1) == 32


def test_health_helpers() -> None:
    assert health_from_severities([]) == health_from_severities([])
    assert health_from_severities([]).value == "HEALTHY"
    assert health_from_severities([Severity.INFO]).value == "WARNING"
    assert health_from_severities([Severity.WARNING, Severity.WARNING]).value == "WARNING"
    assert health_from_severities([Severity.ERROR]).value == "CRITICAL"
    assert health_from_severities([Severity.WARNING, Severity.CRITICAL]).value == "CRITICAL"
    assert max_severity([Severity.INFO, Severity.ERROR, Severity.WARNING]) == Severity.ERROR
    assert max_severity([]) is None
    assert check_status_to_health([], True).value == "WARNING"


def test_domain_has_no_framework_imports() -> None:
    """Boundary check: the domain package must not import FastAPI/SQLAlchemy/Celery/connectors."""
    import ast
    from pathlib import Path

    forbidden = (
        "fastapi",
        "sqlalchemy",
        "celery",
        "redis",
        "httpx",
        "pydantic",
        "duckdb",
        "psycopg",
    )
    root = Path(__file__).resolve().parents[2] / "packages" / "domain" / "datasentinel_domain"
    for path in root.glob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                assert not name.startswith(forbidden), f"{path.name} imports {name}"
