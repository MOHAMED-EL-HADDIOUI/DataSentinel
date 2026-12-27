"""Deterministic contract execution plans and anomaly-aware check evaluation."""

from datasentinel_engine.anomaly import evaluate_anomaly_check
from datasentinel_engine.drift import evaluate_distribution_drift
from datasentinel_engine.planner import (
    ExecutionPlan,
    PlannedCheck,
    compile_contract,
    summarize_outcomes,
)

__all__ = [
    "ExecutionPlan",
    "PlannedCheck",
    "compile_contract",
    "evaluate_anomaly_check",
    "evaluate_distribution_drift",
    "summarize_outcomes",
]
