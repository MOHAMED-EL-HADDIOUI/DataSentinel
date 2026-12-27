"""Example Prefect flow that gates a deployment on DataSentinel contract checks.

Install: pip install 'datasentinel-integrations-prefect[prefect]'
Set DATASENTINEL_URL and DATASENTINEL_API_KEY in the worker environment.
"""

from __future__ import annotations

import os

from datasentinel_integrations_prefect import run_contract_check
from prefect import flow


@flow(name="datasentinel-quality-gate")
def quality_gate() -> dict:
    # Raises ContractCheckFailedError on failed checks, failing the flow run.
    return run_contract_check(
        base_url=os.environ["DATASENTINEL_URL"],
        api_key=os.environ["DATASENTINEL_API_KEY"],
        contract_name="orders",
        asset_name="orders.csv",
        timeout_seconds=300,
    )


if __name__ == "__main__":
    quality_gate()
