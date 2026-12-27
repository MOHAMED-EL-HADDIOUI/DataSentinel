from __future__ import annotations

import pytest
from datasentinel_contracts import (
    ContractValidationError,
    RuleType,
    dump_contract_json,
    dump_contract_yaml,
    parse_contract_spec,
    parse_contract_yaml,
)
from datasentinel_contracts.models import COMMON_FIELDS, RULE_FIELDS
from datasentinel_domain.enums import Severity

pytestmark = pytest.mark.unit

VALID = """\
version: 1
asset:
  source: warehouse
  name: analytics.orders
  owner: data-platform
  tags: [finance, critical]
schedule:
  mode: orchestrator
  cron: "0 * * * *"
  timezone: UTC
checks:
  - id: orders-id-not-null
    type: not_null
    column: order_id
    severity: critical
  - id: orders-id-unique
    type: unique
    columns: [order_id]
    severity: critical
  - id: orders-status-valid
    type: accepted_values
    column: status
    values: [pending, paid, cancelled, refunded]
    severity: error
  - id: orders-total-positive
    type: min_value
    column: total_amount
    min: 0
    severity: error
  - id: orders-freshness
    type: freshness
    column: created_at
    max_delay: 2h
    severity: warning
  - id: orders-volume-drift
    type: row_count_anomaly
    baseline:
      strategy: rolling_median_mad
      lookback_runs: 28
      min_history: 12
      sensitivity: 3.5
    severity: warning
"""


def test_parse_valid_contract_and_defaults() -> None:
    spec = parse_contract_yaml(VALID)
    assert spec.version == 1
    assert spec.asset.source == "warehouse"
    assert spec.asset.tags == ["finance", "critical"]
    assert spec.schedule.timezone == "UTC"
    assert [c.id for c in spec.checks] == [
        "orders-id-not-null",
        "orders-id-unique",
        "orders-status-valid",
        "orders-total-positive",
        "orders-freshness",
        "orders-volume-drift",
    ]
    assert spec.checks[0].severity is Severity.CRITICAL
    assert spec.checks[0].enabled is True
    assert spec.checks[0].timeout_seconds == 30.0
    assert spec.checks[5].baseline is not None
    assert spec.checks[5].baseline.min_history == 12


def test_contract_round_trip_json_and_yaml_keep_only_rule_fields() -> None:
    spec = parse_contract_yaml(VALID)
    as_json = dump_contract_json(spec)
    for check in as_json["checks"]:
        rule = RuleType(check["type"])
        allowed = COMMON_FIELDS | RULE_FIELDS[rule]
        assert set(check.keys()) <= allowed
    reparsed = parse_contract_spec(as_json)
    assert dump_contract_json(reparsed) == as_json
    yaml_text = dump_contract_yaml(spec)
    restored = parse_contract_yaml(yaml_text)
    assert dump_contract_json(restored) == as_json


def test_all_example_contracts_reparse_from_storage_json() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "examples" / "contracts"
    for path in sorted(root.glob("*.yml")):
        spec = parse_contract_yaml(path.read_text())
        stored = dump_contract_json(spec)
        assert dump_contract_json(parse_contract_spec(stored)) == stored
        assert dump_contract_json(parse_contract_yaml(dump_contract_yaml(spec))) == stored


def _issues(text: str):
    with pytest.raises(ContractValidationError) as exc:
        parse_contract_yaml(text)
    return exc.value.issues


def test_unknown_rule_type_rejected_with_line() -> None:
    text = "version: 1\nasset: {source: s, name: t}\nchecks:\n  - id: bad-check\n    type: magic_rule\n    column: x\n"
    issues = _issues(text)
    assert issues
    assert issues[0].path == "checks[0].type"
    assert issues[0].line == 5


def test_duplicate_check_ids_rejected() -> None:
    text = (
        "version: 1\nasset: {source: s, name: t}\nchecks:\n"
        "  - id: dup-check\n    type: not_null\n    column: a\n"
        "  - id: dup-check\n    type: not_null\n    column: b\n"
    )
    issues = _issues(text)
    assert any("duplicated" in i.message for i in issues)
    assert issues[0].path == "checks[1].id"
    assert issues[0].line == 7


def test_unsupported_option_rejected() -> None:
    text = "version: 1\nasset: {source: s, name: t}\nchecks:\n  - id: bad-opt\n    type: not_null\n    column: a\n    values: [x]\n"
    issues = _issues(text)
    assert issues[0].path == "checks[0].values"
    assert "not supported" in issues[0].message


def test_missing_required_field_rejected_with_path() -> None:
    text = "version: 1\nasset: {source: s, name: t}\nchecks:\n  - id: missing-col\n    type: min_value\n    min: 3\n"
    issues = _issues(text)
    assert issues[0].path == "checks[0].column"
    assert "required" in issues[0].message


def test_invalid_severity_and_unknown_top_level_field() -> None:
    issues = _issues(
        "version: 1\nasset: {source: s, name: t}\nextra_field: 1\nchecks:\n  - id: c1\n    type: not_null\n    column: a\n"
    )
    assert any(i.path == "extra_field" for i in issues)
    issues = _issues(
        "version: 1\nasset: {source: s, name: t}\nchecks:\n  - id: c1\n    type: not_null\n    column: a\n    severity: blocker\n"
    )
    assert issues[0].path == "checks[0].severity"
    assert issues[0].line == 7


def test_schedule_validation() -> None:
    issues = _issues(
        "version: 1\nasset: {source: s, name: t}\nschedule: {mode: datasentinel}\nchecks:\n  - id: c1\n    type: not_null\n    column: a\n"
    )
    assert any(i.path == "schedule" and "cron" in i.message for i in issues)
    issues = _issues(
        "version: 1\nasset: {source: s, name: t}\nschedule: {mode: datasentinel, cron: 'not a cron'}\nchecks:\n  - id: c1\n    type: not_null\n    column: a\n"
    )
    assert any(i.path == "schedule" and "cron" in i.message.lower() for i in issues)
    issues = _issues(
        "version: 1\nasset: {source: s, name: t}\nschedule: {timezone: Mars/Olympus}\nchecks:\n  - id: c1\n    type: not_null\n    column: a\n"
    )
    assert any(i.path == "schedule.timezone" for i in issues)
    spec = parse_contract_yaml(
        "version: 1\nasset: {source: s, name: t}\nschedule: {mode: datasentinel, cron: '*/5 * * * *', timezone: Europe/Berlin}\nchecks:\n  - id: c1\n    type: not_null\n    column: a\n"
    )
    assert spec.schedule.cron == "*/5 * * * *"


def test_yaml_duplicate_keys_and_syntax_errors() -> None:
    issues = _issues(
        "version: 1\nasset: {source: s, name: t}\nchecks:\n  - id: c1\n    type: not_null\n    column: a\n    column: b\n"
    )
    assert "Duplicate key" in issues[0].message
    assert issues[0].line == 7
    issues = _issues("version: 1\nasset: [unterminated\n")
    assert "YAML syntax error" in issues[0].message
    issues = _issues("   \n")
    assert "empty" in issues[0].message


def test_rule_specific_validation() -> None:
    base = "version: 1\nasset: {source: s, name: t}\nchecks:\n  - id: c1\n"
    assert any(
        "min must be <= max" in i.message
        for i in _issues(base + "    type: range\n    column: a\n    min: 5\n    max: 1\n")
    )
    assert any(
        "min_length" in i.path or "min_length" in i.message
        for i in _issues(base + "    type: string_length\n    column: a\n")
    )
    assert any(
        "min_rows" in i.path or "min_rows" in i.message
        for i in _issues(base + "    type: row_count\n")
    )
    assert any(
        i.path == "checks[0].values"
        for i in _issues(base + "    type: accepted_values\n    column: a\n    values: []\n")
    )
    assert any(
        "regular expression" in i.message.lower()
        for i in _issues(base + "    type: regex\n    column: a\n    pattern: '('\n")
    )
    assert any(
        "duration" in i.message.lower()
        for i in _issues(base + "    type: freshness\n    column: a\n    max_delay: 5x\n")
    )
    assert any(
        "duplicate_check" not in i.message and i.path == "checks[0].id"
        for i in _issues(base.replace("c1", "BAD ID") + "    type: not_null\n    column: a\n")
    )


@pytest.mark.parametrize(
    "predicate, ok",
    [
        ("\"amount\" >= 0 AND status IN ('paid', 'pending')", True),
        ("amount BETWEEN 1 AND 10", True),
        ("created_at IS NOT NULL", True),
        ("amount > 0; DROP TABLE users", False),
        ("amount > 0 -- comment", False),
        ("EXISTS (SELECT 1 FROM users)", False),
        ("lower(status) = 'paid'", False),
        ("amount > 0 /* c */", False),
        ("", False),
        ("(amount > 0", False),
    ],
)
def test_sql_predicate_validation(predicate: str, ok: bool) -> None:
    text = f'version: 1\nasset: {{source: s, name: t}}\nchecks:\n  - id: c1\n    type: sql_predicate\n    predicate: "{predicate.replace(chr(34), chr(92) + chr(34))}"\n'
    if ok:
        spec = parse_contract_yaml(text)
        assert spec.checks[0].predicate == predicate
    else:
        issues = _issues(text)
        assert issues


def test_parse_json_contract() -> None:
    from datasentinel_contracts import parse_contract_json

    spec = parse_contract_json(
        '{"version": 1, "asset": {"source": "s", "name": "t"}, "checks": [{"id": "c1", "type": "not_null", "column": "a"}]}'
    )
    assert spec.checks[0].type is RuleType.NOT_NULL
    with pytest.raises(ContractValidationError) as exc:
        parse_contract_json("{not json")
    assert "JSON syntax error" in exc.value.issues[0].message
