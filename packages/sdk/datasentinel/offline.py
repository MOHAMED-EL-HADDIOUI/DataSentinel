from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from datasentinel_connectors_base.models import AssetRef, ExecutionOptions
from datasentinel_connectors_base.rule_sql import ANOMALY_METRIC_RULES, DRIFT_RULES
from datasentinel_contracts import ContractSpec, parse_contract_yaml
from datasentinel_domain.enums import CheckStatus, SourceType
from datasentinel_engine import compile_contract, summarize_outcomes


@dataclass
class OfflineCheckResult:
    check_key: str
    name: str
    rule_type: str
    severity: str
    status: str
    message: str | None
    observed: dict[str, Any]
    expected: dict[str, Any]
    duration_ms: int
    error_code: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "check_key": self.check_key,
            "name": self.name,
            "rule_type": self.rule_type,
            "severity": self.severity,
            "status": self.status,
            "message": self.message,
            "observed": self.observed,
            "expected": self.expected,
            "duration_ms": self.duration_ms,
            "error_code": self.error_code,
        }


def _open_local_connector(
    spec: ContractSpec, source_type: str, source_path: str
) -> tuple[Any, AssetRef]:
    from datasentinel_connectors_duckdb import DuckDBConnector
    from datasentinel_connectors_files import FilesConnector
    from datasentinel_connectors_sqlite import SQLiteConnector

    candidate = Path(source_path).expanduser().resolve()
    roots = [Path.cwd().resolve(), Path("/tmp/datasentinel"), candidate.parent]
    if source_type in {"csv", "parquet", "jsonl"}:
        connector = FilesConnector({"path": str(candidate)}, roots, source_type)
        qualified = candidate.name if candidate.is_file() else spec.asset.name
        return connector, AssetRef(qualified_name=qualified, asset_type="file")
    if source_type == SourceType.DUCKDB.value:
        connector = DuckDBConnector({"path": str(candidate)}, roots)
        return connector, AssetRef(qualified_name=spec.asset.name, asset_type="table")
    if source_type == SourceType.SQLITE.value:
        connector = SQLiteConnector({"path": str(candidate)}, roots)
        return connector, AssetRef(qualified_name=spec.asset.name, asset_type="table")
    raise ValueError(
        "Offline checks support csv, parquet, jsonl, duckdb and sqlite sources "
        f"(got '{source_type}')"
    )


def run_offline_checks(yaml_text: str, *, source_type: str, source_path: str) -> dict[str, Any]:
    """Execute a contract's deterministic checks locally without a DataSentinel server.

    Anomaly checks (which require persisted metric history) are reported as SKIPPED.
    """
    spec = parse_contract_yaml(yaml_text)
    plan = compile_contract(spec)
    connector, asset_ref = _open_local_connector(spec, source_type, source_path)
    results: list[OfflineCheckResult] = []
    outcomes_for_summary: list[tuple[Any, Any]] = []
    try:
        for planned in plan.checks:
            if not planned.enabled:
                continue
            if planned.rule_type in ANOMALY_METRIC_RULES or planned.rule_type in DRIFT_RULES:
                from datasentinel_connectors_base.models import CheckOutcome

                outcome = CheckOutcome(
                    status=CheckStatus.SKIPPED,
                    message=(
                        "Anomaly and drift checks require baseline metric history stored by a "
                        "DataSentinel server and are skipped in offline mode."
                    ),
                )
            else:
                outcome = connector.execute_check(
                    asset_ref,
                    planned.compiled,
                    ExecutionOptions(timeout_seconds=planned.timeout_seconds),
                )
            outcomes_for_summary.append((planned, outcome))
            results.append(
                OfflineCheckResult(
                    check_key=planned.check_id,
                    name=planned.name,
                    rule_type=planned.rule_type,
                    severity=planned.severity.value,
                    status=outcome.status.value,
                    message=outcome.message,
                    observed=outcome.observed,
                    expected=outcome.expected,
                    duration_ms=outcome.duration_ms,
                    error_code=outcome.error_code,
                )
            )
    finally:
        connector.close()
    summary = summarize_outcomes(outcomes_for_summary)
    failed_or_error = summary["failed"] + summary["errors"] > 0
    return {
        "asset": spec.asset.name,
        "source_type": source_type,
        "mode": "offline",
        "ok": not failed_or_error,
        "results": [r.as_dict() for r in results],
        "summary": summary,
    }
