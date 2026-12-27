"""Prefect flow/task helpers for DataSentinel.

Prefect is an optional dependency (``pip install 'datasentinel-integrations-prefect[prefect]'``).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from datasentinel import DataSentinelError
from datasentinel.contracts_helpers import ContractCheckFailedError
from datasentinel.contracts_helpers import run_contract_checks as _run_contract_checks


def run_contract_check(
    *,
    contract_id: str | None = None,
    contract_name: str | None = None,
    asset_name: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    client: Any = None,
    timeout_seconds: float = 300.0,
    fail_on_check_failure: bool = True,
) -> dict[str, Any]:
    """Run a contract and raise ``ContractCheckFailedError`` on failed checks."""
    return _run_contract_checks(
        base_url=base_url,
        api_key=api_key,
        client=client,
        contract_id=contract_id,
        contract_name=contract_name,
        asset_name=asset_name,
        timeout_seconds=timeout_seconds,
        fail_on_check_failure=fail_on_check_failure,
    )


def datasentinel_check_task(
    name: str = "datasentinel_contract_check", retries: int = 0, **task_kwargs: Any
) -> Callable[..., Any]:
    """Return a Prefect ``@task`` wrapping ``run_contract_check``."""
    try:
        import importlib

        task = importlib.import_module("prefect").task
    except ImportError as exc:  # pragma: no cover - requires optional Prefect install
        raise DataSentinelError(
            "Prefect is not installed. Install the optional extra: "
            "pip install 'datasentinel-integrations-prefect[prefect]'"
        ) from exc

    @task(name=name, retries=retries, **task_kwargs)  # type: ignore[misc]
    def _datasentinel_contract_check(**kwargs: Any) -> dict[str, Any]:
        return run_contract_check(**kwargs)

    return _datasentinel_contract_check


__all__ = [
    "ContractCheckFailedError",
    "datasentinel_check_task",
    "run_contract_check",
]
