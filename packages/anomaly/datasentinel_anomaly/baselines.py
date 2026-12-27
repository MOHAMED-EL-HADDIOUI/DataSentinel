from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

Seasonality = Literal["none", "hour_of_day", "day_of_week", "hour_of_week"]


@dataclass(frozen=True)
class BaselineConfig:
    strategy: Literal["rolling_median_mad", "iqr"] = "rolling_median_mad"
    lookback_runs: int = 28
    min_history: int = 12
    sensitivity: float = 3.5
    seasonality: Seasonality = "none"
    absolute_min: float | None = None
    absolute_max: float | None = None


@dataclass(frozen=True)
class Observation:
    observed_at: datetime
    value: float
    is_valid: bool = True
    bucket: str | None = None


@dataclass(frozen=True)
class BaselineEvaluation:
    """Outcome of comparing one value with a persisted metric history."""

    value: float
    is_anomaly: bool
    warmup: bool
    method: str
    explanation: str
    baseline: float | None = None
    dispersion: float | None = None
    score: float | None = None
    threshold: float = 3.5
    direction: Literal["high", "low", "none"] = "none"
    window_size: int = 0
    window_start: datetime | None = None
    window_end: datetime | None = None
    bounds_lower: float | None = None
    bounds_upper: float | None = None
    baseline_version: str = ""
    seasonality_bucket: str | None = None
    seasonality_applied: bool = False
    history_available: int = 0

    def as_dict(self) -> dict[str, object]:
        return {
            "value": self.value,
            "is_anomaly": self.is_anomaly,
            "warmup": self.warmup,
            "method": self.method,
            "explanation": self.explanation,
            "baseline": self.baseline,
            "dispersion": self.dispersion,
            "score": None if self.score is None or math.isinf(self.score) else round(self.score, 4),
            "score_infinite": self.score is not None and math.isinf(self.score),
            "threshold": self.threshold,
            "direction": self.direction,
            "window_size": self.window_size,
            "window_start": self.window_start.isoformat() if self.window_start else None,
            "window_end": self.window_end.isoformat() if self.window_end else None,
            "bounds_lower": self.bounds_lower,
            "bounds_upper": self.bounds_upper,
            "baseline_version": self.baseline_version,
            "seasonality_bucket": self.seasonality_bucket,
            "seasonality_applied": self.seasonality_applied,
            "history_available": self.history_available,
        }


def _median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    n = len(ordered)
    if n == 0:
        raise ValueError("median requires at least one value")
    mid = n // 2
    if n % 2 == 1:
        return float(ordered[mid])
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def _quantile(values: Sequence[float], q: float) -> float:
    """Linear-interpolation quantile (same definition as numpy's default)."""
    ordered = sorted(values)
    if not ordered:
        raise ValueError("quantile requires at least one value")
    if len(ordered) == 1:
        return float(ordered[0])
    pos = (len(ordered) - 1) * q
    lower = math.floor(pos)
    upper = math.ceil(pos)
    if lower == upper:
        return float(ordered[lower])
    frac = pos - lower
    return float(ordered[lower] * (1 - frac) + ordered[upper] * frac)


def _version(payload: dict[str, object]) -> str:
    raw = json.dumps(payload, sort_keys=True, default=str).encode()
    return hashlib.sha256(raw).hexdigest()[:16]


def _fmt(value: float) -> str:
    return f"{value:.6g}"


def rolling_median_mad(
    history: Sequence[float],
    value: float,
    *,
    sensitivity: float = 3.5,
    min_history: int = 12,
    lookback_runs: int = 28,
    strategy: Literal["rolling_median_mad", "iqr"] = "rolling_median_mad",
) -> dict[str, object]:
    """Core robust statistics. History is oldest-to-newest, excluding ``value``.

    Definitions:
      median = median(window)
      MAD    = median(|x_i - median|)
      sigma  = 1.4826 * MAD  (consistent estimator of sigma for normal data)
      score  = |value - median| / sigma

    Fallback when MAD == 0 (more than half of the window is identical):
      sigma  = IQR / 1.349
      If IQR is also 0 (constant history), any value different from the median
      is treated as an unbounded anomaly (score = +inf).
    """
    window = list(history[-lookback_runs:]) if lookback_runs > 0 else list(history)
    n = len(window)
    if n < min_history or n == 0:
        return {
            "warmup": True,
            "is_anomaly": False,
            "method": "warmup",
            "baseline": None,
            "dispersion": None,
            "score": None,
            "window_size": n,
            "bounds_lower": None,
            "bounds_upper": None,
            "reason": (
                f"Warm-up: {n} valid observation(s) available, "
                f"{min_history} required before alerting."
            ),
        }

    median = _median(window)
    mad = _median([abs(x - median) for x in window])
    method = "rolling_median_mad"
    sigma: float | None = None
    if strategy == "rolling_median_mad" and mad > 0:
        sigma = 1.4826 * mad
        dispersion = mad
    else:
        q1 = _quantile(window, 0.25)
        q3 = _quantile(window, 0.75)
        iqr = q3 - q1
        if iqr > 0:
            sigma = iqr / 1.349
            dispersion = iqr
            method = "iqr_fallback" if strategy == "rolling_median_mad" else "iqr"
        else:
            dispersion = 0.0
            method = "constant_baseline"
            if math.isclose(value, median, rel_tol=1e-9, abs_tol=1e-12):
                score_const = 0.0
            else:
                score_const = math.inf
            return {
                "warmup": False,
                "is_anomaly": score_const > sensitivity,
                "method": method,
                "baseline": median,
                "dispersion": 0.0,
                "score": score_const,
                "window_size": n,
                "bounds_lower": median,
                "bounds_upper": median,
                "reason": (
                    f"Value {_fmt(value)} differs from constant baseline {_fmt(median)}"
                    if score_const > sensitivity
                    else f"Value {_fmt(value)} matches constant baseline {_fmt(median)}"
                ),
            }

    assert sigma is not None and sigma > 0
    score = abs(value - median) / sigma
    return {
        "warmup": False,
        "is_anomaly": score > sensitivity,
        "method": method,
        "baseline": median,
        "dispersion": dispersion,
        "score": score,
        "window_size": n,
        "bounds_lower": median - sensitivity * sigma,
        "bounds_upper": median + sensitivity * sigma,
        "reason": (
            f"Value {_fmt(value)} is {score:.2f} robust deviations from the "
            f"rolling median {_fmt(median)} (threshold {sensitivity:g}, window {n}, "
            f"method {method})."
        ),
    }


def seasonal_bucket(timestamp: datetime, seasonality: Seasonality) -> str | None:
    if seasonality == "hour_of_day":
        return f"hour:{timestamp.hour:02d}"
    if seasonality == "day_of_week":
        return f"dow:{timestamp.weekday()}"
    if seasonality == "hour_of_week":
        return f"dow:{timestamp.weekday()}:hour:{timestamp.hour:02d}"
    return None


def evaluate_baseline(
    history: Sequence[Observation],
    current_value: float,
    config: BaselineConfig,
    *,
    observed_at: datetime | None = None,
) -> BaselineEvaluation:
    """Evaluate ``current_value`` against prior valid observations.

    ``history`` must NOT include the current observation. Invalid observations
    (failed / incomplete runs) are excluded by default.
    """
    usable = [o for o in history if o.is_valid and math.isfinite(o.value)]
    usable.sort(key=lambda o: o.observed_at)
    usable = usable[-max(config.lookback_runs, 0) :] if config.lookback_runs > 0 else usable

    seasonal_key: str | None = None
    seasonal_applied = False
    selected = usable
    if config.seasonality != "none" and observed_at is not None:
        seasonal_key = seasonal_bucket(observed_at, config.seasonality)
        matching = [
            o
            for o in usable
            if (o.bucket or seasonal_bucket(o.observed_at, config.seasonality)) == seasonal_key
        ]
        if len(matching) >= config.min_history:
            selected = matching[-config.lookback_runs :] if config.lookback_runs > 0 else matching
            seasonal_applied = True

    values = [o.value for o in selected]
    stats = rolling_median_mad(
        values,
        current_value,
        sensitivity=config.sensitivity,
        min_history=config.min_history,
        lookback_runs=config.lookback_runs,
        strategy=config.strategy,
    )

    version = _version(
        {
            "strategy": config.strategy,
            "lookback_runs": config.lookback_runs,
            "min_history": config.min_history,
            "sensitivity": config.sensitivity,
            "seasonality": config.seasonality,
            "seasonal_bucket": seasonal_key if seasonal_applied else None,
            "values": values,
        }
    )

    window_start = selected[0].observed_at if selected else None
    window_end = selected[-1].observed_at if selected else None

    bound_violations: list[str] = []
    if config.absolute_min is not None and current_value < config.absolute_min:
        bound_violations.append(f"below absolute minimum {_fmt(config.absolute_min)}")
    if config.absolute_max is not None and current_value > config.absolute_max:
        bound_violations.append(f"above absolute maximum {_fmt(config.absolute_max)}")

    baseline = stats["baseline"]
    is_anomaly = bool(stats["is_anomaly"])
    reason = str(stats["reason"])
    if bound_violations:
        is_anomaly = True
        reason = f"{reason} Explicit threshold violated: {'; '.join(bound_violations)}."

    direction: Literal["high", "low", "none"] = "none"
    if isinstance(baseline, (int, float)):
        if current_value > baseline:
            direction = "high"
        elif current_value < baseline:
            direction = "low"

    window_size_raw = stats["window_size"]
    window_size = window_size_raw if isinstance(window_size_raw, int) else 0
    dispersion_raw = stats["dispersion"]
    score_raw = stats["score"]
    lower_raw = stats["bounds_lower"]
    upper_raw = stats["bounds_upper"]

    return BaselineEvaluation(
        value=current_value,
        is_anomaly=is_anomaly,
        warmup=bool(stats["warmup"]),
        method=str(stats["method"]),
        explanation=reason,
        baseline=float(baseline) if isinstance(baseline, (int, float)) else None,
        dispersion=float(dispersion_raw) if isinstance(dispersion_raw, (int, float)) else None,
        score=float(score_raw) if isinstance(score_raw, (int, float)) else None,
        threshold=config.sensitivity,
        direction=direction,
        window_size=window_size,
        window_start=window_start,
        window_end=window_end,
        bounds_lower=float(lower_raw) if isinstance(lower_raw, (int, float)) else None,
        bounds_upper=float(upper_raw) if isinstance(upper_raw, (int, float)) else None,
        baseline_version=version,
        seasonality_bucket=seasonal_key,
        seasonality_applied=seasonal_applied,
        history_available=len(selected),
    )
