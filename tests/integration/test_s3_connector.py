from __future__ import annotations

import socket
from collections.abc import Iterator

import boto3
import pytest
from moto.server import ThreadedMotoServer

from tests.integration.conftest import discover_and_run
from tests.integration.helpers import ApiClient, WorkerHarness

pytestmark = pytest.mark.integration

YAML = """\
version: 1
asset:
  source: s3-warehouse
  name: orders.csv
checks:
  - id: orders-not-null
    type: not_null
    column: order_id
    severity: critical
  - id: orders-customer-ref
    type: referential_integrity
    column: customer_id
    references_asset: customers.csv
    references_column: id
    allow_null: true
    severity: error
"""


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture()
def s3_endpoint() -> Iterator[str]:
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=_free_port(), verbose=False)
    server.start()
    host, port = server.get_host_and_port()
    endpoint = f"http://{host}:{port}"
    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id="test-access-key",
        aws_secret_access_key="test-secret-key",
        region_name="us-east-1",
    )
    client.create_bucket(Bucket="integration-bkt")
    client.put_object(
        Bucket="integration-bkt",
        Key="data/customers.csv",
        Body=b"id,full_name\n1,Ada\n2,Ben\n",
    )
    client.put_object(
        Bucket="integration-bkt",
        Key="data/orders.csv",
        Body=b"order_id,customer_id,status,total_amount\n1,1,paid,10.0\n2,999,pending,20.0\n,2,paid,30.0\n",
    )
    yield endpoint
    server.stop()


def test_s3_source_discovery_and_contract_run(
    owner: ApiClient, worker: WorkerHarness, s3_endpoint: str
) -> None:
    created = owner.post(
        "/api/v1/data-sources",
        json={
            "name": "s3-warehouse",
            "type": "s3",
            "config_safe": {
                "bucket": "integration-bkt",
                "prefix": "data/",
                "region": "us-east-1",
                "endpoint_url": s3_endpoint,
            },
            "secret": {
                "access_key_id": "test-access-key",
                "secret_access_key": "test-secret-key",
            },
        },
    )
    assert created.status_code == 201, created.text
    source = created.json()
    assert "test-secret-key" not in created.text
    tested = owner.post(f"/api/v1/data-sources/{source['id']}/test")
    assert tested.status_code == 200 and tested.json()["ok"] is True, tested.text

    discover_and_run(owner, worker, source["id"])
    assets = {
        a["qualified_name"]: a
        for a in owner.get("/api/v1/assets").json()["items"]
        if a["data_source_id"] == source["id"]
    }
    assert set(assets) == {"customers.csv", "orders.csv"}
    orders = assets["orders.csv"]

    contract = owner.post(
        "/api/v1/contracts",
        json={"asset_id": orders["id"], "name": "s3-orders", "yaml": YAML},
    )
    assert contract.status_code == 201, contract.text
    accepted = owner.post(f"/api/v1/contracts/{contract.json()['id']}/runs")
    assert accepted.status_code == 202
    worker.drain()
    run = owner.get(f"/api/v1/runs/{accepted.json()['run_id']}").json()
    assert run["status"] == "SUCCEEDED", run
    results = {
        r["check_key"]: r
        for r in owner.get(f"/api/v1/runs/{accepted.json()['run_id']}/results").json()["items"]
    }
    assert results["orders-not-null"]["status"] == "FAILED"
    assert results["orders-customer-ref"]["status"] == "FAILED"
    assert results["orders-customer-ref"]["observed_json"]["orphan_count"] == 1
    assert "test-secret-key" not in str(results)
    incidents = owner.get("/api/v1/incidents", params={"state": "OPEN"}).json()["items"]
    assert {i["check_key"] for i in incidents} >= {"orders-not-null", "orders-customer-ref"}
