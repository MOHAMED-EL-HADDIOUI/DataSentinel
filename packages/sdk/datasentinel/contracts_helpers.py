"""Helpers for matching local YAML contracts to server-side assets and contracts."""

from __future__ import annotations

from typing import Any

from datasentinel.client import DataSentinelClient
from datasentinel.errors import DataSentinelError
from datasentinel.models import Contract, Run


class ContractCheckFailedError(DataSentinelError):
    """Raised by orchestration helpers when a contract run reports failed checks or errors."""

    def __init__(self, message: str, *, outcome: dict[str, Any]) -> None:
        super().__init__(message)
        self.outcome = outcome


def ensure_contract(client: DataSentinelClient, yaml_text: str, name: str = "default") -> Contract:
    """Create or version a server contract so it matches ``yaml_text``.

    The contract's ``asset.source`` / ``asset.name`` are resolved against the
    server's registered sources and discovered assets.
    """
    from datasentinel_contracts import dump_contract_json, parse_contract_yaml

    spec = parse_contract_yaml(yaml_text)
    sources = client.sources.list(limit=200).items
    source = next((s for s in sources if s.name == spec.asset.source), None)
    if source is None:
        raise DataSentinelError(
            f"Source '{spec.asset.source}' not found on server. Register it and run discovery first."
        )
    matches = [
        a
        for a in client.assets.list(q=spec.asset.name, limit=200).items
        if a.qualified_name == spec.asset.name and a.data_source_id == source.id
    ]
    if not matches:
        raise DataSentinelError(
            f"Asset '{spec.asset.name}' not found in source '{spec.asset.source}'. Run discovery first."
        )
    asset = matches[0]
    existing = [
        c for c in client.contracts.list(asset_id=asset.id, limit=200).items if c.name == name
    ]
    wanted = dump_contract_json(spec)
    if not existing:
        return client.contracts.create(asset.id, name, yaml_text)
    contract = existing[0]
    current_spec = contract.current.spec_json if contract.current else None
    if current_spec != wanted:
        contract = client.contracts.update(contract.id, yaml_text)
    return contract


def run_contract_and_report(
    client: DataSentinelClient, contract_id: str, timeout: float = 180.0
) -> Run:
    accepted = client.contracts.start_run(contract_id)
    return client.runs.wait(accepted.run_id, timeout=timeout)


def resolve_contract(
    client: DataSentinelClient,
    *,
    contract_id: str | None = None,
    contract_name: str | None = None,
    asset_name: str | None = None,
) -> Contract:
    """Find a contract by id, or by name (optionally scoped to an asset qualified name)."""
    if contract_id:
        return client.contracts.get(contract_id)
    if not contract_name:
        raise DataSentinelError("Provide either contract_id or contract_name")
    asset_id: str | None = None
    if asset_name:
        asset = client.assets.find_by_name(asset_name)
        if asset is None:
            raise DataSentinelError(f"Asset '{asset_name}' not found on the server")
        asset_id = asset.id
    matches = [
        c
        for c in client.contracts.list(asset_id=asset_id, limit=200).items
        if c.name == contract_name
    ]
    if not matches:
        scope = f" for asset '{asset_name}'" if asset_name else ""
        raise DataSentinelError(f"Contract '{contract_name}' not found{scope}")
    if len(matches) > 1:
        raise DataSentinelError(
            f"Multiple contracts named '{contract_name}' exist; specify asset_name or contract_id"
        )
    return matches[0]


def execute_contract_checks(
    client: DataSentinelClient,
    contract: Contract,
    *,
    timeout_seconds: float = 300.0,
    poll_interval: float = 0.5,
) -> dict[str, Any]:
    """Start a validation run, wait for completion and summarize its check results."""
    if contract.status != "ACTIVE":
        raise DataSentinelError(
            f"Contract '{contract.name}' is disabled; enable it before running checks"
        )
    accepted = client.contracts.start_run(contract.id)
    run = client.runs.wait(accepted.run_id, timeout=timeout_seconds, poll_interval=poll_interval)
    results = client.runs.results(run.id)
    summary = dict(run.summary_json or {})
    ok = (
        run.status == "SUCCEEDED"
        and int(summary.get("failed", 0)) == 0
        and int(summary.get("errors", 0)) == 0
    )
    return {
        "ok": ok,
        "passed": ok,
        "contract_id": contract.id,
        "contract_name": contract.name,
        "run_id": run.id,
        "status": run.status,
        "summary": summary,
        "error_code": run.error_code,
        "error_message": run.error_message,
        "results": [r.model_dump(mode="json") for r in results],
    }


def run_contract_checks(
    base_url: str | None = None,
    api_key: str | None = None,
    *,
    client: DataSentinelClient | None = None,
    contract_id: str | None = None,
    contract_name: str | None = None,
    asset_name: str | None = None,
    timeout_seconds: float = 300.0,
    poll_interval: float = 0.5,
    fail_on_check_failure: bool = True,
    cookies: dict[str, str] | None = None,
    csrf_token: str | None = None,
) -> dict[str, Any]:
    """Run a DataSentinel contract from an orchestrator (Airflow, Dagster, Prefect, CI).

    Returns an outcome dictionary with ``ok``/``passed``, ``run_id``, ``status``,
    ``summary`` and per-check ``results``. Raises ``ContractCheckFailedError``
    when checks fail and ``fail_on_check_failure`` is True.
    """
    owns_client = client is None
    active = client or DataSentinelClient(
        base_url or "http://localhost:8000", api_key, cookies=cookies, csrf_token=csrf_token
    )
    try:
        contract = resolve_contract(
            active, contract_id=contract_id, contract_name=contract_name, asset_name=asset_name
        )
        outcome = execute_contract_checks(
            active, contract, timeout_seconds=timeout_seconds, poll_interval=poll_interval
        )
    finally:
        if owns_client:
            active.close()
    if fail_on_check_failure and not outcome["ok"]:
        if outcome["status"] == "SUCCEEDED":
            summary = outcome["summary"]
            message = (
                f"DataSentinel contract '{outcome['contract_name']}' failed: "
                f"{summary.get('failed', 0)} failed, {summary.get('errors', 0)} errors "
                f"(run {outcome['run_id']})"
            )
        else:
            message = (
                f"DataSentinel run {outcome['run_id']} ended {outcome['status']}: "
                f"{outcome.get('error_code') or ''} {outcome.get('error_message') or ''}".strip()
            )
        raise ContractCheckFailedError(message, outcome=outcome)
    return outcome
