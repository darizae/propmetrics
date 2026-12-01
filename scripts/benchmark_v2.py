"""Bounded local official API benchmark, no external traffic."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

import httpx

from propmetrics.storage import Store, load_json

BUDGETS = {"aggregate": 1.0, "compare": 1.0, "zones": 2.0}


def jobs(sid):
    selection = dict(
        snapshot_id=sid,
        reference_dates=["2024-01-01"],
        all_municipalities=True,
        land_use_codes=["W"],
    )
    single = dict(
        reference_dates=["2024-01-01"],
        municipality_ids=["05111000"],
        land_use_codes=["W"],
    )
    return {
        "aggregate": (
            "/api/v1/aggregate",
            dict(selection, group_by=["reference_date"]),
        ),
        "compare": (
            "/api/v1/compare",
            dict(
                snapshot_id=sid,
                a=dict(single, reference_dates=["2023-01-01"]),
                b=single,
            ),
        ),
        "zones": (
            "/api/v1/zones/query",
            dict(
                selection,
                bbox=[6.65, 51.12, 6.95, 51.36],
                page_size=50,
                include_geometry=True,
            ),
        ),
    }


def ready(url):
    with httpx.Client(base_url=url, timeout=10, trust_env=False) as c:
        r = c.get("/health/ready")
        r.raise_for_status()
        return r.json()["snapshot_id"]


@contextmanager
def local_server(root):
    """Own and clean up one fresh process; never stop another local service."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryFile() as log:
        start = time.perf_counter()
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "propmetrics.api:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--no-proxy-headers",
                "--no-access-log",
            ],
            env={**os.environ, "PROPMETRICS_DATA_ROOT": str(root.resolve())},
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            until = time.monotonic() + 15
            with httpx.Client(base_url=url, timeout=2, trust_env=False) as client:
                while time.monotonic() < until:
                    if process.poll() is not None:
                        log.seek(0)
                        raise RuntimeError(
                            f"benchmark server exited: {log.read().decode(errors='replace')[-2000:]}"
                        )
                    try:
                        r = client.get("/health/live")
                        if r.status_code == 200:
                            break
                    except httpx.ConnectError:
                        pass
                    time.sleep(0.05)
                else:
                    raise RuntimeError("benchmark server did not start")
            sid = ready(url)
            yield url, sid, round(time.perf_counter() - start, 4)
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


@contextmanager
def existing_server(url):
    yield url, ready(url), None


def call(url, job, barrier=None):
    path, body = job
    if barrier is not None:
        barrier.wait(timeout=10)
    start = time.perf_counter()
    with httpx.Client(base_url=url, timeout=40, trust_env=False) as c:
        r = c.post(path, json=body)
    elapsed = round(time.perf_counter() - start, 4)
    content_type = r.headers.get("content-type", "")
    result = {
        "elapsed_seconds": elapsed,
        "status": r.status_code,
        "bytes": len(r.content),
        "error": r.json().get("error", {}).get("code")
        if "application/json" in content_type
        else None,
    }
    if r.status_code == 200 and "text/csv" in content_type:
        result["csv_integrity"] = hashlib.sha256(
            r.content
        ).hexdigest() == r.headers.get("x-csv-sha256") and len(r.content) == int(
            r.headers["content-length"]
        )
    return result


def measure(url, job, rounds, budget):
    first = call(url, job)
    calls = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for _ in range(rounds):
            barrier = threading.Barrier(4)
            calls.extend(pool.map(lambda _: call(url, job, barrier), range(4)))
    times = [x["elapsed_seconds"] for x in calls]
    p95 = sorted(times)[math.ceil(len(times) * 0.95) - 1]
    success = all(x["status"] == 200 for x in [first, *calls])
    return {
        "first": first,
        "concurrent_4": calls,
        "p50": statistics.median(times),
        "p95_nearest_rank": p95,
        "all_success": success,
        "budget_seconds": budget,
        "budget_met": success and p95 <= budget,
    }


def overload(url, sid):
    work = jobs(sid)
    compare = work["compare"][1]
    work["export"] = (
        "/api/v1/export",
        dict(operation="compare", format="csv", spec=compare),
    )
    samples = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for _ in range(3):
            barrier = threading.Barrier(8)
            names = list(work) * 2
            results = pool.map(lambda name: call(url, work[name], barrier), names)
            samples.extend(
                dict(operation=name, **result) for name, result in zip(names, results)
            )
    time.sleep(1)
    recovery = call(url, work["aggregate"])
    with httpx.Client(base_url=url, timeout=5, trust_env=False) as c:
        live = c.get("/health/live").status_code
    return {
        "concurrent_8": samples,
        "recovery": recovery,
        "live_status": live,
        "passed": (
            any(x["status"] == 429 for x in samples)
            and all(
                (x["status"] == 200 and x.get("csv_integrity", True))
                or (
                    x["status"] == 429
                    and x["error"] in ("concurrency_limited", "rate_limited")
                )
                for x in samples
            )
            and recovery["status"] == 200
            and live == 200
        ),
    }


def dataset_details(root, sid):
    store = Store(root)
    snap = store.snapshot(sid)
    return [
        {
            "release_id": rid,
            "reference_dates": store.release(rid)["reference_dates"],
            "parquet_bytes": (store.release_path(rid) / "zones.parquet").stat().st_size,
            **{
                key: value
                for key, value in load_json(
                    store.release_path(rid) / "quality.json"
                ).items()
                if key in ("source_count", "accepted_count", "rejected_count")
            },
        }
        for rid in snap["identity"]["release_ids"]
    ]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    source = p.add_mutually_exclusive_group()
    source.add_argument("--url", default="http://127.0.0.1:18762")
    source.add_argument(
        "--local-root",
        type=Path,
        help="Restart a private Uvicorn process per operation and overload probe.",
    )
    p.add_argument("--output", required=True)
    p.add_argument("--rounds", type=int, default=5, choices=range(1, 11))
    args = p.parse_args()
    if args.local_root is None:
        parsed = urlsplit(args.url)
        if (
            parsed.scheme != "http"
            or parsed.hostname not in ("127.0.0.1", "::1", "localhost")
            or parsed.username
            or parsed.password
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            p.error("--url must be a plain loopback HTTP origin")

    def server():
        return (
            local_server(args.local_root)
            if args.local_root is not None
            else existing_server(args.url)
        )

    results = {}
    sid = None
    for name in BUDGETS:
        with server() as (url, snapshot, startup):
            if sid is not None and snapshot != sid:
                raise RuntimeError("snapshot changed during benchmark")
            sid = snapshot
            results[name] = measure(url, jobs(sid)[name], args.rounds, BUDGETS[name])
            results[name]["startup_to_ready_seconds"] = startup
        print(
            name,
            "p95",
            results[name]["p95_nearest_rank"],
            "success",
            results[name]["all_success"],
            flush=True,
        )
    report = {
        "snapshot_id": sid,
        "system": platform.platform(),
        "machine": platform.machine(),
        "logical_cpu_count": os.cpu_count(),
        "python": platform.python_version(),
        "rounds": args.rounds,
        "mode": "fresh_process_per_operation"
        if args.local_root is not None
        else "existing_server",
        "first_query_note": "First analytical request after readiness; OS page cache not cleared or controlled.",
        "results": results,
    }
    if args.local_root is not None:
        with server() as (url, snapshot, startup):
            if snapshot != sid:
                raise RuntimeError("snapshot changed during overload probe")
            report["overload"] = overload(url, sid)
            report["overload"]["startup_to_ready_seconds"] = startup
        report["releases"] = dataset_details(args.local_root, sid)
        print("overload", report["overload"]["passed"], flush=True)
    Path(args.output).write_text(json.dumps(report, indent=2) + "\n")
    if not all(x["budget_met"] for x in results.values()) or not report.get(
        "overload", {}
    ).get("passed", True):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
