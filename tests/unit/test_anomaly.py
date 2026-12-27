from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from datasentinel_anomaly import (
    BaselineConfig,
    Observation,
    evaluate_baseline,
    histogram_from_values,
    jensen_shannon_divergence,
    population_stability_index,
    rolling_median_mad,
    seasonal_bucket,
)
from datasentinel_anomaly.drift import normalize_histogram
from datasentinel_connectors_base.models import CheckOutcome
from datasentinel_domain.enums import CheckStatus
from datasentinel_engine.anomaly import evaluate_anomaly_check

pytestmark = pytest.mark.unit


def _history(values: list[float], start: datetime | None = None) -> list[Observation]:
    base = start or datetime(2026, 1, 1, tzinfo=UTC)
    return [
        Observation(observed_at=base + timedelta(hours=i), value=v) for i, v in enumerate(values)
    ]


def test_stable_series_never_alerts() -> None:
    # Deterministic "normal" history with small noise, then a normal value.
    history = [1000, 1010, 990, 1005, 995, 1002, 998, 1008, 992, 1001, 1004, 996]
    cfg = BaselineConfig(min_history=12, lookback_runs=28, sensitivity=3.5)
    for value in (999, 1003, 1007, 993):
        result = evaluate_baseline(_history(history), value, cfg)
        assert result.warmup is False
        assert result.is_anomaly is False, result
        assert result.window_size == 12
        assert result.direction in {"high", "low"}


def test_spike_and_drop_are_detected_with_direction() -> None:
    history = [1000, 1010, 990, 1005, 995, 1002, 998, 1008, 992, 1001, 1004, 996]
    cfg = BaselineConfig(min_history=12, lookback_runs=28, sensitivity=3.5)
    high = evaluate_baseline(_history(history), 1400, cfg)
    assert high.is_anomaly and high.direction == "high"
    assert high.score is not None and high.score > 3.5
    assert high.method == "rolling_median_mad"
    assert high.bounds_upper is not None and high.bounds_upper < 1400
    low = evaluate_baseline(_history(history), 500, cfg)
    assert low.is_anomaly and low.direction == "low"
    assert "robust deviations" in low.explanation
    assert low.baseline_version


def test_warmup_requires_min_history() -> None:
    cfg = BaselineConfig(min_history=12, lookback_runs=28, sensitivity=3.5)
    result = evaluate_baseline(_history([100, 101, 99]), 5000, cfg)
    assert result.warmup is True
    assert result.is_anomaly is False
    assert result.method == "warmup"
    assert result.baseline is None
    assert "Warm-up" in result.explanation
    assert result.history_available == 3


def test_invalid_observations_are_excluded() -> None:
    base = datetime(2026, 1, 1, tzinfo=UTC)
    obs = _history([10, 11, 10, 9, 10, 11, 10, 9], start=base)
    for i in range(0, 8, 2):
        obs[i] = Observation(observed_at=obs[i].observed_at, value=10_000.0, is_valid=False)
    cfg = BaselineConfig(min_history=4, lookback_runs=28, sensitivity=3.5)
    result = evaluate_baseline(obs, 10.5, cfg)
    assert result.warmup is False
    assert result.is_anomaly is False
    assert result.baseline == pytest.approx(10.0)
    # Valid-only history has 4 observations; 10_000 invalid entries must not affect baseline.
    assert result.history_available == 4


def test_mad_zero_falls_back_to_iqr() -> None:
    # Mostly 10 with six extreme values -> MAD == 0 but IQR > 0.
    history = [10.0] * 13 + [5.0] * 5 + [15.0] * 6
    stats = rolling_median_mad(history, 500.0, sensitivity=3.5, min_history=12, lookback_runs=28)
    assert stats["method"] == "iqr_fallback"
    assert stats["is_anomaly"] is True
    assert stats["warmup"] is False


def test_constant_baseline_flags_any_deviation() -> None:
    history = [500.0] * 12
    cfg = BaselineConfig(min_history=12, sensitivity=3.5)
    same = evaluate_baseline(_history(history), 500.0, cfg)
    assert same.is_anomaly is False
    assert same.method == "constant_baseline"
    changed = evaluate_baseline(_history(history), 501.0, cfg)
    assert changed.is_anomaly is True
    assert changed.method == "constant_baseline"
    assert changed.score == float("inf")
    d = changed.as_dict()
    assert d["score"] is None and d["score_infinite"] is True


def test_iqr_strategy() -> None:
    history = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]
    stats = rolling_median_mad(history, 25.0, sensitivity=3.5, min_history=12, strategy="iqr")
    assert stats["method"] == "iqr"
    assert stats["is_anomaly"] is True
    normal = rolling_median_mad(history, 6.5, sensitivity=3.5, min_history=12, strategy="iqr")
    assert normal["is_anomaly"] is False


def test_lookback_window_limits_history() -> None:
    # Old values are extreme; recent window is stable and must be the only window used.
    history = [10_000.0] * 20 + [100.0, 101.0, 99.0, 100.5, 99.5, 100.2]
    cfg = BaselineConfig(min_history=5, lookback_runs=6, sensitivity=3.5)
    result = evaluate_baseline(_history(history), 100.1, cfg)
    assert result.window_size == 6
    assert result.baseline == pytest.approx(100.1, abs=0.2)
    assert result.is_anomaly is False


def test_absolute_thresholds_override_statistics() -> None:
    cfg = BaselineConfig(
        min_history=4, lookback_runs=12, sensitivity=3.5, absolute_min=0.0, absolute_max=1000.0
    )
    history = _history([500.0, 510.0, 490.0, 505.0, 495.0])
    below = evaluate_baseline(history, -1.0, cfg)
    assert below.is_anomaly is True
    assert "absolute minimum" in below.explanation
    above = evaluate_baseline(history, 1001.0, cfg)
    assert above.is_anomaly is True
    assert "absolute maximum" in above.explanation


def test_seasonality_buckets_when_enough_history() -> None:
    base = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)  # Monday
    obs: list[Observation] = []
    # Mondays at 09:00 have values around 100; other days around 500.
    for week in range(14):
        monday = base + timedelta(days=7 * week, hours=9)
        obs.append(Observation(observed_at=monday, value=100.0 + (week % 3)))
        for d in range(1, 5):
            obs.append(
                Observation(observed_at=monday + timedelta(days=d), value=500.0 + (week % 2))
            )
    now = base + timedelta(days=7 * 14, hours=9)
    cfg = BaselineConfig(
        min_history=8, lookback_runs=40, sensitivity=3.5, seasonality="day_of_week"
    )
    result = evaluate_baseline(obs, 101.0, cfg, observed_at=now)
    assert result.seasonality_applied is True
    assert result.seasonality_bucket == "dow:0"
    assert result.baseline == pytest.approx(101.0, abs=2)
    assert result.is_anomaly is False
    # Without seasonality the same value would look like a massive anomaly.
    plain = evaluate_baseline(
        obs,
        101.0,
        BaselineConfig(min_history=8, lookback_runs=40, sensitivity=3.5),
        observed_at=now,
    )
    assert plain.is_anomaly is True
    # Hourly buckets.
    hour_obs = [
        Observation(
            observed_at=datetime(2026, 1, 1, 9, tzinfo=UTC) + timedelta(days=i),
            value=10.0 + (i % 2),
        )
        for i in range(10)
    ] + [
        Observation(
            observed_at=datetime(2026, 1, 1, 15, tzinfo=UTC) + timedelta(days=i),
            value=90.0 + (i % 2),
        )
        for i in range(10)
    ]
    hourly = evaluate_baseline(
        hour_obs,
        10.5,
        BaselineConfig(min_history=8, seasonality="hour_of_day", lookback_runs=40),
        observed_at=datetime(2026, 2, 1, 9, tzinfo=UTC),
    )
    assert hourly.seasonality_applied is True
    assert hourly.seasonality_bucket == "hour:09"
    assert hourly.is_anomaly is False
    assert seasonal_bucket(datetime(2026, 1, 5, 9, tzinfo=UTC), "hour_of_week") == "dow:0:hour:09"


def test_seasonality_falls_back_when_bucket_history_is_insufficient() -> None:
    obs = _history([10.0, 11.0, 9.0, 10.5, 9.5, 10.2, 9.8, 10.1])
    cfg = BaselineConfig(min_history=8, sensitivity=3.5, seasonality="hour_of_day")
    result = evaluate_baseline(obs, 10.0, cfg, observed_at=datetime(2026, 6, 1, 3, tzinfo=UTC))
    assert result.seasonality_applied is False
    assert result.seasonality_bucket == "hour:03"
    assert result.warmup is False


def test_psi_and_js_divergence() -> None:
    base = {"a": 50, "b": 30, "c": 20}
    assert population_stability_index(base, base) == pytest.approx(0.0, abs=1e-9)
    assert jensen_shannon_divergence(base, base) == pytest.approx(0.0, abs=1e-9)
    shifted = {"a": 10, "b": 30, "c": 60}
    psi = population_stability_index(base, shifted)
    js = jensen_shannon_divergence(base, shifted)
    assert psi > 0.25
    assert 0.0 < js <= 1.0
    # Symmetry of JSD and boundedness of PSI on disjoint support.
    assert jensen_shannon_divergence(base, shifted) == pytest.approx(
        jensen_shannon_divergence(shifted, base)
    )
    disjoint = population_stability_index({"a": 1}, {"b": 1})
    assert disjoint > 0
    assert normalize_histogram({"x": 0, "y": 4}) == {"y": 1.0}
    assert histogram_from_values([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], bins=5)
    assert histogram_from_values([5, 5, 5], bins=5)


def test_engine_evaluate_anomaly_check_outcomes() -> None:
    params = {
        "baseline": {
            "strategy": "rolling_median_mad",
            "lookback_runs": 28,
            "min_history": 5,
            "sensitivity": 3.5,
        }
    }
    now = datetime(2026, 1, 10, tzinfo=UTC)
    metric = CheckOutcome(
        status=CheckStatus.PASSED, observed={"metric": "row_count", "value": 1000.0}, expected={}
    )
    # Warm-up
    outcome, snapshot = evaluate_anomaly_check(params, metric, _history([1000, 1010, 990]), now)
    assert outcome.status == CheckStatus.PASSED
    assert outcome.observed["warmup"] is True
    assert snapshot["version"]
    # Stable
    history = _history([1000, 1010, 990, 1005, 995, 1002, 998, 1008, 992, 1001, 1004, 996])
    outcome, _ = evaluate_anomaly_check(params, metric, history, now)
    assert outcome.status == CheckStatus.PASSED
    assert outcome.observed["is_anomaly"] is False
    assert outcome.expected["baseline_value"] is not None
    # Spike
    spike = CheckOutcome(
        status=CheckStatus.PASSED, observed={"metric": "row_count", "value": 5000.0}, expected={}
    )
    outcome, snapshot = evaluate_anomaly_check(params, spike, history, now)
    assert outcome.status == CheckStatus.FAILED
    assert outcome.observed["is_anomaly"] is True
    assert outcome.observed["direction"] == "high"
    assert "Anomaly detected" in (outcome.message or "")
    # Missing value -> error
    bad = CheckOutcome(status=CheckStatus.PASSED, observed={}, expected={})
    outcome, snap = evaluate_anomaly_check(params, bad, history, now)
    assert outcome.status == CheckStatus.ERROR
    assert snap == {}
