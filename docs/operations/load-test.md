# Multi-worker load test

Recorded **2026-12-20** on the local sandbox (same host as the benchmarks: 4 vCPU AMD EPYC, 7.78 GB RAM, Linux 6.18 x86_64).

## Topology

- PostgreSQL 18.7 and Valkey 9 in Docker Compose containers; API Uvicorn single process; Celery beat single process; 1 or 2 Celery **prefork worker processes**, each `--concurrency=2` (so 2 vs 4 task slots). Worker prefetch multiplier is 1 and tasks are claimed idempotently from the outbox queue.
- Workload: contract `orders` on `orders.csv` (12 checks: completeness, uniqueness, validity, range, freshness, SQL predicate, 4 of which fail on the seeded demo data; run `status=SUCCEEDED`). Submitted through the public REST API with a demo-owner session (`POST /api/v1/contracts/{id}/runs`), then polled (`GET /api/v1/runs/{id}` every 0.25 s) until terminal. 120 runs submitted with concurrency 20.
- Script: [`scripts/load_test.py`](../../scripts/load_test.py). Command:
  ```bash
  uv run python scripts/load_test.py --runs 120 --concurrency 20 \
    --contract-name orders --asset-name orders.csv --note "<topology>"
  ```
- Raw reports: [`load-test-results.json`](load-test-results.json). Load tests append real runs to the workspace; reset/reseed the demo database afterwards (see runbook).

## Results (120 runs each, all `SUCCEEDED`, 0 errors)

| Metric | 1 worker process (2 slots) | 2 worker processes (4 slots) | Change |
| --- | ---: | ---: | ---: |
| Wall clock | 18.403 s | 12.298 s | −33.2% |
| Throughput | 6.521 runs/s | 9.758 runs/s | +49.6% |
| Submit latency p50 / p95 | 122.472 / 166.464 ms | 122.691 / 158.095 ms | ~flat |
| End-to-end p50 | 10092.548 ms | 6751.372 ms | |
| End-to-end p95 | 16962.143 ms | 11120.466 ms | |
| End-to-end p99 | 17403.817 ms | 11363.998 ms | |
| Queue wait p50 / p95 | 9484.866 / 16546.36 ms | 6138.694 / 10569.593 ms | |
| Execution duration p50 / p95 | 239.061 / 265.537 ms | 309.097 / 357.329 ms | per-run time rises under CPU contention |
| Checks evaluated | 1440 (passed 960, failed 480, errors 0) | 1440 (passed 960, failed 480, errors 0) | |

## Interpretation

- Doubling worker capacity from 2 to 4 task slots improved sustained throughput from **6.521 to 9.758 runs/s (×1.50)** and cut median end-to-end latency from **10.09 s to 6.75 s** at this burst of 120 runs.
- Scaling is sub-linear because (a) the outbox publisher runs on a 2 s beat tick, adding up to ~2 s of initial queue wait to every burst, (b) each run opens the CSV file repeatedly for its 12 aggregate checks — CPU/disk contention raised per-run execution from ~239 ms to ~309 ms, and (c) submits and polls share the single API process.
- Submit latency stays ~166–158 ms p95 because API handlers only persist + enqueue outbox events; no connector query runs in the request path.
- Sizing guidance: increase worker **replicas** for parallel runs (each process has its own DuckDB/Polars memory footprint; see Compose resource limits: worker 2 CPU / 2 GB). Reduce the outbox publish interval only if lower burst latency matters more than broker load.

## Limitations

- Single-host synthetic test with a small local CSV and a fixed 12-check contract; no network latency to remote source databases and no multi-API-replica test (rate limiter is per API process; use a gateway/Valkey limiter when scaling API replicas).
- The load test measures contract run throughput and API polling latency, not multi-tenant isolation or notification delivery throughput.
