from __future__ import annotations

from datetime import UTC, datetime

import pytest
from datasentinel_connectors_base import (
    CheckOutcome,
    ConnectorPermanentError,
    DuckDBDialect,
    PostgresDialect,
    build_metric_query,
    evaluate_metric_row,
)
from datasentinel_connectors_base.rule_sql import (
    RuleEvaluationError,
    build_drift_bucket_query,
    build_drift_stats_query,
    build_referential_query,
    evaluate_referential_row,
    run_distribution_drift_queries,
)
from datasentinel_contracts import ContractValidationError, parse_contract_yaml
from datasentinel_domain.enums import CheckStatus
from datasentinel_engine import evaluate_distribution_drift

pytestmark = pytest.mark.unit

PG = PostgresDialect()
DUCK = DuckDBDialect()
FROM = '"analytics"."orders"'


def _spec(check_yaml: str):
    text = f"version: 1\nasset: {{source: s, name: t}}\nchecks:\n  - id: c1\n    {check_yaml.strip().replace(chr(10), chr(10) + '    ')}\n"
    return parse_contract_yaml(text).checks[0]


def _invalid(check_yaml: str) -> ContractValidationError:
    with pytest.raises(ContractValidationError) as exc:
        _spec(check_yaml)
    return exc.value


def test_date_parseable_contract_defaults_and_validation() -> None:
    check = _spec("type: date_parseable\ncolumn: created_at")
    assert check.target == "timestamp" and check.allow_null is False
    check = _spec("type: date_parseable\ncolumn: created_at\ntarget: date\nallow_null: true")
    assert check.target == "date" and check.allow_null is True
    err = _invalid("type: date_parseable\ncolumn: created_at\ntarget: datetime")
    assert any("target" in i.path for i in err.issues)
    err = _invalid("type: date_parseable\ncolumn: created_at\nbins: 5")
    assert any("bins" in i.message or i.path.endswith("bins") for i in err.issues)


def test_distribution_drift_contract_validation() -> None:
    check = _spec("type: distribution_drift\ncolumn: amount")
    assert check.method == "psi" and check.bins == 10 and check.threshold is None
    check = _spec(
        "type: distribution_drift\ncolumn: amount\nmethod: js\nthreshold: 0.15\nbins: 20\nmin: 0\nmax: 100"
    )
    assert check.method == "js" and check.bins == 20 and check.min == 0 and check.max == 100
    assert any(
        "both min and max" in i.message
        for i in _invalid("type: distribution_drift\ncolumn: amount\nmin: 0").issues
    )
    assert any(
        "min < max" in i.message
        for i in _invalid("type: distribution_drift\ncolumn: amount\nmin: 10\nmax: 10").issues
    )
    assert any(
        "threshold" in i.path
        for i in _invalid("type: distribution_drift\ncolumn: amount\nthreshold: 0").issues
    )
    assert any(
        "bins" in i.path
        for i in _invalid("type: distribution_drift\ncolumn: amount\nbins: 1").issues
    )
    assert any(
        "method" in i.path
        for i in _invalid("type: distribution_drift\ncolumn: amount\nmethod: kl").issues
    )


def test_referential_integrity_contract_validation() -> None:
    check = _spec(
        "type: referential_integrity\ncolumn: customer_id\nreferences_asset: customers.csv\nreferences_column: id\nallow_null: true"
    )
    assert check.references_asset == "customers.csv" and check.allow_null is True
    err = _invalid("type: referential_integrity\ncolumn: customer_id\nreferences_column: id")
    assert any(i.path.endswith("references_asset") for i in err.issues)
    err = _invalid(
        "type: referential_integrity\ncolumn: customer_id\nreferences_asset: '   '\nreferences_column: id"
    )
    assert err.issues
    err = _invalid(
        "type: referential_integrity\ncolumn: customer_id\nreferences_asset: customers.csv"
    )
    assert any(i.path.endswith("references_column") for i in err.issues)


def test_date_parseable_sql_and_evaluation() -> None:
    sql, params = build_metric_query(
        "date_parseable",
        {"column": "created_at", "target": "timestamp", "allow_null": False},
        PG,
        FROM,
    )
    assert 'pg_input_is_valid(CAST("created_at" AS TEXT), %s)' in sql
    assert params == ["timestamp"]
    dsql, dparams = build_metric_query(
        "date_parseable", {"column": "d", "target": "date", "allow_null": True}, DUCK, "items"
    )
    assert 'TRY_CAST(CAST("d" AS TEXT) AS DATE) IS NOT NULL' in dsql
    assert dparams == []
    row = {"row_count": 10, "non_null_count": 8, "null_count": 2, "matching_count": 7}
    out = evaluate_metric_row(
        "date_parseable", {"column": "created_at", "target": "timestamp", "allow_null": False}, row
    )
    assert out.status is CheckStatus.FAILED and out.observed["invalid_count"] == 3
    out = evaluate_metric_row(
        "date_parseable",
        {"column": "created_at", "target": "timestamp", "allow_null": True},
        {**row, "matching_count": 8},
    )
    assert out.status is CheckStatus.PASSED and out.observed["invalid_count"] == 0
    with pytest.raises(ConnectorPermanentError, match="Invalid date_parseable target"):
        build_metric_query("date_parseable", {"column": "x", "target": "datetime"}, PG, FROM)


def test_referential_sql_and_evaluation() -> None:
    params = {
        "column": "customer_id",
        "references_asset": "public.customers",
        "references_column": "customer_id",
        "allow_null": True,
    }
    sql = build_referential_query(PG, FROM, '"public"."customers"', params)
    assert 'LEFT JOIN (SELECT DISTINCT "customer_id" FROM "public"."customers"' in sql
    assert 'ON ref."customer_id" = child."customer_id"' in sql
    assert "orphan_count" in sql
    row = {"row_count": 100, "non_null_count": 98, "null_count": 2, "orphan_count": 3}
    out = evaluate_referential_row(params, row)
    assert out.status is CheckStatus.FAILED
    assert out.observed["orphan_count"] == 3 and out.observed["invalid_count"] == 3
    out = evaluate_referential_row({**params, "allow_null": False}, {**row, "orphan_count": 0})
    assert out.status is CheckStatus.FAILED and out.observed["invalid_count"] == 2
    out = evaluate_referential_row(params, {**row, "orphan_count": 0})
    assert out.status is CheckStatus.PASSED and "reference existing" in (out.message or "")


class _FakeExecutor:
    def __init__(self, stats: dict, buckets: list[dict]) -> None:
        self.stats = stats
        self.buckets = buckets
        self.calls: list[tuple[str, list]] = []

    def __call__(self, sql: str, params: list, timeout: float) -> list[dict]:
        self.calls.append((sql, list(params)))
        if "MIN(" in sql and "MAX(" in sql:
            return [self.stats]
        return self.buckets


def test_drift_queries_explicit_baseline_and_auto_bounds() -> None:
    # First observation: current range 0..10, 10 bins, 3 values -> buckets 0..9
    ex = _FakeExecutor(
        {"row_count": 4, "non_null_count": 3, "min_value": 0, "max_value": 10},
        [{"bucket": 0.0, "count": 1}, {"bucket": 5.0, "count": 1}, {"bucket": 9.0, "count": 1}],
    )
    out = run_distribution_drift_queries(DUCK, ex, "t", {"column": "amount"}, 10)
    assert out.status is CheckStatus.PASSED
    assert out.observed["lo"] == 0.0 and out.observed["hi"] == 10.0
    assert out.observed["bins"] == 10 and sum(out.observed["counts"]) == 3
    assert (
        out.observed["counts"][0] == 1
        and out.observed["counts"][5] == 1
        and out.observed["counts"][9] == 1
    )
    # Bucket query binds lo and width.
    bucket_sql, bucket_params = ex.calls[-1]
    assert "LEAST(GREATEST(FLOOR(" in bucket_sql
    assert bucket_params == [0.0, 1.0]

    # Explicit min/max in the contract take precedence over data range.
    ex2 = _FakeExecutor(
        {"row_count": 2, "non_null_count": 2, "min_value": 5, "max_value": 6},
        [{"bucket": 2.0, "count": 2}],
    )
    out2 = run_distribution_drift_queries(
        DUCK, ex2, "t", {"column": "amount", "min": 0, "max": 100, "bins": 5}, 10
    )
    assert out2.observed["lo"] == 0.0 and out2.observed["hi"] == 100.0
    assert ex2.calls[-1][1] == [0.0, 20.0]
    assert out2.observed["counts"] == [0, 0, 2, 0, 0]

    # Baseline bounds injected by the worker lock bin edges across runs.
    ex3 = _FakeExecutor(
        {"row_count": 3, "non_null_count": 3, "min_value": 1, "max_value": 500},
        [{"bucket": 0.0, "count": 2}, {"bucket": 9.0, "count": 1}],
    )
    out3 = run_distribution_drift_queries(
        DUCK,
        ex3,
        "t",
        {"column": "amount", "bins": 10, "baseline_bounds": {"lo": 0.0, "hi": 10.0}},
        10,
    )
    assert out3.observed["lo"] == 0.0 and out3.observed["hi"] == 10.0
    assert ex3.calls[-1][1] == [0.0, 1.0]
    assert out3.observed["counts"][0] == 2 and out3.observed["counts"][9] == 1


def test_drift_queries_constant_and_empty_columns() -> None:
    ex = _FakeExecutor({"row_count": 5, "non_null_count": 5, "min_value": 7, "max_value": 7}, [])
    out = run_distribution_drift_queries(DUCK, ex, "t", {"column": "amount", "bins": 10}, 10)
    assert (
        out.observed["counts"] == [5]
        and out.observed["bins"] == 1
        and out.observed["lo"] == out.observed["hi"] == 7.0
    )
    assert len(ex.calls) == 1  # no bucket query for constant data
    ex2 = _FakeExecutor(
        {"row_count": 4, "non_null_count": 0, "min_value": None, "max_value": None}, []
    )
    out2 = run_distribution_drift_queries(DUCK, ex2, "t", {"column": "amount"}, 10)
    assert out2.observed["counts"] == [] and out2.observed["bins"] == 0
    stats_sql = build_drift_stats_query(PG, FROM, {"column": "x"})
    assert 'MIN("x")' in stats_sql and 'COUNT("x")' in stats_sql
    bsql, bparams = build_drift_bucket_query(PG, FROM, "x", 0.0, 10.0, 5)
    assert "%s" in bsql and bparams == [0.0, 2.0]
    with pytest.raises(RuleEvaluationError):
        bad = _FakeExecutor(
            {
                "row_count": 1,
                "non_null_count": 1,
                "min_value": "2026-01-01",
                "max_value": "2026-01-02",
            },
            [],
        )
        run_distribution_drift_queries(DUCK, bad, "t", {"column": "x"}, 10)


def _metric(counts: list[int], lo: float = 0.0, hi: float = 10.0) -> CheckOutcome:
    return CheckOutcome(
        status=CheckStatus.PASSED,
        observed={
            "column": "amount",
            "bins": len(counts),
            "lo": lo,
            "hi": hi,
            "counts": counts,
            "non_null_count": sum(counts),
            "row_count": sum(counts),
            "null_count": 0,
        },
        expected={"column": "amount", "method": "psi", "threshold": 0.2, "bins": len(counts)},
    )


def test_evaluate_distribution_drift_warmup_normal_and_drift() -> None:
    now = datetime(2026, 12, 20, tzinfo=UTC)
    base = [10, 10, 10, 10, 10]
    # No history -> warm-up pass with snapshot.
    out, snap = evaluate_distribution_drift({"column": "amount", "bins": 5}, _metric(base), [], now)
    assert out.status is CheckStatus.PASSED and out.observed["warmup"] is True
    assert snap["method"] == "distribution_psi" and snap["version"]
    assert "baseline histogram stored" in (out.message or "")
    history = [{"counts": base, "lo": 0.0, "hi": 10.0, "observed_at": "2026-12-19T00:00:00+00:00"}]
    # Identical distribution -> no drift.
    out, snap = evaluate_distribution_drift(
        {"column": "amount", "bins": 5}, _metric(base), history, now
    )
    assert out.status is CheckStatus.PASSED and out.observed["is_drift"] is False
    assert out.observed["psi"] == pytest.approx(0.0, abs=1e-9) and out.observed["divergence"] == 0.0
    assert snap["threshold"] == 0.2
    # Shifted distribution -> PSI drift with incident-ready message.
    shifted = [40, 5, 5, 0, 0]
    out, snap = evaluate_distribution_drift(
        {"column": "amount", "bins": 5}, _metric(shifted), history, now
    )
    assert out.status is CheckStatus.FAILED
    assert out.observed["is_drift"] is True
    assert out.observed["psi"] > 0.2
    assert "Distribution drift detected" in (out.message or "")
    assert out.observed["baseline_counts"] == base and out.observed["counts"] == shifted
    assert snap["baseline"] == out.observed["psi"]
    # Custom JS method and threshold: small shift under PSI threshold can still be flagged by JS.
    small_shift = [20, 10, 10, 10, 0]
    params_js = {"column": "amount", "bins": 5, "method": "js", "threshold": 0.001}
    out_js, _ = evaluate_distribution_drift(params_js, _metric(small_shift), history, now)
    assert out_js.observed["method"] == "js"
    assert out_js.observed["divergence"] == out_js.observed["jensen_shannon"]
    assert out_js.status is CheckStatus.FAILED and out_js.observed["jensen_shannon"] > 0.001
    # Explicit threshold override.
    out_hi, _ = evaluate_distribution_drift(
        {"column": "amount", "bins": 5, "threshold": 10.0}, _metric(shifted), history, now
    )
    assert out_hi.status is CheckStatus.PASSED
    # Fallback to the latest valid history entry that has counts.
    out_multi, _ = evaluate_distribution_drift(
        {"column": "amount", "bins": 5},
        _metric(base),
        [{"counts": base}, {"counts": None}, {"counts": shifted}],
        now,
    )
    assert out_multi.status is CheckStatus.FAILED
    # Non-empty baseline, empty current (all null) -> drift detected.
    out_empty, _ = evaluate_distribution_drift(
        {"column": "amount", "bins": 5}, _metric([]), history, now
    )
    assert out_empty.status is CheckStatus.FAILED and "no remaining non-null values" in (
        out_empty.message or ""
    )
    # Error outcome passes through untouched.
    err_outcome = CheckOutcome(status=CheckStatus.ERROR, error_code="query_failed")
    out_err, snap_err = evaluate_distribution_drift({"column": "amount"}, err_outcome, history, now)
    assert out_err is err_outcome and snap_err == {}
