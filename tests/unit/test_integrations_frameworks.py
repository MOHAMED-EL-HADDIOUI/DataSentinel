from __future__ import annotations

import importlib.util
from typing import Any

import pytest

from datasentinel import ContractCheckFailedError, DataSentinelError, run_contract_checks
from datasentinel.contracts_helpers import resolve_contract
from datasentinel.models import Asset, Contract, ContractVersion, Page, Run

pytestmark = pytest.mark.unit


def _contract(cid: str, name: str, *, status: str = "ACTIVE") -> Contract:
    return Contract(
        id=cid,
        asset_id="a1",
        name=name,
        status=status,
        current_version=1,
        current=ContractVersion(id="v1", contract_id=cid, version=1),
    )


def _run(
    *, status: str = "SUCCEEDED", failed: int = 0, errors: int = 0, error_code: str | None = None
) -> Run:
    return Run(
        id="run-1",
        kind="VALIDATION",
        trigger_type="API",
        status=status,
        summary_json={
            "total": failed + errors + 1,
            "passed": 1,
            "failed": failed,
            "errors": errors,
            "skipped": 0,
        },
        error_code=error_code,
        error_message="source unavailable" if error_code else None,
    )


class FakeContracts:
    def __init__(self, contracts: list[Contract]) -> None:
        self.contracts = contracts
        self.started: list[str] = []

    def get(self, contract_id: str) -> Contract:
        for c in self.contracts:
            if c.id == contract_id:
                return c
        raise AssertionError("not found")

    def list(
        self, asset_id: str | None = None, status: str | None = None, limit: int = 50
    ) -> Page[Contract]:
        items = [c for c in self.contracts if asset_id is None or c.asset_id == asset_id]
        return Page[Contract](items=items)

    def start_run(self, contract_id: str) -> Any:
        from datasentinel.models import RunAccepted

        self.started.append(contract_id)
        return RunAccepted(run_id="run-1", status="QUEUED", status_url="/api/v1/runs/run-1")


class FakeAssets:
    def __init__(self) -> None:
        self.by_name = {
            "orders.csv": Asset(id="a1", data_source_id="s1", qualified_name="orders.csv")
        }

    def find_by_name(self, qualified_name: str) -> Asset | None:
        return self.by_name.get(qualified_name)


class FakeRuns:
    def __init__(self, run: Run) -> None:
        self.run = run

    def wait(self, run_id: str, timeout: float = 120.0, poll_interval: float = 0.5) -> Run:
        return self.run

    def results(self, run_id: str) -> list[Any]:
        from datasentinel.models import CheckResult

        return [
            CheckResult(
                id="r1",
                run_id=run_id,
                check_key="orders-id-not-null",
                rule_type="not_null",
                severity="CRITICAL",
                status="FAILED" if self.run.summary_json.get("failed") else "PASSED",
                message="evidence",
            )
        ]


class FakeClient:
    def __init__(self, contracts: list[Contract], run: Run) -> None:
        self.contracts = FakeContracts(contracts)
        self.assets = FakeAssets()
        self.runs = FakeRuns(run)
        self.closed = False

    def close(self) -> None:
        self.closed = True


def test_resolve_contract_by_id_name_and_asset() -> None:
    client = FakeClient(
        [_contract("c1", "orders"), _contract("c2", "customers", status="DISABLED")], _run()
    )
    assert resolve_contract(client, contract_id="c2").name == "customers"  # type: ignore[arg-type]
    assert resolve_contract(client, contract_name="orders", asset_name="orders.csv").id == "c1"  # type: ignore[arg-type]
    with pytest.raises(DataSentinelError, match="Provide either contract_id or contract_name"):
        resolve_contract(client, contract_name=None)  # type: ignore[arg-type]
    with pytest.raises(DataSentinelError, match=r"Asset 'nope\.csv' not found"):
        resolve_contract(client, contract_name="orders", asset_name="nope.csv")  # type: ignore[arg-type]
    with pytest.raises(DataSentinelError, match="Contract 'missing' not found"):
        resolve_contract(client, contract_name="missing")  # type: ignore[arg-type]
    # Ambiguity across assets requires asset_name or contract_id.
    dup = FakeClient([_contract("c1", "orders"), _contract("c2", "orders")], _run())
    with pytest.raises(DataSentinelError, match="Multiple contracts named 'orders'"):
        resolve_contract(dup, contract_name="orders")  # type: ignore[arg-type]


def test_run_contract_checks_success_failure_and_options() -> None:
    ok_client = FakeClient([_contract("c1", "orders")], _run(failed=0))
    outcome = run_contract_checks(client=ok_client, contract_name="orders", asset_name="orders.csv")
    assert outcome["ok"] is True and outcome["passed"] is True
    assert outcome["run_id"] == "run-1" and outcome["contract_name"] == "orders"
    assert outcome["summary"]["failed"] == 0 and outcome["results"][0]["status"] == "PASSED"
    assert ok_client.contracts.started == ["c1"]
    assert ok_client.closed is False  # caller-provided clients are not closed

    fail_client = FakeClient([_contract("c1", "orders")], _run(failed=2, errors=1))
    with pytest.raises(ContractCheckFailedError) as exc:
        run_contract_checks(client=fail_client, contract_id="c1")
    assert "failed: 2 failed, 1 errors" in str(exc.value)
    assert exc.value.outcome["ok"] is False and exc.value.outcome["summary"]["errors"] == 1
    result = run_contract_checks(client=fail_client, contract_id="c1", fail_on_check_failure=False)
    assert result["ok"] is False and result["passed"] is False
    assert result["results"][0]["status"] == "FAILED"

    errored = FakeClient(
        [_contract("c1", "orders")], _run(status="FAILED", error_code="connect_failed")
    )
    with pytest.raises(
        ContractCheckFailedError, match="ended FAILED: connect_failed source unavailable"
    ):
        run_contract_checks(client=errored, contract_id="c1")

    disabled = FakeClient([_contract("c1", "orders", status="DISABLED")], _run())
    with pytest.raises(DataSentinelError, match="disabled"):
        run_contract_checks(client=disabled, contract_id="c1")


def test_airflow_integration_wrapper() -> None:
    from datasentinel_integrations_airflow import run_contract_checks as airflow_run

    client = FakeClient([_contract("c1", "orders")], _run())
    outcome = airflow_run(
        client=client, contract_name="orders", asset_name="orders.csv", fail_on_check_failure=False
    )
    assert outcome["ok"] is True
    failed_client = FakeClient([_contract("c1", "orders")], _run(failed=1))
    with pytest.raises(ContractCheckFailedError):
        airflow_run(client=failed_client, contract_id="c1")
    if importlib.util.find_spec("airflow") is None:
        with pytest.raises(DataSentinelError, match="Apache Airflow is not installed"):
            airflow_run(connection_id="datasentinel_default", contract_name="orders")


def test_dagster_integration_wrapper() -> None:
    from datasentinel_integrations_dagster import run_asset_check, to_dagster_asset_check_result

    client = FakeClient([_contract("c1", "orders")], _run(failed=1))
    outcome = run_asset_check(client=client, contract_name="orders", asset_name="orders.csv")
    assert outcome["ok"] is False and outcome["run_id"] == "run-1"
    ok = run_asset_check(client=FakeClient([_contract("c1", "orders")], _run()), contract_id="c1")
    assert ok["ok"] is True
    if importlib.util.find_spec("dagster") is None:
        with pytest.raises(DataSentinelError, match="Dagster is not installed"):
            to_dagster_asset_check_result(outcome)


def test_prefect_integration_wrapper() -> None:
    from datasentinel_integrations_prefect import datasentinel_check_task, run_contract_check

    ok = run_contract_check(
        client=FakeClient([_contract("c1", "orders")], _run()), contract_id="c1"
    )
    assert ok["ok"] is True
    with pytest.raises(ContractCheckFailedError):
        run_contract_check(
            client=FakeClient([_contract("c1", "orders")], _run(errors=1)), contract_id="c1"
        )
    if importlib.util.find_spec("prefect") is None:
        with pytest.raises(DataSentinelError, match="Prefect is not installed"):
            datasentinel_check_task()


def test_airflow_connection_attrs_parsing() -> None:
    from types import SimpleNamespace

    from datasentinel_integrations_airflow import connection_attrs_to_config

    # Full URL in host wins; trailing slash stripped; password is the key.
    assert connection_attrs_to_config(
        SimpleNamespace(
            host="https://api.example.com/",
            schema="http",
            port=443,
            password="ds_key",
            extra_dejson={},
        )
    ) == ("https://api.example.com", "ds_key")
    # Host/schema/port composition, extra.api_key fallback.
    assert connection_attrs_to_config(
        SimpleNamespace(
            host="api.internal",
            schema="https",
            port=8443,
            password=None,
            extra_dejson={"api_key": "extra-key"},
        )
    ) == ("https://api.internal:8443", "extra-key")
    # Empty host defaults to localhost; no credentials anywhere -> None key.
    assert connection_attrs_to_config(
        SimpleNamespace(host="", schema="", port=None, password="", extra_dejson=None)
    ) == ("http://localhost", None)
    # Non-dict extra is ignored.
    assert connection_attrs_to_config(
        SimpleNamespace(
            host="localhost",
            schema="http",
            port=8000,
            password="pw",
            extra_dejson="not-a-dict",
        )
    ) == ("http://localhost:8000", "pw")
