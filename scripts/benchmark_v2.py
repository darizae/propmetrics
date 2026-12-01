"""Bounded local official API benchmark, no external traffic."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import platform
import statistics
import time
import httpx


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url", default="http://127.0.0.1:18762")
    p.add_argument("--output", required=True)
    p.add_argument("--rounds", type=int, default=5, choices=range(1, 11))
    args = p.parse_args()
    with httpx.Client(base_url=args.url, timeout=40, trust_env=False) as c:
        sid = c.get("/health/ready").json()["snapshot_id"]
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
    jobs = {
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

    def call(job):
        url, body = job
        start = time.perf_counter()
        with httpx.Client(base_url=args.url, timeout=40, trust_env=False) as c:
            r = c.post(url, json=body)
        return {
            "elapsed_seconds": round(time.perf_counter() - start, 4),
            "status": r.status_code,
            "bytes": len(r.content),
            "error": r.json().get("error", {}).get("code"),
        }

    results = {}
    for name, job in jobs.items():
        cold = call(job)
        calls = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            for _ in range(args.rounds):
                calls.extend(pool.map(call, [job] * 4))
        times = [x["elapsed_seconds"] for x in calls]
        results[name] = {
            "first": cold,
            "concurrent_4": calls,
            "p50": statistics.median(times),
            "p95_nearest_rank": sorted(times)[
                int(__import__("math").ceil(len(times) * 0.95)) - 1
            ],
            "all_success": all(x["status"] == 200 for x in [cold, *calls]),
        }
    report = {
        "snapshot_id": sid,
        "system": platform.platform(),
        "python": platform.python_version(),
        "rounds": args.rounds,
        "results": results,
    }
    Path(args.output).write_text(json.dumps(report, indent=2) + "\n")
    for k, v in results.items():
        print(k, "p95", v["p95_nearest_rank"], "success", v["all_success"])


if __name__ == "__main__":
    main()
