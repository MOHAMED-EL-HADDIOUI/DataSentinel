"""Versioned YAML/JSON data contracts.

The contract parser is strict: unknown rule types, unsupported options, invalid
field types, invalid severities and duplicate check IDs are rejected with
field/line-level errors. Invalid contracts are never silently accepted.
"""

from datasentinel_contracts.models import (
    BaselineSpec,
    CheckSpec,
    ContractAsset,
    ContractSchedule,
    ContractSpec,
    RuleType,
    ScheduleMode,
    parse_duration_seconds,
)
from datasentinel_contracts.parser import (
    ContractIssue,
    ContractValidationError,
    dump_contract_json,
    dump_contract_yaml,
    parse_contract_json,
    parse_contract_spec,
    parse_contract_yaml,
)

__all__ = [
    "BaselineSpec",
    "CheckSpec",
    "ContractAsset",
    "ContractIssue",
    "ContractSchedule",
    "ContractSpec",
    "ContractValidationError",
    "RuleType",
    "ScheduleMode",
    "dump_contract_json",
    "dump_contract_yaml",
    "parse_contract_json",
    "parse_contract_spec",
    "parse_contract_yaml",
    "parse_duration_seconds",
]
