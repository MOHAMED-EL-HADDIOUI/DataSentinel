"""DataSentinel pure domain model.

This package intentionally depends only on the Python standard library. It must not
import FastAPI, SQLAlchemy, Celery, connectors or any vendor SDK.
"""

from datasentinel_domain.credentials import (
    generate_api_key,
    generate_session_token,
    hash_api_key,
    hash_password,
    hash_session_token,
    verify_password,
)
from datasentinel_domain.enums import (
    TERMINAL_RUN_STATUSES,
    CheckStatus,
    ContractStatus,
    DeliveryStatus,
    HealthStatus,
    IncidentEventType,
    IncidentState,
    LineageNodeType,
    NotificationChannelType,
    Permission,
    Role,
    RunKind,
    RunStatus,
    RunTrigger,
    Severity,
    SourceStatus,
    SourceType,
    role_has_permission,
)
from datasentinel_domain.errors import (
    ConflictError,
    DataSentinelError,
    NotFoundError,
    PermissionDeniedError,
    RuleError,
    StateTransitionError,
)
from datasentinel_domain.incidents import (
    SEVERITY_RANK,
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

__all__ = [
    "SEVERITY_RANK",
    "TERMINAL_RUN_STATUSES",
    "CheckStatus",
    "ConflictError",
    "ContractStatus",
    "DataSentinelError",
    "DeliveryStatus",
    "HealthStatus",
    "IncidentEventType",
    "IncidentState",
    "LineageNodeType",
    "NotFoundError",
    "NotificationChannelType",
    "Permission",
    "PermissionDeniedError",
    "Role",
    "RuleError",
    "RunKind",
    "RunStatus",
    "RunTrigger",
    "Severity",
    "SourceStatus",
    "SourceType",
    "StateTransitionError",
    "can_transition_incident",
    "can_transition_run",
    "check_status_to_health",
    "generate_api_key",
    "generate_session_token",
    "hash_api_key",
    "hash_password",
    "hash_session_token",
    "health_from_severities",
    "incident_fingerprint",
    "max_severity",
    "role_has_permission",
    "validate_run_transition",
    "verify_password",
]
