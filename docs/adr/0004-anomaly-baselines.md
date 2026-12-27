# ADR-0004: Interpretable statistical baselines with warm-up and fallbacks

- Status: Accepted
- Date: 2026-11-10
- Owners: Data Quality / Statistics Engineer

## Context

Volume and null-rate drift should be detected without making machine learning a dependency of core validation, without alerting on insufficient history (false positives), and with every alert explainable to an engineer.

## Decision

Implement deterministic robust statistics in the pure `datasentinel-anomaly` package:

- **Rolling median + MAD**: window = last `lookback_runs` valid observations; `median = median(window)`, `MAD = median(|x - median|)`, `sigma = 1.4826 * MAD`, `score = |value - median| / sigma`; anomaly when `score > sensitivity`. Defaults: lookback 28, min history 12, sensitivity 3.5 (all configurable per check).
- **Fallbacks**: if MAD is 0, use `IQR / 1.349` (labelled `iqr_fallback`); if IQR is also 0 (constant history) any value differing from the median is an anomaly with `score = +inf` (serialized safely with `score_infinite: true`). An explicit `iqr` strategy is also available.
- **Warm-up**: fewer than `min_history` valid observations → check passes with `warmup: true`, remaining count and an explanatory message; no incident is created.
- **Seasonality**: optional `hour_of_day`, `day_of_week`, `hour_of_week` bucket keys compare against matching buckets only when at least `min_history` bucket observations exist; otherwise falls back to the overall window and records `seasonality_applied: false`.
- **Explicit thresholds**: `absolute_min`/`absolute_max` can fail a check regardless of statistical score.
- **Invalid observations** (failed/error runs) are stored with `is_valid=false` and excluded from future baselines by default.
- **Baseline provenance**: every anomaly result stores method, window size, baseline, dispersion, bounds, `baseline_version` (hash of config + window) and the window timestamps; `baseline_models` keeps the latest snapshot per asset/metric.
- **Distribution drift library**: PSI and base-2 Jensen–Shannon divergence with histogram normalization and epsilon smoothing are implemented and unit-tested; wiring the `distribution_drift` contract rule to the connector histogram collector and persisted observations is documented in ADR-0007.

## Alternatives considered

- z-score on mean/stddev: not robust to outliers and skewed metrics.
- ML anomaly models (isolation forest, etc.): opaque, dependency-heavy, hard to explain; deferred as optional future work.
- Alerting on first observation: rejected — warm-up prevents noisy false positives on new checks.

## Consequences

- Constant-baseline metrics (e.g. row count staying exactly 600) flag any deviation. This is documented and deterministic; users can add `absolute_min/max` bounds or tune sensitivity/lookback.
- Baseline history grows with validation runs; retention policy is an operational follow-up.

## Validation

`tests/unit/test_anomaly.py` covers stable series, spikes/drops, warm-up, invalid exclusion, MAD-zero fallback, constant baseline, IQR, lookback, absolute bounds, seasonality applied/fallback, PSI/JS. `tests/integration/test_contracts_runs.py` exercises warm-up → detection → auto-resolve end-to-end with persisted observations and baselines.
