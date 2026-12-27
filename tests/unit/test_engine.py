from __future__ import annotations

import pytest
from datasentinel_connectors_base import CheckOutcome
from datasentinel_contracts import parse_contract_yaml
from datasentinel_domain.enums import CheckStatus, Severity
from datasentinel_engine import PlannedCheck, compile_contract, summarize_outcomes
from datasentinel_engine.planner import compile_check

pytestmark = pytest.mark.unit

YAML = """\
version: 1
asset: {source: files, name: orders.csv}
checks:
  - id: c-not-null
    type: not_null
    column: order_id
    severity: critical
  - id: c-accepted
    type: accepted_values
    column: status
    values: [paid, pending]
  - id: c-range
    type: range
    column: amount
    min: 0
    max: 10
    max_inclusive: false
  - id: c-anomaly
    type: row_count_anomaly
    baseline: {min_history: 4, lookback_runs: 10, sensitivity: 3.0}
  - id: c-disabled
    type: unique
    columns: [order_id]
    enabled: false
"""


def test_compile_contract_filters_rule_params() -> None:
    spec = parse_contract_yaml(YAML)
    plan = compile_contract(spec, contract_version=3)
    assert plan.contract_version == 3
    assert plan.asset_source == "files" and plan.asset_name == "orders.csv"
    by_id = {c.check_id: c for c in plan.checks}
    assert set(by_id["c-not-null"].compiled.params) == {"column"}
    assert by_id["c-not-null"].compiled.params == {"column": "order_id"}
    assert by_id["c-not-null"].severity is Severity.CRITICAL
    assert by_id["c-accepted"].compiled.params == {
        "column": "status",
        "values": ["paid", "pending"],
        "allow_null": False,
    }
    assert by_id["c-range"].compiled.params["max_inclusive"] is False
    assert by_id["c-range"].compiled.params["min_inclusive"] is True
    assert by_id["c-anomaly"].compiled.params["baseline"]["min_history"] == 4
    assert by_id["c-disabled"].enabled is False
    assert by_id["c-not-null"].name == "c-not-null"


def test_compile_check_direct() -> None:
    spec = parse_contract_yaml(YAML)
    compiled = compile_check(spec.checks[0])
    assert compiled.rule_type == "not_null"
    assert compiled.check_key == "c-not-null"
    assert compiled.timeout_seconds == 30.0


def test_summarize_outcomes() -> None:
    spec = parse_contract_yaml(YAML)
    plan = compile_contract(spec)
    p = {c.check_id: c for c in plan.checks}
    outcomes = [
        (p["c-not-null"], CheckOutcome(status=CheckStatus.FAILED, message="nulls")),
        (p["c-accepted"], CheckOutcome(status=CheckStatus.PASSED)),
        (p["c-range"], CheckOutcome(status=CheckStatus.ERROR, error_code="query_failed")),
    ]
    summary = summarize_outcomes(outcomes)
    assert summary["total"] == 3
    assert summary["passed"] == 1 and summary["failed"] == 1 and summary["errors"] == 1
    assert summary["skipped"] == 0
    assert summary["severity_counts"] == {"CRITICAL": 1, "ERROR": 1}
    failed_ids = {f["check_id"] for f in summary["failed_checks"]}
    assert failed_ids == {"c-not-null", "c-range"}
    empty = summarize_outcomes([])
    assert empty["total"] == 0 and empty["failed_checks"] == []
    assert isinstance(p["c-not-null"], PlannedCheck)
