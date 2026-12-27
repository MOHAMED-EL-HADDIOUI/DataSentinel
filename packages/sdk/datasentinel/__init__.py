"""DataSentinel Python SDK and CLI."""

from importlib.metadata import PackageNotFoundError, version

from datasentinel.client import DataSentinelClient
from datasentinel.contracts_helpers import (
    ContractCheckFailedError,
    run_contract_checks,
)
from datasentinel.errors import (
    APIConnectionError,
    APIError,
    DataSentinelError,
)
from datasentinel.models import (
    Asset,
    ChannelTestResult,
    CheckResult,
    Contract,
    ContractVersion,
    DeadLetterEvent,
    DeadLetterReplay,
    Incident,
    NotificationChannel,
    NotificationDelivery,
    Organization,
    Page,
    Run,
    RunAccepted,
    Source,
    User,
    ValidationReport,
)

try:
    __version__ = version("datasentinel-sdk")
except PackageNotFoundError:  # pragma: no cover - package is always installed in the workspace
    __version__ = "0.0.0"

__all__ = [
    "APIConnectionError",
    "APIError",
    "Asset",
    "ChannelTestResult",
    "CheckResult",
    "Contract",
    "ContractCheckFailedError",
    "ContractVersion",
    "DataSentinelClient",
    "DataSentinelError",
    "DeadLetterEvent",
    "DeadLetterReplay",
    "Incident",
    "NotificationChannel",
    "NotificationDelivery",
    "Organization",
    "Page",
    "Run",
    "RunAccepted",
    "Source",
    "User",
    "ValidationReport",
    "__version__",
    "run_contract_checks",
]
