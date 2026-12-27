# DataSentinel profile benchmark — 2026-12-20T21:16:01.006319+00:00

- Hardware: 4 vCPU, 7.78 GB RAM, AMD EPYC
- Platform: Linux-6.18.60-instabox-x86_64-with-glibc2.41
- Software: Python 3.13.5, duckdb 2.0.1, polars 2.2.0, pyarrow 26.0.1, sqlalchemy 2.1.10
- PostgreSQL server: 18.7

## Profiling (FULL unless noted)

| Engine | Rows | Input MB | Elapsed (s) | Peak RSS (MB) | Profiled rows | Exact |
|---|---:|---:|---:|---:|---:|---|
| duckdb (database file) | 10,000 | 0.51 | 0.028 | 145.6 | 10,000 | True |
| parquet (DuckDB scan) | 10,000 | 0.14 | 0.025 | 145.6 | 10,000 | True |
| csv (DuckDB scan) | 10,000 | 0.52 | 0.141 | 152.8 | 10,000 | True |
| parquet (Polars engine) | 10,000 | 0.14 | 0.032 | 174.3 | 10,000 | True |
| duckdb (database file) | 100,000 | 0.76 | 0.043 | 204.7 | 100,000 | True |
| parquet (DuckDB scan) | 100,000 | 1.36 | 0.047 | 204.7 | 100,000 | True |
| csv (DuckDB scan) | 100,000 | 5.37 | 0.279 | 204.7 | 100,000 | True |
| parquet (Polars engine) | 100,000 | 1.36 | 0.039 | 204.7 | 100,000 | True |
| duckdb (database file) | 1,000,000 | 4.51 | 0.119 | 348.4 | 1,000,000 | True |
| parquet (DuckDB scan) | 1,000,000 | 13.61 | 0.135 | 348.4 | 1,000,000 | True |
| csv (DuckDB scan) | 1,000,000 | 54.69 | 0.553 | 399.4 | 1,000,000 | True |
| parquet (Polars engine) | 1,000,000 | 13.61 | 0.111 | 399.4 | 1,000,000 | True |
| parquet SAMPLE 10% | 1,000,000 |  | 0.071 | 399.4 | 100,042 | False |
| postgres (SQL pushdown) | 10,000 |  | 0.037 | 399.4 | 10,000 | True |
| postgres (SQL pushdown) | 100,000 |  | 0.203 | 399.4 | 100,000 | True |
| postgres (SQL pushdown) | 1,000,000 |  | 3.473 | 399.4 | 1,000,000 | True |

## API metadata latency (local warm HTTP, single process)

| Endpoint | Iterations | p50 (ms) | p95 (ms) | p99 (ms) | Max (ms) |
|---|---:|---:|---:|---:|---:|
| GET /api/v1/assets | 200 | 3.12 | 4.48 | 6.58 | 14.07 |
| GET /api/v1/runs?limit=20 | 200 | 3.21 | 4.23 | 4.92 | 5.07 |
| GET /api/v1/incidents | 200 | 3.14 | 5.07 | 5.76 | 6.0 |
| GET /api/v1/overview | 100 | 6.9 | 9.38 | 10.27 | 11.94 |
| POST /api/v1/contracts/validate | 100 | 7.4 | 8.45 | 9.32 | 9.91 |
