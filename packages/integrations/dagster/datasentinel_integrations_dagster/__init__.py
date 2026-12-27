"""Dagster asset-check helpers for DataSentinel.

Dagster is an optional dependency (``pip install 'datasentinel-integrations-dagster[dagster]'``).
"""

from __future__ import annotations

from typing import Any

from datasentinel import DataSentinelError
from datasentinel.contracts_helpers import ContractCheckFailedError
from datasentinel.contracts_helpers import run_contract_checks as _run_contract_checks


def run_asset_check(
    *,
    contract_id: str | None = None,
    contract_name: str | None = None,
    asset_name: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    client: Any = None,
    timeout_seconds: float = 300.0,
) -> dict[str, Any]:
    """Execute a DataSentinel contract and return a Dagster-friendly outcome dictionary.

    Returns ``{"ok": bool, "run_id": ..., "status": ..., "summary": ..., "results": [...]}``.
    Infrastructure errors raise; failing checks are reported through ``ok=False`` so the
    wrapping ``@asset_check`` can return a failed ``AssetCheckResult`` with metadata.
    """
    return _run_contract_checks(
        base_url=base_url,
        api_key=api_key,
        client=client,
        contract_id=contract_id,
        contract_name=contract_name,
        asset_name=asset_name,
        timeout_seconds=timeout_seconds,
        fail_on_check_failure=False,
    )


run_contract_check = run_asset_check


def to_dagster_asset_check_result(outcome: dict[str, Any]) -> Any:
    """Convert a ``run_asset_check`` outcome to ``dagster.AssetCheckResult``."""
    try:
        import importlib

        dagster = importlib.import_module("dagster")
        AssetCheckResult = dagster.AssetCheckResult
        MetadataValue = dagster.MetadataValue
    except ImportError as exc:  # pragma: no cover - requires optional Dagster install
        raise DataSentinelError(
            "Dagster is not installed. Install the optional extra: "
            "pip install 'datasentinel-integrations-dagster[dagster]'"
        ) from exc
    summary = outcome.get("summary") or {}
    return AssetCheckResult(
        passed=bool(outcome.get("ok")),
        metadata={
            "contract": MetadataValue.text(
                str(outcome.get("contract_name") or outcome.get("contract_id"))
            ),
            "run_id": MetadataValue.text(str(outcome.get("run_id"))),
            "status": MetadataValue.text(str(outcome.get("status"))),
            "failed_checks": MetadataValue.int(int(summary.get("failed", 0))),
            "errors": MetadataValue.int(int(summary.get("errors", 0))),
        },
    )


__all__ = [
    "ContractCheckFailedError",
    "run_asset_check",
    "run_contract_check",
    "to_dagster_asset_check_result",
]
