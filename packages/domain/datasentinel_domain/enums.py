from __future__ import annotations

from enum import Enum


class Role(str, Enum):
    OWNER = "OWNER"
    ADMIN = "ADMIN"
    DATA_ENGINEER = "DATA_ENGINEER"
    ANALYST = "ANALYST"
    VIEWER = "VIEWER"


class Permission(str, Enum):
    ORGANIZATION_READ = "organization:read"
    ORGANIZATION_WRITE = "organization:write"
    MEMBERS_READ = "members:read"
    MEMBERS_WRITE = "members:write"
    APIKEYS_READ = "apikeys:read"
    APIKEYS_WRITE = "apikeys:write"
    SOURCES_READ = "sources:read"
    SOURCES_WRITE = "sources:write"
    ASSETS_READ = "assets:read"
    ASSETS_WRITE = "assets:write"
    PROFILE_RUN = "profile:run"
    CONTRACTS_READ = "contracts:read"
    CONTRACTS_WRITE = "contracts:write"
    RUNS_READ = "runs:read"
    RUNS_CREATE = "runs:create"
    RUNS_CANCEL = "runs:cancel"
    INCIDENTS_READ = "incidents:read"
    INCIDENTS_WRITE = "incidents:write"
    LINEAGE_READ = "lineage:read"
    LINEAGE_WRITE = "lineage:write"
    NOTIFICATIONS_READ = "notifications:read"
    NOTIFICATIONS_WRITE = "notifications:write"
    AUDIT_READ = "audit:read"


_READ_ONLY: frozenset[Permission] = frozenset(
    {
        Permission.ORGANIZATION_READ,
        Permission.MEMBERS_READ,
        Permission.SOURCES_READ,
        Permission.ASSETS_READ,
        Permission.CONTRACTS_READ,
        Permission.RUNS_READ,
        Permission.INCIDENTS_READ,
        Permission.LINEAGE_READ,
        Permission.NOTIFICATIONS_READ,
    }
)

_DATA_ENGINEER: frozenset[Permission] = _READ_ONLY | frozenset(
    {
        Permission.APIKEYS_READ,
        Permission.APIKEYS_WRITE,
        Permission.SOURCES_WRITE,
        Permission.ASSETS_WRITE,
        Permission.PROFILE_RUN,
        Permission.CONTRACTS_WRITE,
        Permission.RUNS_CREATE,
        Permission.RUNS_CANCEL,
        Permission.INCIDENTS_WRITE,
        Permission.LINEAGE_WRITE,
        Permission.NOTIFICATIONS_WRITE,
    }
)

_ANALYST: frozenset[Permission] = _READ_ONLY | frozenset(
    {
        Permission.PROFILE_RUN,
        Permission.RUNS_CREATE,
        Permission.RUNS_CANCEL,
        Permission.INCIDENTS_WRITE,
    }
)

_ADMIN: frozenset[Permission] = frozenset(Permission) - frozenset({Permission.ORGANIZATION_WRITE})

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.OWNER: frozenset(Permission),
    Role.ADMIN: _ADMIN,
    Role.DATA_ENGINEER: _DATA_ENGINEER,
    Role.ANALYST: _ANALYST,
    Role.VIEWER: _READ_ONLY,
}


def role_has_permission(role: Role, permission: Permission) -> bool:
    """Server-side RBAC decision. Never rely on the UI hiding controls."""
    return permission in ROLE_PERMISSIONS.get(role, frozenset())


class Severity(str, Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class HealthStatus(str, Enum):
    HEALTHY = "HEALTHY"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"
    UNKNOWN = "UNKNOWN"


class RunKind(str, Enum):
    DISCOVERY = "DISCOVERY"
    PROFILE = "PROFILE"
    VALIDATION = "VALIDATION"


class RunStatus(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    TIMED_OUT = "TIMED_OUT"


TERMINAL_RUN_STATUSES: frozenset[RunStatus] = frozenset(
    {
        RunStatus.SUCCEEDED,
        RunStatus.FAILED,
        RunStatus.CANCELLED,
        RunStatus.TIMED_OUT,
    }
)


class RunTrigger(str, Enum):
    MANUAL = "MANUAL"
    SCHEDULE = "SCHEDULE"
    API = "API"
    CLI = "CLI"
    SYSTEM = "SYSTEM"


class CheckStatus(str, Enum):
    PASSED = "PASSED"
    FAILED = "FAILED"
    ERROR = "ERROR"
    SKIPPED = "SKIPPED"


class IncidentState(str, Enum):
    OPEN = "OPEN"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    RESOLVED = "RESOLVED"


class IncidentEventType(str, Enum):
    OPENED = "OPENED"
    RECURRED = "RECURRED"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    RESOLVED = "RESOLVED"
    AUTO_RESOLVED = "AUTO_RESOLVED"


class ContractStatus(str, Enum):
    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"


class SourceStatus(str, Enum):
    UNTESTED = "UNTESTED"
    OK = "OK"
    ERROR = "ERROR"


class SourceType(str, Enum):
    POSTGRES = "postgres"
    MYSQL = "mysql"
    CSV = "csv"
    PARQUET = "parquet"
    JSONL = "jsonl"
    DUCKDB = "duckdb"
    SQLITE = "sqlite"
    S3 = "s3"


class NotificationChannelType(str, Enum):
    WEBHOOK = "WEBHOOK"
    EMAIL = "EMAIL"
    SLACK = "SLACK"
    TEAMS = "TEAMS"
    PAGERDUTY = "PAGERDUTY"


class DeliveryStatus(str, Enum):
    PENDING = "PENDING"
    SENT = "SENT"
    FAILED = "FAILED"


class LineageNodeType(str, Enum):
    DATASET = "DATASET"
    JOB = "JOB"
