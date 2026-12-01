"""Run actual CLI/MCP/HTTP parity on the prepared official snapshot."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import anyio
import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def verify(url):
    env = dict(os.environ, PROPMETRICS_API_URL=url)
    with httpx.Client(base_url=url, trust_env=False, timeout=40) as http:
        discovery = http.get("/api/v1/datasets")
        discovery.raise_for_status()
        sid = discovery.json()["active_snapshot_id"]
        manifest = http.get("/api/v1/datasets/" + sid)
        manifest.raise_for_status()
        assert manifest.json()["data_kind"] == "official"
        a = dict(
            reference_dates=["2023-01-01"],
            municipality_ids=["05111000"],
            land_use_codes=["W"],
        )
        b = dict(a, reference_dates=["2024-01-01"])
        agg = dict(a, snapshot_id=sid, group_by=["reference_date"])
        compare = dict(snapshot_id=sid, a=a, b=b)
        histogram = dict(a, snapshot_id=sid, edges=["0", "500", "1000", "1500", "5000"])
        zones = dict(
            a,
            snapshot_id=sid,
            bbox=[6.75, 51.20, 6.85, 51.30],
            page_size=10,
            include_geometry=True,
        )
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "propmetrics.mcp_server"],
            env=env,
            cwd=Path.cwd(),
        )
        results = {}
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                initialized = await session.initialize()
                listed = await session.list_tools()
                for op, tool, spec, path, cli_args in [
                    (
                        "aggregate",
                        "aggregate_land_values",
                        agg,
                        "aggregate",
                        ["aggregate"],
                    ),
                    ("compare", "compare_land_values", compare, "compare", ["compare"]),
                    (
                        "distribution",
                        "distribution_land_values",
                        histogram,
                        "distribution",
                        ["distribution"],
                    ),
                    ("zones", "query_zones", zones, "zones/query", ["zones", "query"]),
                ]:
                    response = http.post("/api/v1/" + path, json=spec)
                    response.raise_for_status()
                    expected = response.json()
                    cli = subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            "propmetrics.cli",
                            *cli_args,
                            "--spec",
                            "-",
                            "--json",
                        ],
                        input=json.dumps(spec).encode(),
                        capture_output=True,
                        env=env,
                        timeout=40,
                        check=True,
                    )
                    actual = json.loads(cli.stdout)
                    result = await session.call_tool(tool, spec)
                    assert not result.isError, result
                    # Cursor tokens contain issue-time data, not analytical values.
                    for data in (expected, actual, result.structuredContent):
                        data.pop("next_cursor", None)
                    assert actual == expected == result.structuredContent, op
                    results[op] = {
                        "spec": spec,
                        "analysis_id": expected["analysis_id"],
                        "http_cli_mcp_equal": True,
                    }
                    if op == "aggregate":
                        assert (
                            expected["rows"][0]["metrics"]["median_eur_per_m2"]
                            == "1200.00"
                        )
                        results[op]["median"] = "1200.00"
                    if op == "compare":
                        results[op]["response"] = expected
                args = dict(operation="compare", spec=compare, format="csv")
                csv = http.post("/api/v1/export", json=args)
                csv.raise_for_status()
                exported = await session.call_tool("export_analysis", args)
                assert not exported.isError, exported
                cli = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "propmetrics.cli",
                        "export",
                        "--operation",
                        "compare",
                        "--spec",
                        "-",
                    ],
                    input=json.dumps(compare).encode(),
                    capture_output=True,
                    env=env,
                    timeout=40,
                    check=True,
                )
                sha = hashlib.sha256(csv.content).hexdigest()
                assert (
                    csv.content
                    == cli.stdout
                    == exported.structuredContent["csv"].encode()
                )
                assert (
                    sha
                    == exported.structuredContent["artifact"]["csv_sha256"]
                    == csv.headers["x-csv-sha256"]
                )
                results["compare_export"] = {
                    "sha256": sha,
                    "bytes": len(csv.content),
                    "artifact": exported.structuredContent["artifact"],
                    "http_cli_mcp_equal": True,
                }
        return {
            "snapshot_id": sid,
            "protocol_version": initialized.protocolVersion,
            "tools": sorted(t.name for t in listed.tools),
            "results": results,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = anyio.run(verify, args.url)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    print("Official HTTP/CLI/MCP parity passed:", result["snapshot_id"])


if __name__ == "__main__":
    main()
