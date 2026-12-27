# Profiling benchmarks

DataSentinel profiles at the source with aggregate SQL only. This page records reproducible measurements of the connector profiler (`FULL` strategy unless noted) across DuckDB files, Parquet, CSV and PostgreSQL.

## Methodology

- Script: [`scripts/benchmark_profile.py`](../../scripts/benchmark_profile.py) (run with `uv run python scripts/benchmark_profile.py --sizes 10000,100000,1000000 --postgres --api`).
- Data: synthetic table with 6 columns — `id` (int), `category` (low-cardinality string), `amount` (double), `flag` (boolean), `notes` (string), `created_at` (timestamptz) — generated vectorised inside DuckDB (Parquet/CSV/DuckDB) and PostgreSQL `generate_series` (SQL pushdown).
- Workload: full profile = table count + per-column aggregate queries (counts, distinct counts, min/max, mean/stddev, 5 quantiles for numeric, length stats for strings, 10-bucket histogram for numeric columns).
- Timing: wall clock around `connector.profile(...)`. Memory: process high-water peak RSS (`ru_maxrss`), which is cumulative across rows in one process; the high-water mark rises from ~146 MB at 10K rows to ~399 MB at 1M rows (DuckDB and Polars scans share the same process).
- API latency: 200 warm HTTP iterations per endpoint against a single local Uvicorn process, measured with `httpx` (p50/p95/p99). Contract validation uses `examples/contracts/orders.yml`.

## Environment

- Hardware: 4 vCPU (AMD EPYC), 7.78 GB RAM, Linux 6.18 (x86_64), sandbox VM.
- Software: Python 3.13.5, DuckDB 2.0.1, Polars 2.2.0, PyArrow 26.0.1, SQLAlchemy 2.1.10, PostgreSQL 18.7 (Docker container on the same host), Next.js not involved.
- Run date: 2026-12-20 (includes the optional Polars engine row).

## Profiling results (FULL)

| Engine | Rows | Input size | Elapsed (s) | Peak RSS (MB) | Profiled rows | Exact |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| DuckDB database file | 10,000 | 0.51 MB | 0.028 | 145.6 | 10,000 | yes |
| Parquet via DuckDB scan | 10,000 | 0.14 MB | 0.025 | 145.6 | 10,000 | yes |
| CSV via DuckDB scan | 10,000 | 0.52 MB | 0.141 | 152.8 | 10,000 | yes |
| Parquet via Polars engine | 10,000 | 0.14 MB | 0.032 | 174.3 | 10,000 | yes |
| DuckDB database file | 100,000 | 0.76 MB | 0.043 | 204.7 | 100,000 | yes |
| Parquet via DuckDB scan | 100,000 | 1.36 MB | 0.047 | 204.7 | 100,000 | yes |
| CSV via DuckDB scan | 100,000 | 5.37 MB | 0.279 | 204.7 | 100,000 | yes |
| Parquet via Polars engine | 100,000 | 1.36 MB | 0.039 | 204.7 | 100,000 | yes |
| DuckDB database file | 1,000,000 | 4.51 MB | 0.119 | 348.4 | 1,000,000 | yes |
| Parquet via DuckDB scan | 1,000,000 | 13.61 MB | 0.135 | 348.4 | 1,000,000 | yes |
| CSV via DuckDB scan | 1,000,000 | 54.69 MB | 0.553 | 399.4 | 1,000,000 | yes |
| Parquet via Polars engine | 1,000,000 | 13.61 MB | 0.111 | 399.4 | 1,000,000 | yes |
| Parquet SAMPLE 10% (DuckDB) | 1,000,000 | 13.61 MB | 0.071 | 399.4 | 100,042 (approx) | **no** |
| PostgreSQL SQL pushdown | 10,000 | — | 0.037 | 399.4 | 10,000 | yes |
| PostgreSQL SQL pushdown | 100,000 | — | 0.203 | 399.4 | 100,000 | yes |
| PostgreSQL SQL pushdown | 1,000,000 | — | 3.473 | 399.4 | 1,000,000 | yes |

Notes:
- CSV scans run one independent aggregate query per column/metric, re-reading the file each time — still sub-second at 1M rows on this host.
- PostgreSQL pushdown takes longer at 1M rows because each of the 6 column queries performs exact `COUNT(DISTINCT col)` over 1M rows plus windowed quantiles and the histogram query; the data stays inside PostgreSQL and only tiny aggregate rows cross the wire.
- The optional Polars engine (`engine: polars` on CSV/Parquet file sources) computes all column aggregates in one lazy multi-column scan; on Parquet at 1M rows it matched DuckDB within ~0.02 s and is reported with its own connector label. Aggregates are cross-checked for parity against DuckDB in `tests/contract/test_connectors.py`.
- Sampled profiling executes each aggregate on an independent Bernoulli sample; results are explicitly labelled approximate (`is_exact=false`).

## API metadata latency (warm, single process)

| Endpoint | Iterations | p50 (ms) | p95 (ms) | p99 (ms) | Max (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `GET /api/v1/assets` | 200 | 3.12 | 4.48 | 6.58 | 14.07 |
| `GET /api/v1/runs?limit=20` | 200 | 3.21 | 4.23 | 4.92 | 5.07 |
| `GET /api/v1/incidents` | 200 | 3.14 | 5.07 | 5.76 | 6.0 |
| `GET /api/v1/overview` | 100 | 6.9 | 9.38 | 10.27 | 11.94 |
| `POST /api/v1/contracts/validate` | 100 | 7.4 | 8.45 | 9.32 | 9.91 |

These are far below the v1 targets (API p95 < 300 ms for metadata reads, < 700 ms for metadata writes) on this small seeded dataset; verify on your own hardware and data volume. Raw results: [`benchmarks-results.json`](benchmarks-results.json) and [`benchmarks-results.md`](benchmarks-results.md).

## Limitations & what is not claimed

- The benchmark measures profiling and metadata reads only; check execution and ingestion throughput scale with source query cost.
- Peak RSS is process-wide (high-water mark) across the benchmark run, not isolated per engine.
- No claim is made for datasets wider than 6 columns or remote databases with network latency; each additional column adds one aggregate query (and a histogram query for numeric columns).
