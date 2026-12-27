"""Seed a local DataSentinel instance with the sample sources, contracts and lineage.

Usage:
  uv run python scripts/seed_demo.py --server http://127.0.0.1:8000 \
      --email demo@datasentinel.local --password datasentinel-demo

The script is safe to re-run: it logs in when the workspace already exists and
reuses sources/assets/contracts when their names already match.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from datasentinel import APIConnectionError, APIError, DataSentinelClient
from datasentinel.contracts_helpers import ensure_contract, run_contract_and_report

ROOT = Path(__file__).resolve().parent.parent
CONTRACTS = ROOT / "examples" / "contracts"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", default="http://127.0.0.1:8000")
    parser.add_argument("--email", default="demo@datasentinel.local")
    parser.add_argument("--password", default="datasentinel-demo")
    parser.add_argument("--org-name", default="DataSentinel Demo")
    parser.add_argument("--display-name", default="Demo Admin")
    parser.add_argument("--wait-timeout", type=float, default=180.0)
    parser.add_argument(
        "--with-postgres",
        action="store_true",
        help="Also register the demo PostgreSQL source 'warehouse'",
    )
    parser.add_argument("--pg-host", default="localhost")
    parser.add_argument("--pg-port", type=int, default=5432)
    parser.add_argument("--pg-database", default="demo_source")
    parser.add_argument("--pg-user", default="datasentinel")
    parser.add_argument("--pg-password", default="datasentinel")
    args = parser.parse_args()

    with DataSentinelClient(args.server) as client:
        status = client.auth.bootstrap_status()
        if not status["bootstrapped"]:
            client.auth.bootstrap(args.org_name, args.email, args.display_name, args.password)
            print(f"Bootstrapped workspace '{args.org_name}' with owner {args.email}")
        else:
            if client.auth.login(args.email, args.password) is None:  # pragma: no cover
                print("Login failed", file=sys.stderr)
                return 2
            print(f"Signed in as {args.email}")

        existing_sources = {s.name: s for s in client.sources.list(limit=200).items}
        source_defs = [
            ("files", "csv", {"path": "examples/sample-data"}, None),
            ("parquet_files", "parquet", {"path": "examples/sample-data"}, None),
            ("clickstream", "jsonl", {"path": "examples/sample-data"}, None),
            ("analytics", "duckdb", {"path": "examples/sample-data/analytics.duckdb"}, None),
            ("support", "sqlite", {"path": "examples/sample-data/support.sqlite"}, None),
        ]
        for name, stype, config, secret in source_defs:
            if name in existing_sources:
                print(f"source {name}: exists")
                continue
            source = client.sources.create(name, stype, config, secret)
            print(f"source {name}: created ({source.id})")
        if args.with_postgres and "warehouse" not in existing_sources:
            source = client.sources.create(
                "warehouse",
                "postgres",
                {
                    "host": args.pg_host,
                    "port": args.pg_port,
                    "database": args.pg_database,
                    "user": args.pg_user,
                    "sslmode": "prefer",
                },
                {"password": args.pg_password},
            )
            print(f"source warehouse: created ({source.id})")

        for source in client.sources.list(limit=200).items:
            result = client.sources.test(source.id)
            print(
                f"source {source.name}: test {'OK' if result.ok else 'FAILED'} - {result.message}"
            )
            if not result.ok:
                return 3
            accepted = client.sources.discover(source.id)
            run = client.runs.wait(accepted.run_id, timeout=args.wait_timeout)
            print(f"source {source.name}: discovery {run.status} {run.summary_json}")
            if run.status != "SUCCEEDED":
                print(run.error_code, run.error_message, file=sys.stderr)
                return 3

        contracts = [
            ("orders", CONTRACTS / "orders.yml"),
            ("customers", CONTRACTS / "customers.yml"),
            ("events", CONTRACTS / "events.yml"),
            ("clicks", CONTRACTS / "clicks.yml"),
            ("daily-revenue", CONTRACTS / "daily_revenue.yml"),
            ("support-tickets", CONTRACTS / "support_tickets.yml"),
        ]
        if args.with_postgres or "warehouse" in {
            s.name for s in client.sources.list(limit=200).items
        }:
            contracts.append(("warehouse-orders", CONTRACTS / "warehouse_orders.yml"))
        for contract_name, path in contracts:
            contract = ensure_contract(client, path.read_text(), contract_name)
            run = run_contract_and_report(client, contract.id, timeout=args.wait_timeout)
            print(f"contract {contract_name}: run {run.status} {run.summary_json}")
            if run.status != "SUCCEEDED":
                print(run.error_code, run.error_message, file=sys.stderr)
                return 3

        # Profile demo assets: one exact FULL profile and one approximate SAMPLE profile.
        for profile_asset, profile_options in (
            ("orders.csv", {"strategy": "FULL"}),
            ("events.parquet", {"strategy": "SAMPLE", "sample_percent": 25.0}),
        ):
            asset = client.assets.find_by_name(profile_asset)
            if asset is None:
                continue
            accepted = client.assets.start_profile_run(asset.id, **profile_options)
            run = client.runs.wait(accepted.run_id, timeout=args.wait_timeout)
            print(f"profile {profile_asset}: run {run.status} {run.summary_json}")
            if run.status != "SUCCEEDED":
                print(run.error_code, run.error_message, file=sys.stderr)
                return 3

        # OpenLineage-shaped event linking CSV inputs to a job and daily_revenue output.
        event = {
            "eventType": "COMPLETE",
            "eventTime": datetime.now(UTC).isoformat(),
            "run": {"runId": "demo-nightly-revenue-" + datetime.now(UTC).strftime("%Y%m%d")},
            "job": {"namespace": "demo://pipeline", "name": "nightly_revenue"},
            "inputs": [
                {"namespace": "csv://files", "name": "orders.csv"},
                {"namespace": "csv://files", "name": "customers.csv"},
            ],
            "outputs": [{"namespace": "duckdb://analytics", "name": "main.daily_revenue"}],
            "producer": "https://datasentinel.example/demo-seed",
        }
        result = client.lineage.ingest_openlineage(event)
        print(f"lineage: accepted event ({result['edges_touched']} edges)")

        # dbt sample manifest + run_results (lineage and test-result ingestion).
        dbt_manifest = json.loads((ROOT / "examples" / "dbt" / "manifest.json").read_text())
        dbt_results = json.loads((ROOT / "examples" / "dbt" / "run_results.json").read_text())
        dbt = client.lineage.ingest_dbt(dbt_manifest, dbt_results)
        print(
            f"dbt: {dbt['nodes']} nodes, {dbt['edges']} edges, "
            f"{dbt.get('test_results', {}).get('total', 0)} test(s), run {dbt.get('run_id')}"
        )
        return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except APIError as exc:
        print(f"API error {exc.status_code} {exc.code}: {exc.message}", file=sys.stderr)
        for err in exc.field_errors:
            print("  ", err, file=sys.stderr)
        raise SystemExit(2 if exc.status_code < 500 else 3) from None
    except APIConnectionError as exc:
        print(f"Connection error: {exc}", file=sys.stderr)
        raise SystemExit(3) from None
