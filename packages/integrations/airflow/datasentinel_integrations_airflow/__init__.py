"""Apache Airflow integration helpers for DataSentinel.

Airflow itself is an optional dependency (``pip install 'datasentinel-integrations-airflow[airflow]'``).
The connection helper imports Airflow lazily so the package works in CI environments
that only validate DAG code or call the pure helper with explicit ``base_url``/``api_key``.
"""

from __future__ import annotations

from typing import Any

from datasentinel import DataSentinelError
from datasentinel.contracts_helpers import ContractCheckFailedError
from datasentinel.contracts_helpers import run_contract_checks as _run_contract_checks


def airflow_connection_config(connection_id: str) -> tuple[str, str | None]:
    """Resolve (base_url, api_key) from an Airflow Connection.

    Store the DataSentinel URL in ``schema``/``host``/``port`` and an API key in the
    connection password (or ``extra.api_key``). Never hard-code keys in DAG files.
    """
    try:
        import importlib

        BaseHook = importlib.import_module("airflow.hooks.base").BaseHook
    except ImportError as exc:  # pragma: no cover - requires optional Airflow install
        raise DataSentinelError(
            "Apache Airflow is not installed. Install the optional extra: "
            "pip install 'datasentinel-integrations-airflow[airflow]'"
        ) from exc
    conn = BaseHook.get_connection(connection_id)
    return connection_attrs_to_config(conn)


def connection_attrs_to_config(conn: Any) -> tuple[str, str | None]:
    """Pure mapping from Airflow Connection attributes to (base_url, api_key).

    Separated from the Airflow import so the parsing rules can be unit-tested
    without installing Airflow. ``conn`` only needs ``host``, ``schema``,
    ``port``, ``password`` and ``extra_dejson`` attributes (duck-typed).
    """
    host = str(getattr(conn, "host", "") or "")
    schema = str(getattr(conn, "schema", "") or "http")
    port = getattr(conn, "port", None)
    if "://" in host:
        base_url = host.rstrip("/")
    else:
        base_url = f"{schema}://{host or 'localhost'}" + (f":{port}" if port else "")
    extra = getattr(conn, "extra_dejson", None)
    extra_dict = extra if isinstance(extra, dict) else {}
    api_key = getattr(conn, "password", None) or extra_dict.get("api_key")
    return base_url, str(api_key) if api_key else None


def run_contract_checks(
    connection_id: str | None = None,
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    contract_id: str | None = None,
    contract_name: str | None = None,
    asset_name: str | None = None,
    timeout_seconds: float = 300.0,
    fail_on_check_failure: bool = True,
    client: Any = None,
) -> dict[str, Any]:
    """Run a DataSentinel contract; raises ContractCheckFailedError when checks fail.

    Call this from a plain ``PythonOperator``/``@task`` in an Airflow DAG so the task
    fails (and can trigger Airflow retries/alerts) when DataSentinel checks fail.
    """
    if connection_id is not None:
        conn_url, conn_key = airflow_connection_config(connection_id)
        base_url = base_url or conn_url
        api_key = api_key or conn_key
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


def run_contract_checks_from_connection(connection_id: str, **kwargs: Any) -> dict[str, Any]:
    """Airflow callable: ``run_contract_checks_from_connection('datasentinel_default', contract_name='orders', ...)``."""
    return run_contract_checks(connection_id=connection_id, **kwargs)


__all__ = [
    "ContractCheckFailedError",
    "airflow_connection_config",
    "connection_attrs_to_config",
    "run_contract_checks",
    "run_contract_checks_from_connection",
]
