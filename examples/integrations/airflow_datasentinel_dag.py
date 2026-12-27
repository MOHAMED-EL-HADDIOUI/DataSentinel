"""Example Airflow DAG that runs DataSentinel contract checks as a task.

Create an Airflow Connection ``datasentinel_default`` (schema ``http``, host ``localhost``,
port ``8000``, password = DataSentinel API key) and install the integration:
    pip install 'datasentinel-integrations-airflow[airflow]'
"""

from __future__ import annotations

from datetime import datetime

from airflow import DAG
from airflow.providers.standard.operators.python import PythonOperator
from datasentinel_integrations_airflow import run_contract_checks_from_connection

with DAG(
    dag_id="warehouse_quality_gate",
    start_date=datetime(2026, 1, 1),
    schedule="0 2 * * *",
    catchup=False,
) as dag:
    orders_checks = PythonOperator(
        task_id="datasentinel_orders_checks",
        python_callable=run_contract_checks_from_connection,
        op_kwargs={
            "connection_id": "datasentinel_default",
            "contract_name": "orders",
            "asset_name": "orders.csv",
            "timeout_seconds": 300,
        },
    )

    revenue_checks = PythonOperator(
        task_id="datasentinel_daily_revenue_checks",
        python_callable=run_contract_checks_from_connection,
        op_kwargs={
            "connection_id": "datasentinel_default",
            "contract_name": "daily-revenue",
            "asset_name": "main.daily_revenue",
            "timeout_seconds": 300,
        },
    )

    orders_checks >> revenue_checks
