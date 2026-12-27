from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from datasentinel_anomaly import jensen_shannon_divergence, population_stability_index
from datasentinel_connectors_base.models import CheckOutcome
from datasentinel_domain.enums import CheckStatus

DEFAULT_THRESHOLDS = {"psi": 0.2, "js": 0.1}


def _bucket_distribution(counts: Sequence[int]) -> dict[str, float]:
    return {str(i): float(c) for i, c in enumerate(counts) if c > 0}


def evaluate_distribution_drift(
    params: Mapping[str, Any],
    metric_outcome: CheckOutcome,
    history: Sequence[Mapping[str, Any]],
    observed_at: datetime,
) -> tuple[CheckOutcome, dict[str, Any]]:
    """Compare a collected histogram with the most recent valid baseline histogram.

    ``history`` contains prior raw histogram observations (oldest to newest) and
    must not include the current run. Returns the final CheckOutcome and a
    baseline snapshot to persist in ``baseline_models``.
    """
    if metric_outcome.status == CheckStatus.ERROR:
        return metric_outcome, {}
    col = str(params.get("column") or "")
    method = str(params.get("method") or "psi")
    if method not in DEFAULT_THRESHOLDS:
        method = "psi"
    threshold_raw = params.get("threshold")
    threshold = float(threshold_raw) if threshold_raw is not None else DEFAULT_THRESHOLDS[method]
    configured_bins = int(params.get("bins") or 10)
    observed: dict[str, Any] = dict(metric_outcome.observed)
    counts = [int(c) for c in observed.get("counts") or []]
    non_null = int(observed.get("non_null_count") or 0)
    expected: dict[str, Any] = {
        "column": col,
        "method": method,
        "threshold": threshold,
        "bins": configured_bins,
    }

    # Baseline selection: the most recent valid observation that was not itself flagged as
    # drift. A drifting distribution therefore keeps failing until the data (or contract)
    # recovers, and a recovered distribution compares against the last stable baseline.
    baseline: Mapping[str, Any] | None = None
    for item in reversed(list(history)):
        if item and item.get("counts") is not None and item.get("drift") is not True:
            baseline = item
            break
    baseline_counts = [int(c) for c in (baseline.get("counts") if baseline else []) or []]
    baseline_observed_at = baseline.get("observed_at") if baseline else None

    if baseline is None or sum(baseline_counts) == 0:
        observed.update(
            {
                "warmup": True,
                "is_drift": False,
                "method": method,
                "threshold": threshold,
                "psi": None,
                "jensen_shannon": None,
                "divergence": None,
                "baseline_bins": len(baseline_counts),
                "baseline_lo": baseline.get("lo") if baseline else None,
                "baseline_hi": baseline.get("hi") if baseline else None,
                "baseline_counts": baseline_counts,
                "baseline_observed_at": baseline_observed_at,
                "explanation": (
                    f"Warm-up (baseline histogram stored): no prior valid distribution to compare "
                    f"for column '{col}'."
                ),
            }
        )
        expected["warmup"] = True
        outcome = CheckOutcome(
            status=CheckStatus.PASSED,
            observed=observed,
            expected=expected,
            message=str(observed["explanation"]),
            duration_ms=metric_outcome.duration_ms,
        )
        snapshot = {
            "version": _snapshot_version(
                "warmup", col, method, threshold, configured_bins, baseline_counts
            ),
            "method": f"distribution_{method}",
            "baseline": None,
            "divergence": None,
            "psi": None,
            "jensen_shannon": None,
            "threshold": threshold,
            "window_size": 0,
            "warmup": True,
            "updated_at": observed_at.isoformat(),
            "config": {
                "column": col,
                "method": method,
                "threshold": threshold,
                "bins": configured_bins,
            },
        }
        return outcome, snapshot

    base_dist = _bucket_distribution(baseline_counts)
    curr_dist = _bucket_distribution(counts)
    psi = round(population_stability_index(base_dist, curr_dist), 6)
    js = round(jensen_shannon_divergence(base_dist, curr_dist), 6)
    divergence = psi if method == "psi" else js
    is_drift = divergence > threshold
    if non_null == 0:
        explanation = (
            f"Distribution drift detected: column '{col}' has no remaining non-null values "
            f"(baseline had {sum(baseline_counts)}); {method.upper()} {divergence} > {threshold}."
        )
        is_drift = True
    elif is_drift:
        explanation = (
            f"Distribution drift detected: {method.upper()} {divergence} exceeds threshold "
            f"{threshold} for column '{col}' (baseline vs current histogram)."
        )
    else:
        explanation = (
            f"No significant distribution drift: {method.upper()} {divergence} <= threshold "
            f"{threshold} for column '{col}'."
        )
    observed.update(
        {
            "warmup": False,
            "is_drift": is_drift,
            "method": method,
            "threshold": threshold,
            "psi": psi,
            "jensen_shannon": js,
            "divergence": divergence,
            "baseline_bins": len(baseline_counts),
            "baseline_lo": baseline.get("lo") if baseline else None,
            "baseline_hi": baseline.get("hi") if baseline else None,
            "baseline_counts": baseline_counts,
            "baseline_observed_at": baseline_observed_at,
            "explanation": explanation,
        }
    )
    status = CheckStatus.FAILED if is_drift else CheckStatus.PASSED
    outcome = CheckOutcome(
        status=status,
        observed=observed,
        expected=expected,
        message=explanation,
        duration_ms=metric_outcome.duration_ms,
    )
    snapshot = {
        "version": _snapshot_version(
            "drift", col, method, threshold, configured_bins, baseline_counts
        ),
        "method": f"distribution_{method}",
        "baseline": divergence,
        "divergence": divergence,
        "psi": psi,
        "jensen_shannon": js,
        "threshold": threshold,
        "window_size": 1,
        "warmup": False,
        "updated_at": observed_at.isoformat(),
        "config": {
            "column": col,
            "method": method,
            "threshold": threshold,
            "bins": configured_bins,
        },
    }
    return outcome, snapshot


def _snapshot_version(
    kind: str, col: str, method: str, threshold: float, bins: int, baseline_counts: list[int]
) -> str:
    payload = json.dumps(
        {
            "kind": kind,
            "column": col,
            "method": method,
            "threshold": threshold,
            "bins": bins,
            "baseline": baseline_counts,
        },
        sort_keys=True,
    ).encode()
    return hashlib.sha256(payload).hexdigest()[:16]
