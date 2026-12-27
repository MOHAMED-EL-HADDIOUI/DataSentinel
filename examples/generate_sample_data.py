"""Deterministic sample dataset generator for DataSentinel demos and tests.

Usage: uv run python examples/generate_sample_data.py [--rows 600]
Produces CSV, Parquet, JSONL, DuckDB and SQLite files under examples/sample-data/.
All data is synthetic; no real customer information is included.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent / "sample-data"
RNG = random.Random(20261110)
STATUSES = ["pending", "paid", "shipped", "delivered", "cancelled"]
COUNTRIES = ["DE", "FR", "GB", "NL", "ES", "PL", "SE"]
FIRST = ["Alex", "Sam", "Jordan", "Taylor", "Morgan", "Casey", "Riley", "Jamie"]
LAST = ["Kramer", "Novak", "Silva", "Okafor", "Tanaka", "Muller", "Dubois", "Kowalski"]
EVENT_TYPES = ["page_view", "add_to_cart", "checkout_started", "purchase"]


def generate(rows: int) -> None:
    BASE.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC).replace(microsecond=0)
    start = now - timedelta(days=20)

    # ---- customers.csv ----
    customers: list[dict[str, object]] = []
    for cid in range(1, 81):
        first = RNG.choice(FIRST)
        last = RNG.choice(LAST)
        customers.append(
            {
                "customer_id": cid,
                "full_name": f"{first} {last}",
                "email": f"{first.lower()}.{last.lower()}.{cid}@example.com",
                "country": RNG.choice(COUNTRIES),
                "signup_date": (start - timedelta(days=RNG.randint(10, 700))).date().isoformat(),
                "lifetime_value": round(RNG.uniform(0, 4800), 2),
                "is_active": RNG.choice(["true", "true", "true", "false"]),
            }
        )
    with (BASE / "customers.csv").open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(customers[0].keys()))
        writer.writeheader()
        writer.writerows(customers)

    # ---- orders.csv (includes a few intentional data-quality defects for the demo) ----
    orders: list[dict[str, object]] = []
    for oid in range(1, rows + 1):
        created = start + timedelta(seconds=int((now - start).total_seconds() * (oid / rows)))
        total = round(RNG.uniform(5, 420), 2)
        record: dict[str, object] = {
            "order_id": oid,
            "customer_id": RNG.randint(1, 80),
            "status": RNG.choice(STATUSES),
            "total_amount": total,
            "currency": "EUR",
            "created_at": created.isoformat(),
            "shipped_at": (created + timedelta(hours=RNG.randint(2, 48))).isoformat()
            if RNG.random() < 0.7
            else "",
        }
        orders.append(record)
    # Intentional defects (documented in examples/README.md):
    orders[4]["order_id"] = ""  # NULL-like order_id
    orders[17]["order_id"] = ""  # second missing order_id
    orders[31]["order_id"] = orders[30]["order_id"]  # duplicate order_id
    orders[42]["status"] = "unknown"  # value outside accepted set
    orders[55]["total_amount"] = -12.5  # negative amount
    orders[66]["customer_id"] = ""  # missing customer reference
    with (BASE / "orders.csv").open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(orders[0].keys()))
        writer.writeheader()
        writer.writerows(orders)

    # ---- events.parquet ----
    import pyarrow as pa
    import pyarrow.parquet as pq

    events: list[dict[str, object]] = []
    for eid in range(1, rows * 3 + 1):
        occurred = start + timedelta(
            seconds=int((now - start).total_seconds() * (eid / (rows * 3)))
        )
        events.append(
            {
                "event_id": eid,
                "customer_id": RNG.randint(1, 80),
                "event_type": RNG.choice(EVENT_TYPES),
                "occurred_at": occurred,
                "amount": round(RNG.uniform(0, 250), 2) if RNG.random() < 0.25 else 0.0,
            }
        )
    table = pa.table(
        {
            "event_id": [e["event_id"] for e in events],
            "customer_id": [e["customer_id"] for e in events],
            "event_type": [e["event_type"] for e in events],
            "occurred_at": [e["occurred_at"] for e in events],
            "amount": [e["amount"] for e in events],
        }
    )
    pq.write_table(table, BASE / "events.parquet")

    # ---- clicks.jsonl ----
    with (BASE / "clicks.jsonl").open("w") as fh:
        for cid in range(1, 121):
            clicked = start + timedelta(seconds=int((now - start).total_seconds() * (cid / 120)))
            fh.write(
                json.dumps(
                    {
                        "click_id": cid,
                        "customer_id": RNG.randint(1, 80),
                        "page": RNG.choice(["/", "/pricing", "/docs", "/blog", "/login"]),
                        "clicked_at": clicked.isoformat(),
                        "session_seconds": RNG.randint(2, 900),
                    }
                )
                + "\n"
            )

    # ---- analytics.duckdb ----
    import duckdb

    db_path = BASE / "analytics.duckdb"
    if db_path.exists():
        db_path.unlink()
    conn = duckdb.connect(str(db_path))
    conn.execute(
        "CREATE TABLE main.daily_revenue (day DATE, region VARCHAR, revenue DOUBLE, orders INTEGER)"
    )
    day_rows = []
    for i in range(30):
        day = (now - timedelta(days=29 - i)).date()
        for region in ("emea", "amer", "apac"):
            day_rows.append((day, region, round(RNG.uniform(800, 4200), 2), RNG.randint(15, 140)))
    conn.executemany("INSERT INTO main.daily_revenue VALUES (?, ?, ?, ?)", day_rows)
    conn.execute(
        "CREATE VIEW main.emea_revenue AS SELECT * FROM main.daily_revenue WHERE region = 'emea'"
    )
    conn.close()

    # ---- support.sqlite ----
    import sqlite3

    sqlite_path = BASE / "support.sqlite"
    if sqlite_path.exists():
        sqlite_path.unlink()
    conn = sqlite3.connect(sqlite_path)
    conn.executescript(
        """
        CREATE TABLE support_agents (
            agent_id INTEGER PRIMARY KEY,
            full_name TEXT NOT NULL,
            team TEXT NOT NULL,
            active INTEGER NOT NULL
        );
        CREATE TABLE support_tickets (
            ticket_id INTEGER PRIMARY KEY,
            agent_id INTEGER NOT NULL,
            priority TEXT NOT NULL,
            status TEXT NOT NULL,
            opened_at TIMESTAMP NOT NULL,
            resolution_minutes REAL
        );
        """
    )
    seats = ["billing", "delivery", "platform", "onboarding", "retention", "security"]
    agent_rows = [
        (agent_id, f"{FIRST[agent_id % len(FIRST)]} {LAST[agent_id % len(LAST)]}", team, 1)
        for agent_id, team in enumerate(seats, start=1)
    ]
    conn.executemany("INSERT INTO support_agents VALUES (?, ?, ?, ?)", agent_rows)
    ticket_rows = []
    for ticket_id in range(1, 49):
        opened = start + timedelta(seconds=int((now - start).total_seconds() * (ticket_id / 48)))
        status = RNG.choice(["open", "pending", "resolved", "closed"])
        resolved = status in {"resolved", "closed"}
        ticket_rows.append(
            (
                ticket_id,
                RNG.randint(1, len(agent_rows)),
                RNG.choice(["low", "medium", "high", "urgent"]),
                status,
                opened.isoformat(),
                round(RNG.uniform(5, 720), 1) if resolved else None,
            )
        )
    conn.executemany("INSERT INTO support_tickets VALUES (?, ?, ?, ?, ?, ?)", ticket_rows)
    conn.commit()
    conn.close()
    print(
        f"Generated sample data in {BASE} ({rows} orders, {len(customers)} customers, "
        f"{len(events)} events, {len(agent_rows)} agents, {len(ticket_rows)} tickets)"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=600)
    args = parser.parse_args()
    generate(args.rows)
