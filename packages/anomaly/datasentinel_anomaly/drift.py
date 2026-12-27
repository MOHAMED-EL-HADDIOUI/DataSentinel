from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

_EPS = 1e-9


def normalize_histogram(counts: Mapping[str, float]) -> dict[str, float]:
    """Convert counts to a probability distribution; drops empty support."""
    positive = {str(k): float(v) for k, v in counts.items() if float(v) > 0}
    total = sum(positive.values())
    if total <= 0:
        return {}
    return {k: v / total for k, v in positive.items()}


def histogram_from_values(
    values: Sequence[float], bins: int = 10
) -> dict[str, tuple[float, float, float]]:
    """Return an equal-width histogram as {bucket_label: (count, lower, upper)}."""
    if bins < 1:
        raise ValueError("bins must be >= 1")
    finite = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    if not finite:
        return {}
    lo, hi = min(finite), max(finite)
    if math.isclose(lo, hi):
        return {f"[{lo:.6g}, {hi:.6g}]": (float(len(finite)), lo, hi)}
    width = (hi - lo) / bins
    counts = [0.0] * bins
    for v in finite:
        idx = min(int((v - lo) / width), bins - 1)
        counts[idx] += 1.0
    result: dict[str, tuple[float, float, float]] = {}
    for i, count in enumerate(counts):
        lower = lo + i * width
        upper = lo + (i + 1) * width
        result[f"[{lower:.6g}, {upper:.6g})"] = (count, lower, upper)
    return result


def _aligned(
    expected: Mapping[str, float], actual: Mapping[str, float]
) -> tuple[list[float], list[float]]:
    keys = sorted(set(expected) | set(actual))
    p = [max(float(expected.get(k, 0.0)), 0.0) for k in keys]
    q = [max(float(actual.get(k, 0.0)), 0.0) for k in keys]
    return p, q


def population_stability_index(
    expected: Mapping[str, float],
    actual: Mapping[str, float],
    *,
    epsilon: float = 1e-6,
) -> float:
    """PSI = sum((actual_i - expected_i) * ln(actual_i / expected_i)).

    Inputs are normalized internally (counts or proportions both accepted).
    Empty categories are smoothed with ``epsilon`` to keep the score finite.
    Common interpretation: < 0.1 no significant shift, 0.1-0.25 moderate,
    > 0.25 significant shift (configurable in contracts).
    """
    p, q = _aligned(normalize_histogram(expected), normalize_histogram(actual))
    if not p:
        return 0.0
    n = len(p)
    eps = epsilon / n
    psi = 0.0
    for e, a in zip(p, q, strict=True):
        e_s = e if e > 0 else eps
        a_s = a if a > 0 else eps
        psi += (a_s - e_s) * math.log(a_s / e_s)
    return float(psi)


def jensen_shannon_divergence(
    expected: Mapping[str, float],
    actual: Mapping[str, float],
) -> float:
    """Jensen-Shannon divergence with base-2 logarithm, bounded in [0, 1]."""
    p, q = _aligned(normalize_histogram(expected), normalize_histogram(actual))
    if not p:
        return 0.0

    def _kl(a: list[float], b: list[float]) -> float:
        total = 0.0
        for ai, bi in zip(a, b, strict=True):
            if ai > 0 and bi > 0:
                total += ai * math.log2(ai / bi)
        return total

    m = [(pi + qi) / 2.0 for pi, qi in zip(p, q, strict=True)]
    jsd = 0.5 * _kl(p, m) + 0.5 * _kl(q, m)
    return float(min(max(jsd, 0.0), 1.0))
