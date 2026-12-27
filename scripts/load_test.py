"""Concurrent contract-run load test for DataSentinel.

Usage:
  uv run python scripts/load_test.py --runs 40 --concurrency 10 --contract-name orders \
      --asset-name orders.csv --out /data/tmp/opencode/load-test.json

Logs in once with the demo owner (or uses `--api-key`), submits N validation runs
concurrently through the public API, polls each run until it reaches a terminal
state, and reports latency/throughput statistics. Run it against a disposable or
re-seedable workspace because it appends real runs to the history.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED", "TIMED_OUT"}


def _percentile(samples: list[float], q: float) -> float | None:
    if not samples:
        return None
    ordered = sorted(samples)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    pos = (len(ordered) - 1) * q
    lower = int(pos)
    upper = min(lower + 1, len(ordered) - 1)
    frac = pos - lower
    return round(ordered[lower] * (1 - frac) + ordered[upper] * frac, 3)


def _stats(samples: list[float]) -> dict[str, float | None]:
    return {
        "count": len(samples),
        "min": round(min(samples), 3) if samples else None,
        "p50": _percentile(samples, 0.50),
        "p95": _percentile(samples, 0.95),
        "p99": _percentile(samples, 0.99),
        "max": round(max(samples), 3) if samples else None,
        "mean": round(statistics.fmean(samples), 3) if samples else None,
    }


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def _new_client(
    args: argparse.Namespace, cookies: dict[str, str], csrf: str | None
) -> httpx.Client:
    client = httpx.Client(base_url=args.base_url.rstrip("/"), timeout=30.0)
    if args.api_key:
        client.headers["Authorization"] = f"Bearer {args.api_key}"
    else:
        for name, value in cookies.items():
            client.cookies.set(name, value)
        if csrf:
            client.headers["X-CSRF-Token"] = csrf
    return client


def _resolve_contract(
    client: httpx.Client, contract_name: str, asset_name: str | None
) -> dict[str, Any]:
    assets = client.get("/api/v1/assets", params={"limit": 200})
    assets.raise_for_status()
    asset_by_id = {a["id"]: a for a in assets.json()["items"]}
    contracts = client.get("/api/v1/contracts", params={"limit": 200})
    contracts.raise_for_status()
    matches = []
    for contract in contracts.json()["items"]:
        if contract["name"] != contract_name:
            continue
        asset = asset_by_id.get(contract["asset_id"])
        if asset_name and (asset is None or asset["qualified_name"] != asset_name):
            continue
        matches.append(contract)
    if not matches:
        raise SystemExit(f"contract {contract_name!r} (asset={asset_name!r}) not found")
    if len(matches) > 1:
        raise SystemExit(
            f"multiple contracts named {contract_name!r}; specify --asset-name to disambiguate"
        )
    if matches[0].get("status") != "ACTIVE":
        raise SystemExit(f"contract {contract_name!r} is not ACTIVE")
    return matches[0]


def _submit_one(
    args: argparse.Namespace,
    contract_id: str,
    cookies: dict[str, str],
    csrf: str | None,
    index: int,
) -> dict[str, Any]:
    started = time.perf_counter()
    with _new_client(args, cookies, csrf) as client:
        response = client.post(f"/api/v1/contracts/{contract_id}/runs")
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    if response.status_code not in (200, 202):
        return {
            "index": index,
            "ok": False,
            "error": f"HTTP {response.status_code}: {response.text[:200]}",
            "submit_ms": elapsed_ms,
        }
    body = response.json()
    return {
        "index": index,
        "ok": True,
        "run_id": body["run_id"],
        "submit_ms": elapsed_ms,
        "submitted_at": time.perf_counter(),
    }


def _poll_one(
    args: argparse.Namespace,
    item: dict[str, Any],
    cookies: dict[str, str],
    csrf: str | None,
) -> dict[str, Any]:
    run_id = item["run_id"]
    deadline = time.perf_counter() + args.timeout
    polls = 0
    with _new_client(args, cookies, csrf) as client:
        while time.perf_counter() < deadline:
            polls += 1
            response = client.get(f"/api/v1/runs/{run_id}")
            if response.status_code != 200:
                return {**item, "terminal": False, "error": f"HTTP {response.status_code}"}
            run = response.json()
            if run["status"] in TERMINAL:
                finished = time.perf_counter()
                return {
                    **item,
                    "terminal": True,
                    "status": run["status"],
                    "summary": run.get("summary_json") or {},
                    "queued_at": run.get("queued_at"),
                    "started_at": run.get("started_at"),
                    "finished_at": run.get("finished_at"),
                    "end_to_end_ms": (finished - item["submitted_at"]) * 1000.0 + item["submit_ms"],
                    "polls": polls,
                }
            time.sleep(args.poll_interval)
    return {**item, "terminal": False, "error": "timeout"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--email", default="demo@datasentinel.local")
    parser.add_argument("--password", default="datasentinel-demo")
    parser.add_argument("--api-key", default=os.environ.get("DATASENTINEL_API_KEY"))
    parser.add_argument("--contract-name", default="orders")
    parser.add_argument("--asset-name", default="orders.csv")
    parser.add_argument("--runs", type=int, default=20)
    parser.add_argument("--concurrency", type=int, default=5)
    parser.add_argument("--poll-interval", type=float, default=0.25)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--out", default=None)
    parser.add_argument("--note", default="")
    args = parser.parse_args()
    if args.runs < 1 or args.concurrency < 1:
        raise SystemExit("--runs and --concurrency must be positive")

    cookies: dict[str, str] = {}
    csrf: str | None = None
    bootstrap = httpx.Client(base_url=args.base_url.rstrip("/"), timeout=30.0)
    try:
        if not args.api_key:
            login = bootstrap.post(
                "/api/v1/auth/login", json={"email": args.email, "password": args.password}
            )
            if login.status_code != 200:
                raise SystemExit(f"login failed: HTTP {login.status_code} {login.text[:200]}")
            cookies = dict(login.cookies)
            csrf = login.json().get("csrf_token")
            bootstrap.headers["X-CSRF-Token"] = csrf
            for name, value in cookies.items():
                bootstrap.cookies.set(name, value)
        contract = _resolve_contract(bootstrap, args.contract_name, args.asset_name or None)
    finally:
        bootstrap.close()

    report: dict[str, Any] = {
        "started_at": datetime.now(UTC).isoformat(),
        "base_url": args.base_url,
        "contract": {"id": contract["id"], "name": contract["name"], "asset": args.asset_name},
        "runs_requested": args.runs,
        "concurrency": args.concurrency,
        "poll_interval_seconds": args.poll_interval,
        "note": args.note,
    }
    wall_start = time.perf_counter()
    submissions: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        futures = [
            pool.submit(_submit_one, args, contract["id"], cookies, csrf, i)
            for i in range(args.runs)
        ]
        for future in as_completed(futures):
            submissions.append(future.result())
    submitted = [s for s in submissions if s.get("ok")]
    submit_errors = [s for s in submissions if not s.get("ok")]
    poll_results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        futures = [pool.submit(_poll_one, args, item, cookies, csrf) for item in submitted]
        for future in as_completed(futures):
            poll_results.append(future.result())
    wall_seconds = time.perf_counter() - wall_start
    terminal = [r for r in poll_results if r.get("terminal")]
    statuses: dict[str, int] = {}
    summaries: dict[str, int] = {"passed": 0, "failed": 0, "errors": 0, "total": 0}
    queue_ms: list[float] = []
    execution_ms: list[float] = []
    result_count = 0
    for item in terminal:
        statuses[item["status"]] = statuses.get(item["status"], 0) + 1
        summary = item.get("summary") or {}
        for key in summaries:
            summaries[key] += int(summary.get(key, 0) or 0)
        queued = _parse_ts(item.get("queued_at"))
        started_at = _parse_ts(item.get("started_at"))
        finished_at = _parse_ts(item.get("finished_at"))
        if queued and started_at:
            queue_ms.append((started_at - queued).total_seconds() * 1000.0)
        if started_at and finished_at:
            execution_ms.append((finished_at - started_at).total_seconds() * 1000.0)
        result_count += 1

    report.update(
        {
            "finished_at": datetime.now(UTC).isoformat(),
            "wall_seconds": round(wall_seconds, 3),
            "submitted_ok": len(submitted),
            "submit_errors": len(submit_errors),
            "terminal": len(terminal),
            "statuses": statuses,
            "throughput_runs_per_second": round(len(terminal) / wall_seconds, 3)
            if wall_seconds > 0
            else 0.0,
            "submit_latency_ms": _stats([s["submit_ms"] for s in submitted]),
            "end_to_end_latency_ms": _stats(
                [r["end_to_end_ms"] for r in terminal if "end_to_end_ms" in r]
            ),
            "queue_wait_ms": _stats(queue_ms),
            "execution_duration_ms": _stats(execution_ms),
            "check_results": {
                "results_polled_runs": result_count,
                "summary_totals": summaries,
            },
            "errors": [s.get("error") for s in submit_errors]
            + [r.get("error") for r in poll_results if not r.get("terminal")],
        }
    )
    print(json.dumps(report, indent=2))
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2) + "\n")
        print(f"wrote {out}")
    return 0 if len(terminal) == args.runs and not report["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
