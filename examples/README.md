# DataSentinel examples

| Path | What it is |
| --- | --- |
| `generate_sample_data.py` | Deterministic generator for synthetic demo data (uses a fixed seed). |
| `sample-data/orders.csv` | 600 synthetic orders with **intentional defects**: 2 missing order ids, 1 duplicate order id, 1 invalid status, 1 negative amount, 1 missing customer id. |
| `sample-data/customers.csv` | 80 clean synthetic customers (synthetic example.com emails, no real people). |
| `sample-data/events.parquet` | 1,800 synthetic product events. |
| `sample-data/clicks.jsonl` | 120 synthetic web click events. |
| `sample-data/analytics.duckdb` | DuckDB database with `main.daily_revenue` (table) and `main.emea_revenue` (view). |
| `sample-data/support.sqlite` | SQLite database with `support_agents` and `support_tickets` tables (generated, gitignored). |
| `contracts/orders.yml` | 12 checks (schema, uniqueness, validity, freshness, row count, SQL predicate and two anomaly checks) on `orders.csv` — produces 4 real failures/incidents in the demo. |
| `contracts/customers.yml` | 8 checks on `customers.csv` — all pass. |
| `contracts/events.yml` | Parquet contract — all pass. |
| `contracts/clicks.yml` | JSON Lines contract — all pass. |
| `contracts/daily_revenue.yml` | DuckDB contract with anomaly warm-up — all pass. |
| `contracts/support_tickets.yml` | SQLite contract with uniqueness, referential integrity, accepted values, range, date parseability and row count checks — all pass. |
| `contracts/warehouse_orders.yml` | PostgreSQL contract for `warehouse` source / `analytics.orders` — 2 real failures. |
| `openlineage/nightly_revenue_event.json` | Valid OpenLineage-shaped event linking `analytics.orders` + `customers.csv` → `nightly_revenue` → `main.daily_revenue`. |
| `dbt/manifest.json`, `dbt/run_results.json` | Small dbt artifacts (source → two models + one test) for the Integrations page. |

Regenerate sample data any time with:

```bash
uv run python examples/generate_sample_data.py
```

Validate every shipped contract offline (no server needed):

```bash
for f in examples/contracts/*.yml; do uv run datasentinel contract validate "$f"; done
```

Validate and run offline checks against the sample files:

```bash
uv run datasentinel check examples/contracts/customers.yml --offline --source-type csv \
  --source-path examples/sample-data/customers.csv

uv run datasentinel check examples/contracts/events.yml --offline --source-type parquet \
  --source-path examples/sample-data/events.parquet

uv run datasentinel check examples/contracts/daily_revenue.yml --offline --source-type duckdb \
  --source-path examples/sample-data/analytics.duckdb

uv run datasentinel check examples/contracts/support_tickets.yml --offline --source-type sqlite \
  --source-path examples/sample-data/support.sqlite
```

All data in this directory is synthetic.
