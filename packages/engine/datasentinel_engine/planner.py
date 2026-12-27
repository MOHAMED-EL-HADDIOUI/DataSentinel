from __future__ import annotations

from collections import Counter
from typing import Any

from datasentinel_connectors_base.models import CheckOutcome, CompiledCheck
from datasentinel_contracts.models import COMMON_FIELDS, RULE_FIELDS, CheckSpec, ContractSpec
from datasentinel_domain.enums import CheckStatus, Severity
from pydantic import BaseModel, Field


class PlannedCheck(BaseModel):
    check_id: str
    name: str
    rule_type: str
    severity: Severity
    enabled: bool
    owner: str | None = None
    description: str | None = None
    remediation: str | None = None
    timeout_seconds: float = 30.0
    compiled: CompiledCheck


class ExecutionPlan(BaseModel):
    contract_version: int
    asset_source: str
    asset_name: str
    checks: list[PlannedCheck] = Field(default_factory=list)


def compile_check(check: CheckSpec) -> CompiledCheck:
    """Compile a validated check specification to allowlisted rule parameters."""
    dumped = check.model_dump(mode="json", exclude_none=True)
    allowed = RULE_FIELDS[check.type]
    params: dict[str, Any] = {}
    for field in sorted(allowed):
        if field in dumped:
            params[field] = dumped[field]
    return CompiledCheck(
        check_key=check.id,
        rule_type=check.type.value,
        params=params,
        timeout_seconds=check.timeout_seconds,
    )


def compile_contract(spec: ContractSpec, *, contract_version: int = 1) -> ExecutionPlan:
    planned: list[PlannedCheck] = []
    for check in spec.checks:
        planned.append(
            PlannedCheck(
                check_id=check.id,
                name=check.label(),
                rule_type=check.type.value,
                severity=check.severity,
                enabled=check.enabled,
                owner=check.owner,
                description=check.description,
                remediation=check.remediation,
                timeout_seconds=check.timeout_seconds,
                compiled=compile_check(check),
            )
        )
    return ExecutionPlan(
        contract_version=contract_version,
        asset_source=spec.asset.source,
        asset_name=spec.asset.name,
        checks=planned,
    )


def summarize_outcomes(
    outcomes: list[tuple[PlannedCheck, CheckOutcome]],
) -> dict[str, Any]:
    """Build the run summary persisted on ``runs.summary_json``."""
    counts = Counter(outcome.status.value for _, outcome in outcomes)
    severity_counts: dict[str, int] = {}
    failed_checks: list[dict[str, Any]] = []
    for planned, outcome in outcomes:
        if outcome.status in {CheckStatus.FAILED, CheckStatus.ERROR}:
            severity_counts[planned.severity.value] = (
                severity_counts.get(planned.severity.value, 0) + 1
            )
            failed_checks.append(
                {
                    "check_id": planned.check_id,
                    "name": planned.name,
                    "rule_type": planned.rule_type,
                    "severity": planned.severity.value,
                    "status": outcome.status.value,
                    "message": outcome.message,
                }
            )
    return {
        "total": len(outcomes),
        "passed": counts.get(CheckStatus.PASSED.value, 0),
        "failed": counts.get(CheckStatus.FAILED.value, 0),
        "errors": counts.get(CheckStatus.ERROR.value, 0),
        "skipped": counts.get(CheckStatus.SKIPPED.value, 0),
        "severity_counts": severity_counts,
        "failed_checks": failed_checks,
    }


__all__ = [
    "COMMON_FIELDS",
    "ExecutionPlan",
    "PlannedCheck",
    "compile_check",
    "compile_contract",
    "summarize_outcomes",
]
