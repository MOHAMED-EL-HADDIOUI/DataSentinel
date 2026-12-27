"""Reproducible profiling benchmarks for DataSentinel connectors.

Usage:
  uv run python scripts/benchmark_profile.py --sizes 10000,100000,1000000 --postgres --api

Measures wall-clock time and process peak RSS (ru_maxrss) for FULL profiling via
the same connector code paths used by workers. Results are written as JSON and a
Markdown table for docs/operations/benchmarks.md.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def _peak_rss_mb() -> float:
    # Linux reports ru_maxrss in KiB.
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def _hardware() -> dict[str, Any]:
    mem_total_gb = None
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                mem_total_gb = round(int(line.split()[1]) / 1024 / 1024, 2)
    except OSError:
        pass
    cpu_model = None
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu_model = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    return {
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "cpu_model": cpu_model,
        "cpu_count": os.cpu_count(),
        "memory_total_gb": mem_total_gb,
    }


def _versions() -> dict[str, str]:
    import duckdb
    import polars as pl
    import pyarrow
    import sqlalchemy

    return {
        "duckdb": duckdb.__version__,
        "polars": pl.__version__,
        "pyarrow": pyarrow.__version__,
        "sqlalchemy": sqlalchemy.__version__,
    }


def _generate(workdir: Path, n: int) -> dict[str, Path]:
    import duckdb

    workdir.mkdir(parents=True, exist_ok=True)
    parquet_path = workdir / f"bench_{n}.parquet"
    csv_path = workdir / f"bench_{n}.csv"
    duckdb_path = workdir / f"bench_{n}.duckdb"
    for p in (parquet_path, csv_path, duckdb_path):
        if p.exists():
            p.unlink()
    # Vectorised generation inside DuckDB keeps dataset creation out of the measurement.
    gen = duckdb.connect()
    gen.execute("SET threads TO 4")
    gen.execute(
        f"""
        COPY (
            SELECT g AS id,
                   'cat-' || ((g % 12)::VARCHAR) AS category,
                   ((g % 100000)::DOUBLE / 100.0) AS amount,
                   (g % 2 = 0) AS flag,
                   'note-' || lpad((((g * 7919) % 1000)::VARCHAR), 3, '0') AS notes,
                   TIMESTAMPTZ '2026-11-01 00:00:00+00' + ((g % 43200) * INTERVAL '1 minute') AS created_at
            FROM generate_series(1, {n}) AS t(g)
        ) TO '{parquet_path.as_posix()}' (FORMAT PARQUET)
        """
    )
    gen.execute(
        f"COPY (SELECT * FROM read_parquet('{parquet_path.as_posix()}')) "
        f"TO '{csv_path.as_posix()}' (FORMAT CSV, HEADER)"
    )
    gen.close()
    writer = duckdb.connect(str(duckdb_path))
    writer.execute(
        f"CREATE TABLE main.bench AS SELECT * FROM read_parquet('{parquet_path.as_posix()}')"
    )
    writer.close()
    return {"parquet": parquet_path, "csv": csv_path, "duckdb": duckdb_path}


def _measure(label: str, n: int, fn) -> dict[str, Any]:
    rss_before = _peak_rss_mb()
    started = time.perf_counter()
    result = fn()
    elapsed = time.perf_counter() - started
    rss_after = _peak_rss_mb()
    return {
        "engine": label,
        "rows": n,
        "elapsed_seconds": round(elapsed, 3),
        "peak_rss_mb": round(rss_after, 1),
        "rss_delta_mb": round(rss_after - rss_before, 1),
        "profiled_rows": result.table.row_count,
        "columns": result.table.column_count,
        "is_exact": result.table.is_exact,
        "strategy": result.table.strategy,
    }


def _bench_file_connectors(workdir: Path, sizes: list[int]) -> list[dict[str, Any]]:
    from datasentinel_connectors_base.models import AssetRef, ProfileOptions
    from datasentinel_connectors_duckdb import DuckDBConnector
    from datasentinel_connectors_files import FilesConnector

    rows: list[dict[str, Any]] = []
    for n in sizes:
        paths = _generate(workdir, n)
        for label, factory, ref, path in (
            (
                "duckdb (database file)",
                lambda p=paths: DuckDBConnector({"path": str(p["duckdb"])}, [workdir]),
                AssetRef(qualified_name="main.bench", asset_type="table"),
                paths["duckdb"],
            ),
            (
                "parquet (DuckDB scan)",
                lambda p=paths: FilesConnector({"path": str(p["parquet"])}, [workdir], "parquet"),
                AssetRef(qualified_name=paths["parquet"].name, asset_type="file"),
                paths["parquet"],
            ),
            (
                "csv (DuckDB scan)",
                lambda p=paths: FilesConnector({"path": str(p["csv"])}, [workdir], "csv"),
                AssetRef(qualified_name=paths["csv"].name, asset_type="file"),
                paths["csv"],
            ),
            (
                "parquet (Polars engine)",
                lambda p=paths: FilesConnector(
                    {"path": str(p["parquet"]), "engine": "polars"}, [workdir], "parquet"
                ),
                AssetRef(qualified_name=paths["parquet"].name, asset_type="file"),
                paths["parquet"],
            ),
        ):
            conn = factory()
            try:
                entry = _measure(
                    label,
                    n,
                    lambda c=conn, r=ref: c.profile(
                        r, ProfileOptions(strategy="FULL", timeout_seconds=300)
                    ),
                )
            finally:
                conn.close()
            entry["input_size_mb"] = round(path.stat().st_size / 1024 / 1024, 2)
            rows.append(entry)
            print(
                f"{label:24} n={n:>9} {entry['elapsed_seconds']:>8.3f}s peak_rss={entry['peak_rss_mb']}MB",
                flush=True,
            )
        # Sampled profiling sanity for the largest parquet dataset only.
        if n == sizes[-1]:
            conn = FilesConnector({"path": str(paths["parquet"])}, [workdir], "parquet")
            try:
                sample_entry = _measure(
                    "parquet SAMPLE 10%",
                    n,
                    lambda c=conn, p=paths: c.profile(
                        AssetRef(qualified_name=p["parquet"].name, asset_type="file"),
                        ProfileOptions(strategy="SAMPLE", sample_percent=10.0, timeout_seconds=300),
                    ),
                )
            finally:
                conn.close()
            rows.append(sample_entry)
            print(
                f"SAMPLE 10% n={n} {sample_entry['elapsed_seconds']:.3f}s profiled_rows={sample_entry['profiled_rows']}",
                flush=True,
            )
    return rows


def _bench_postgres(sizes: list[int]) -> tuple[list[dict[str, Any]], str | None]:
    import psycopg
    from datasentinel_connectors_base.models import AssetRef, ProfileOptions
    from datasentinel_connectors_postgres import PostgresConnector

    config = {
        "host": "localhost",
        "port": 5432,
        "database": "demo_source",
        "user": "datasentinel",
        "sslmode": "prefer",
    }
    secret = {"password": "datasentinel"}
    try:
        conn = psycopg.connect(
            host="localhost",
            user="datasentinel",
            password="datasentinel",
            dbname="demo_source",
            connect_timeout=3,
            autocommit=True,
        )
    except psycopg.Error as exc:
        print(f"skipping postgres benchmark: {exc}", file=sys.stderr)
        return [], None
    server_version = conn.execute("SHOW server_version").fetchone()[0]
    rows: list[dict[str, Any]] = []
    for n in sizes:
        conn.execute("DROP TABLE IF EXISTS analytics.bench_events")
        conn.execute(
            """
            CREATE TABLE analytics.bench_events AS
            SELECT g AS id,
                   'cat-' || (g %% 12)::text AS category,
                   (g %% 100000)::numeric(10,2) / 100 AS amount,
                   (g %% 2 = 0) AS flag,
                   'note-' || lpad(((g::bigint * 7919) %% 1000)::text, 3, '0') AS notes,
                   timestamptz '2026-11-01 00:00:00+00' + ((g %% 43200) * interval '1 minute') AS created_at
            FROM generate_series(1, %s) AS g
            """,
            [n],
        )
        conn.execute("ANALYZE analytics.bench_events")
        connector = PostgresConnector(config, secret, allow_private_hosts=True)
        try:
            entry = _measure(
                "postgres (SQL pushdown)",
                n,
                lambda c=connector: c.profile(
                    AssetRef(qualified_name="analytics.bench_events", asset_type="table"),
                    ProfileOptions(strategy="FULL", timeout_seconds=300),
                ),
            )
        finally:
            connector.close()
        rows.append(entry)
        print(
            f"{'postgres':24} n={n:>9} {entry['elapsed_seconds']:>8.3f}s peak_rss={entry['peak_rss_mb']}MB",
            flush=True,
        )
        conn.execute("DROP TABLE IF EXISTS analytics.bench_events")
    conn.close()
    return rows, str(server_version)


def _bench_api(base_url: str) -> list[dict[str, Any]]:
    import httpx

    try:
        with httpx.Client(base_url=base_url, timeout=10) as client:
            login = client.post(
                "/api/v1/auth/login",
                json={"email": "demo@datasentinel.local", "password": "datasentinel-demo"},
            )
            if login.status_code != 200:
                print("skipping API benchmark: demo login failed", file=sys.stderr)
                return []
            csrf = login.json()["csrf_token"]
            client.headers["X-CSRF-Token"] = csrf
            results: list[dict[str, Any]] = []
            for label, method, path, iterations in (
                ("GET /api/v1/assets", "GET", "/api/v1/assets?limit=50", 200),
                ("GET /api/v1/runs?limit=20", "GET", "/api/v1/runs?limit=20", 200),
                ("GET /api/v1/incidents", "GET", "/api/v1/incidents?limit=50", 200),
                ("GET /api/v1/overview", "GET", "/api/v1/overview", 100),
                ("POST /api/v1/contracts/validate", "POST", "/api/v1/contracts/validate", 100),
            ):
                for _ in range(5):  # warm-up
                    if method == "GET":
                        client.get(path)
                samples: list[float] = []
                body = (
                    {"yaml": (ROOT / "examples" / "contracts" / "orders.yml").read_text()}
                    if method == "POST"
                    else None
                )
                for _ in range(iterations):
                    t0 = time.perf_counter()
                    resp = client.get(path) if method == "GET" else client.post(path, json=body)
                    samples.append((time.perf_counter() - t0) * 1000)
                    assert resp.status_code == 200, (path, resp.status_code, resp.text[:200])
                samples.sort()
                results.append(
                    {
                        "endpoint": label,
                        "iterations": iterations,
                        "p50_ms": round(samples[int(len(samples) * 0.50) - 1], 2),
                        "p95_ms": round(samples[int(len(samples) * 0.95) - 1], 2),
                        "p99_ms": round(samples[int(len(samples) * 0.99) - 1], 2),
                        "max_ms": round(samples[-1], 2),
                    }
                )
                print(
                    f"API {label:32} p50={results[-1]['p50_ms']}ms p95={results[-1]['p95_ms']}ms",
                    flush=True,
                )
            return results
    except httpx.HTTPError as exc:
        print(f"skipping API benchmark: {exc}", file=sys.stderr)
        return []


def _write_outputs(report: dict[str, Any], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n")
    md = out.with_suffix(".md")
    lines = [
        f"# DataSentinel profile benchmark — {report['generated_at']}",
        "",
        f"- Hardware: {report['hardware']['cpu_count']} vCPU, {report['hardware']['memory_total_gb']} GB RAM, {report['hardware']['cpu_model']}",
        f"- Platform: {report['hardware']['platform']}",
        f"- Software: Python {report['hardware']['python']}, "
        + ", ".join(f"{k} {v}" for k, v in report["versions"].items()),
    ]
    if report.get("postgres_version"):
        lines.append(f"- PostgreSQL server: {report['postgres_version']}")
    lines += [
        "",
        "## Profiling (FULL unless noted)",
        "",
        "| Engine | Rows | Input MB | Elapsed (s) | Peak RSS (MB) | Profiled rows | Exact |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for row in report["profiling"]:
        lines.append(
            f"| {row['engine']} | {row['rows']:,} | {row.get('input_size_mb', '')} | {row['elapsed_seconds']} | {row['peak_rss_mb']} | {row['profiled_rows']:,} | {row['is_exact']} |"
        )
    if report.get("api"):
        lines += [
            "",
            "## API metadata latency (local warm HTTP, single process)",
            "",
            "| Endpoint | Iterations | p50 (ms) | p95 (ms) | p99 (ms) | Max (ms) |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for row in report["api"]:
            lines.append(
                f"| {row['endpoint']} | {row['iterations']} | {row['p50_ms']} | {row['p95_ms']} | {row['p99_ms']} | {row['max_ms']} |"
            )
    md.write_text("\n".join(lines) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sizes", default="10000,100000,1000000")
    parser.add_argument(
        "--out", default=str(ROOT / "docs" / "operations" / "benchmarks-results.json")
    )
    parser.add_argument("--postgres", action="store_true")
    parser.add_argument("--api", action="store_true")
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--workdir", default=None)
    args = parser.parse_args()
    sizes = [int(s) for s in args.sizes.split(",") if s.strip()]
    workdir = (
        Path(args.workdir) if args.workdir else Path(tempfile.mkdtemp(prefix="datasentinel-bench-"))
    )
    report: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "hardware": _hardware(),
        "versions": _versions(),
        "sizes": sizes,
        "workdir": str(workdir),
    }
    report["profiling"] = _bench_file_connectors(workdir, sizes)
    report["postgres_version"] = None
    if args.postgres:
        pg_rows, pg_version = _bench_postgres(sizes)
        report["profiling"].extend(pg_rows)
        report["postgres_version"] = pg_version
    if args.api:
        report["api"] = _bench_api(args.api_url)
    _write_outputs(report, Path(args.out))
    print(f"wrote {args.out} and {Path(args.out).with_suffix('.md')}")


if __name__ == "__main__":
    main()
