"""Create a separate PostgreSQL source database (`demo_source`) with sample tables.

Requires the PostgreSQL server from docker-compose (localhost:5432, datasentinel/datasentinel).
Usage: uv run python scripts/load_demo_postgres.py [--host localhost] [--database demo_source]
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "examples" / "sample-data"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=5432)
    parser.add_argument("--user", default="datasentinel")
    parser.add_argument("--password", default="datasentinel")
    parser.add_argument("--database", default="demo_source")
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="Explicitly allow destructive demo-source table reloads on a non-local host",
    )
    args = parser.parse_args()
    if args.host not in {"localhost", "127.0.0.1", "::1"} and not args.allow_remote:
        parser.error(
            "Refusing to modify a non-local PostgreSQL host without --allow-remote; "
            "this demo loader truncates/drops source tables."
        )

    admin = psycopg.connect(
        host=args.host,
        port=args.port,
        user=args.user,
        password=args.password,
        dbname="postgres",
        autocommit=True,
    )
    exists = admin.execute(
        "SELECT 1 FROM pg_database WHERE datname = %s", [args.database]
    ).fetchone()
    if not exists:
        from psycopg import sql

        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(args.database)))
    admin.close()

    conn = psycopg.connect(
        host=args.host,
        port=args.port,
        user=args.user,
        password=args.password,
        dbname=args.database,
        autocommit=True,
    )
    conn.execute("CREATE SCHEMA IF NOT EXISTS analytics")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS analytics.orders (
          order_id INTEGER PRIMARY KEY,
          customer_id INTEGER,
          status TEXT NOT NULL,
          total_amount NUMERIC(10,2) NOT NULL,
          currency CHAR(3) NOT NULL,
          created_at TIMESTAMPTZ NOT NULL,
          shipped_at TIMESTAMPTZ
        )
        """
    )
    conn.execute("TRUNCATE analytics.orders")
    orders = list(csv.DictReader((DATA / "orders.csv").open()))
    next_sentinel = 100000
    for row in orders:
        order_id = int(row["order_id"]) if row["order_id"] else next_sentinel
        if not row["order_id"]:
            next_sentinel += 1
        customer_id = int(row["customer_id"]) if row["customer_id"] else None
        conn.execute(
            "INSERT INTO analytics.orders VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (order_id) DO NOTHING",
            (
                order_id,
                customer_id,
                row["status"],
                float(row["total_amount"]),
                row["currency"],
                row["created_at"],
                row["shipped_at"] or None,
            ),
        )
    conn.execute(
        "CREATE OR REPLACE VIEW analytics.paid_orders AS "
        "SELECT order_id, customer_id, total_amount FROM analytics.orders WHERE status = 'paid'"
    )
    conn.execute("DROP TABLE IF EXISTS public.customers")
    conn.execute(
        "CREATE TABLE public.customers (customer_id INTEGER PRIMARY KEY, country TEXT NOT NULL, "
        "lifetime_value NUMERIC(10,2) NOT NULL)"
    )
    customers = list(csv.DictReader((DATA / "customers.csv").open()))
    for row in customers:
        conn.execute(
            "INSERT INTO public.customers VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
            (int(row["customer_id"]), row["country"], float(row["lifetime_value"])),
        )
    print(
        f"Loaded demo_source.{'analytics.orders'}: "
        f"{conn.execute('SELECT COUNT(*) FROM analytics.orders').fetchone()[0]} orders, "
        f"{conn.execute('SELECT COUNT(*) FROM public.customers').fetchone()[0]} customers"
    )
    conn.close()


if __name__ == "__main__":
    main()
