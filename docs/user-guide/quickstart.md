# First 10 minutes with DataSentinel

This tutorial assumes the local stack is running and the demo workspace is seeded (see the README quick start):

```bash
docker compose up -d postgres valkey
uv run alembic upgrade head
# API, worker, beat and web are running (scripts/dev-services.sh start all; scripts/web-services.sh restart --build)
uv run python examples/generate_sample_data.py
uv run python scripts/load_demo_postgres.py
uv run python scripts/seed_demo.py --with-postgres
```

Open <http://localhost:3000> and sign in with `demo@datasentinel.local` / `datasentinel-demo`.

## 1. Explore the control room

The **Overview** shows real persisted state: asset health distribution, active incidents by severity, 14-day check outcomes, recent runs, and assets that have not been validated recently. The demo contains intentional defects in `orders.csv` and `analytics.orders`, so you will see critical/error incidents immediately.

## 2. Inspect an asset

Go to **Data Assets** and open `orders.csv`:
- **Overview** — schema columns and types, metadata, lineage context (an OpenLineage-shaped event links `orders.csv` and `customers.csv` through the `nightly_revenue` job to `main.daily_revenue`). Use **Edit metadata** to curate owner, tags and description (audited, `assets:write`; contracts can still copy their `asset` block on save).
- **Profile** — click **Run profile** (FULL or SAMPLE). Explore column statistics and the distribution histogram. Try a sampled run to see the **APPROXIMATE · SAMPLE n%** labelling and note. Top values stay off unless you opt in.
- **History** — profile runs and schema snapshots are stored over time; a new snapshot is only written when the schema fingerprint changes.
- **Baselines** — after a few validation runs of an anomaly check, the rolling median/MAD state appears here.

## 3. Test a source and discover assets

Open **Data Sources** and press **Discover** on `files` (CSV in `examples/sample-data`). The request returns a queued run; the outbox publisher hands it to the Celery worker, which discovers `orders.csv` and `customers.csv` and reports `discovered/created/updated/schema_changes`. Press **Test** to see connection latency.

Add a new source of your own (for example another folder copied into `examples/sample-data` or `/tmp/datasentinel`, or a PostgreSQL database with a read-only role).

## 4. Author and run a contract

Open **Contracts & Checks → orders**:
- Inspect the 12 versioned checks, their rule descriptions, severities and configuration chips.
- Click **Run checks** — you are taken to the run page where evidence appears as soon as the worker finishes. Failed checks show observed aggregates vs expected thresholds; expand **Observed / expected** for each result.
- Open **Edit & validate**, remove the extra YAML lines or change a rule option, press **Validate draft** to see live validation, then **Save as v2**. Version history is immutable and runs retain their version reference.

Create a contract from scratch with **New contract**: pick an asset, edit the starter YAML in the editor, validate and publish.

## 5. Work an incident

Open **Incidents**:
- Incidents deduplicate per asset + check. Running the same failing contract again increments `occurrences` and adds a `RECURRED` event without creating duplicates or spamming notifications.
- **Acknowledge** with an optional note; **Resolve** requires a note. Both actions are recorded on the timeline and in the audit log.
- If you fix the data (or contract) and a later run passes, the incident auto-resolves with an `AUTO_RESOLVED` event and asset health returns to healthy.

## 6. Anomaly warm-up → detection → recovery

1. Create a contract on a small CSV asset with a `row_count_anomaly` check (`min_history: 4`, `lookback_runs: 14`, `sensitivity: 3.5`).
2. Run the contract 4 times with a stable row count. Results pass with `warmup: true` and `warmup_remaining` counting down — no alerts.
3. Run again with varying stable counts (e.g. 10, 12, 11, 10, 12) — results pass with a real baseline.
4. Add many rows to the CSV (e.g. 60 rows) and run again — the check fails with `is_anomaly: true`, score, bounds and baseline version; an incident opens.
5. Restore the row count and run — the check passes and the incident auto-resolves.

## 7. Notifications

Go to **Settings → Notifications**, add a webhook channel (for local receivers, set `DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS=true`). Add an optional HMAC signing secret; requests carry `X-DataSentinel-Signature: sha256=<hmac>` over the raw body and `X-DataSentinel-Event: incident.opened`. Use **Test** to send a sample payload. Deliveries retry transient failures (5xx/408/429) up to three attempts with backoff; 4xx responses and missing SMTP configuration fail permanently with a safe message. The delivery log shows attempts, status and last error. Settings → Notifications → **Recent deliveries** shows one row per delivery attempt with safe error text. Failed deliveries have a **Retry** action that requeues them durably (`POST /api/v1/notification-deliveries/{id}/retry`). Use **Edit** to rename a channel, change its destination/recipients or enable/disable it; leave the secret field blank to keep the stored secret, enter a new value to rotate it, or tick **Remove stored secret** for optional webhook/Slack/Teams secrets. Concurrent edits are detected by channel `version` (`409` tells the editor to refresh). Stored secrets are never returned by the API or shown in the audit log.

## 8. Lineage & integrations

Open **Integrations → OpenLineage**, edit the sample event to reference an existing asset’s `namespace` (`<source.type>://<source.name>`, e.g. `csv://files`) and `name`, and send it. Go to **Lineage**, focus the asset, pan/zoom, click nodes and switch to the **Table fallback**. Import `examples/dbt/manifest.json` and `examples/dbt/run_results.json` on the dbt tab.

## 9. CLI & offline checks

In the repository root:

```bash
datasentinel init --server http://127.0.0.1:8000
datasentinel login --email demo@datasentinel.local --password datasentinel-demo
datasentinel doctor
datasentinel source list
datasentinel discover files --wait
datasentinel profile orders.csv --strategy FULL --wait
datasentinel assets update orders.csv --owner data-platform --tags finance,critical
datasentinel contract validate examples/contracts/orders.yml
datasentinel check examples/contracts/orders.yml --name orders --wait   # exit code 1 when checks fail
datasentinel incidents list --state OPEN
datasentinel notifications list
datasentinel notifications update oncall-webhook --url https://example.test/hook --secret-env DS_WEBHOOK_SECRET
datasentinel notifications test oncall-webhook

# No server or credentials needed for offline deterministic checks:
datasentinel check examples/contracts/customers.yml --offline --source-type csv \
  --source-path examples/sample-data/customers.csv
```

## 10. Operate it

- Worker health and queue depth: Prometheus `/system/metrics` (`datasentinel_queue_depth`, `datasentinel_runs_total`, `datasentinel_checks_total`, `datasentinel_notifications_total`).
- Stop a worker mid-run and restart it: a heartbeat-based recovery task requeues the run (or times it out after max attempts).
- See [`docs/operations/runbook.md`](../operations/runbook.md) for backups, restore, upgrades and troubleshooting.
