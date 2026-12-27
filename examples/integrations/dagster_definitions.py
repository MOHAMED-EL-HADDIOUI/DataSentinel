"""Example Dagster asset checks backed by DataSentinel contracts.

Install: pip install 'datasentinel-integrations-dagster[dagster]'
Configure DATASENTINEL_URL and DATASENTINEL_API_KEY in the Dagster environment.
"""

from __future__ import annotations

import os

from dagster import AssetCheckResult, Definitions, asset, asset_check
from datasentinel_integrations_dagster import run_asset_check, to_dagster_asset_check_result


@asset
def orders() -> None:
    """Placeholder asset whose quality is verified by DataSentinel."""


@asset_check(asset=orders)
def orders_contract_check() -> AssetCheckResult:
    outcome = run_asset_check(
        contract_name="orders",
        asset_name="orders.csv",
        base_url=os.environ["DATASENTINEL_URL"],
        api_key=os.environ["DATASENTINEL_API_KEY"],
    )
    return to_dagster_asset_check_result(outcome)


defs = Definitions(assets=[orders], asset_checks=[orders_contract_check])
