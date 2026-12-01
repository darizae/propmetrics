"""Start an isolated real loopback Uvicorn service and verify its v1 wire responses."""

import csv
import hashlib
import io
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

import httpx

from propmetrics.fixture import create_fixture


def main():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        sid = create_fixture(root / "store")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        with (root / "server.log").open("w+") as log:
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
                ],
                env={
                    **__import__("os").environ,
                    "PROPMETRICS_DATA_ROOT": str(root / "store"),
                },
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            try:
                with httpx.Client(
                    base_url=f"http://127.0.0.1:{port}", timeout=10, trust_env=False
                ) as client:
                    for _ in range(100):
                        if process.poll() is not None:
                            raise RuntimeError("server exited")
                        try:
                            ready = client.get("/health/ready")
                            if ready.status_code == 200:
                                break
                        except httpx.ConnectError:
                            pass
                        time.sleep(0.05)
                    else:
                        raise RuntimeError("server did not become ready")
                    assert ready.json()["snapshot_id"] == sid
                    spec = dict(
                        snapshot_id=sid,
                        reference_dates=["2023-01-01"],
                        municipality_ids=["00000001"],
                        land_use_codes=["RES"],
                        group_by=["reference_date"],
                    )
                    response = client.post("/api/v1/aggregate", json=spec)
                    response.raise_for_status()
                    result = response.json()
                    assert result["data_kind"] == "synthetic"
                    assert result["rows"][0]["metrics"]["median_eur_per_m2"] == "200.00"
                    exported = client.post(
                        "/api/v1/export",
                        json=dict(operation="aggregate", spec=spec, format="csv"),
                    )
                    exported.raise_for_status()
                    sha = hashlib.sha256(exported.content).hexdigest()
                    assert sha == exported.headers["x-csv-sha256"]
                    assert exported.headers["x-analysis-id"] == result["analysis_id"]
                    assert (
                        next(csv.DictReader(io.StringIO(exported.text)))[
                            "median_eur_per_m2"
                        ]
                        == "200.00"
                    )
                    zone_spec = {k: v for k, v in spec.items() if k != "group_by"}
                    zone_spec["bbox"] = [7.0, 51.0, 7.04, 51.02]
                    zone_page = client.post(
                        "/api/v1/zones/query",
                        json=zone_spec | {"include_geometry": True},
                    )
                    zone_page.raise_for_status()
                    spatial = zone_page.json()
                    assert spatial["observation_count"] == 2
                    assert [
                        i["record"]["source_zone_id"] for i in spatial["items"]
                    ] == ["z1", "z2"]
                    assert all(
                        i["geometry"]["type"] == "Polygon" for i in spatial["items"]
                    )
                    record = spatial["items"][0]["record"]
                    detail = client.get(
                        f"/api/v1/zones/{record['release_id']}/2023-01-01/ejE",
                        params={"snapshot_id": sid},
                    )
                    detail.raise_for_status()
                    assert detail.json()["item"] == spatial["items"][0]
                    zone_csv = client.post(
                        "/api/v1/export",
                        json=dict(operation="zones", spec=zone_spec, format="csv"),
                    )
                    zone_csv.raise_for_status()
                    zone_sha = hashlib.sha256(zone_csv.content).hexdigest()
                    assert zone_sha == zone_csv.headers["x-csv-sha256"]
                    assert zone_csv.headers["x-analysis-id"] == spatial["analysis_id"]
                    assert [
                        r["source_zone_id"]
                        for r in csv.DictReader(io.StringIO(zone_csv.text))
                    ] == ["z1", "z2"]
                    schema = client.get("/openapi.json")
                    schema.raise_for_status()
                    assert schema.json()["info"]["version"] == "2.0.0"
                    print(
                        json.dumps(
                            dict(
                                data_kind="synthetic",
                                snapshot_id=sid,
                                analysis_id=result["analysis_id"],
                                median="200.00",
                                csv_sha256=sha,
                                openapi_status=schema.status_code,
                                ready_status=ready.status_code,
                                aggregate_status=response.status_code,
                                export_status=exported.status_code,
                                zones_status=zone_page.status_code,
                                zone_detail_status=detail.status_code,
                                zone_export_status=zone_csv.status_code,
                                zone_count=spatial["observation_count"],
                                zone_analysis_id=spatial["analysis_id"],
                                zone_csv_sha256=zone_sha,
                            ),
                            sort_keys=True,
                        )
                    )
            except Exception:
                log.seek(0)
                print(log.read(), file=sys.stderr)
                raise
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    main()
