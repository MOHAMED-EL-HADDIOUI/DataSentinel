from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from datasentinel_anomaly.baselines import BaselineConfig, Observation, evaluate_baseline
from datasentinel_connectors_base.models import CheckOutcome
from datasentinel_domain.enums import CheckStatus


def evaluate_anomaly_check(
    params: dict[str, Any],
    metric_outcome: CheckOutcome,
    history: Sequence[Observation],
    observed_at: datetime,
) -> tuple[CheckOutcome, dict[str, Any]]:
    """Apply a statistical baseline to a collected anomaly metric.

    ``history`` contains prior valid observations only (oldest first) and must
    not include the current run. Returns the final CheckOutcome plus a baseline
    snapshot to persist in ``baseline_models``.
    """
    raw_config = params.get("baseline") or {}
    config = BaselineConfig(
        strategy=raw_config.get("strategy", "rolling_median_mad"),
        lookback_runs=int(raw_config.get("lookback_runs", 28)),
        min_history=int(raw_config.get("min_history", 12)),
        sensitivity=float(raw_config.get("sensitivity", 3.5)),
        seasonality=raw_config.get("seasonality", "none"),
        absolute_min=raw_config.get("absolute_min"),
        absolute_max=raw_config.get("absolute_max"),
    )
    value = metric_outcome.observed.get("value")
    if value is None:
        outcome = CheckOutcome(
            status=CheckStatus.ERROR,
            error_code="missing_metric_value",
            message="Anomaly metric query returned no value.",
            expected=metric_outcome.expected,
            duration_ms=metric_outcome.duration_ms,
        )
        return outcome, {}

    evaluation = evaluate_baseline(history, float(value), config, observed_at=observed_at)
    merged_observed = dict(metric_outcome.observed)
    merged_observed.update(evaluation.as_dict())

    if evaluation.warmup:
        status = CheckStatus.PASSED
        message = f"Warm-up (no alert): {evaluation.explanation}"
    elif evaluation.is_anomaly:
        status = CheckStatus.FAILED
        message = f"Anomaly detected: {evaluation.explanation}"
    else:
        status = CheckStatus.PASSED
        message = f"Within baseline: {evaluation.explanation}"

    expected = {
        "method": config.strategy,
        "sensitivity": config.sensitivity,
        "lookback_runs": config.lookback_runs,
        "min_history": config.min_history,
        "seasonality": config.seasonality,
        "baseline_value": evaluation.baseline,
        "bounds_lower": evaluation.bounds_lower,
        "bounds_upper": evaluation.bounds_upper,
        "absolute_min": config.absolute_min,
        "absolute_max": config.absolute_max,
    }
    if evaluation.warmup:
        expected["warmup_remaining"] = max(config.min_history - evaluation.history_available, 0)

    outcome = CheckOutcome(
        status=status,
        observed=merged_observed,
        expected=expected,
        message=message,
        duration_ms=metric_outcome.duration_ms,
    )
    snapshot = {
        "version": evaluation.baseline_version,
        "method": evaluation.method,
        "baseline": evaluation.baseline,
        "dispersion": evaluation.dispersion,
        "score": None
        if evaluation.score is None
        or evaluation.score != evaluation.score
        or evaluation.score in (float("inf"), float("-inf"))
        else round(evaluation.score, 4),
        "threshold": evaluation.threshold,
        "window_size": evaluation.window_size,
        "window_start": evaluation.window_start.isoformat() if evaluation.window_start else None,
        "window_end": evaluation.window_end.isoformat() if evaluation.window_end else None,
        "seasonality_bucket": evaluation.seasonality_bucket,
        "seasonality_applied": evaluation.seasonality_applied,
        "updated_at": observed_at.isoformat(),
        "config": raw_config,
    }
    return outcome, snapshot
