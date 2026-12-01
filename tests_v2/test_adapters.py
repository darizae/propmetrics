"""Actual loopback HTTP, CLI subprocess and MCP stdio protocol parity."""

import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import anyio
import httpx
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from jsonschema import Draft202012Validator

from propmetrics import client, cli
from propmetrics.fixture import create_fixture

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    root = tmp_path_factory.mktemp("agent")
    sid = create_fixture(root / "store")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    env = dict(
        os.environ, PROPMETRICS_API_URL=url, PROPMETRICS_DATA_ROOT=str(root / "store")
    )
    # High test-only burst: exercise many sequential calls, not abuse controls.
    command = [
        sys.executable,
        "-c",
        "import os,uvicorn; from propmetrics.api import create_app; "
        f"uvicorn.run(create_app(os.environ['PROPMETRICS_DATA_ROOT'], burst=1000), host='127.0.0.1', port={port}, proxy_headers=False)",
    ]
    with (root / "server.log").open("w+") as log:
        process = subprocess.Popen(
            command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT
        )
        try:
            with httpx.Client(base_url=url, trust_env=False, timeout=5) as http:
                for _ in range(100):
                    if process.poll() is not None:
                        log.seek(0)
                        pytest.fail(log.read())
                    try:
                        if http.get("/health/ready").status_code == 200:
                            break
                    except httpx.ConnectError:
                        pass
                    time.sleep(0.05)
                else:
                    pytest.fail("HTTP service not ready")
                yield http, env, sid
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def spec(sid):
    return dict(
        snapshot_id=sid,
        reference_dates=["2023-01-01"],
        municipality_ids=["00000001"],
        land_use_codes=["RES"],
        group_by=["reference_date"],
    )


def command(env, *args, data=None, cwd=ROOT):
    return subprocess.run(
        [sys.executable, "-m", "propmetrics.cli", *args],
        input=data,
        capture_output=True,
        env=env,
        cwd=cwd,
        timeout=40,
    )


def test_cli_read_and_errors(live):
    http, env, sid = live
    selection = spec(sid)
    expected = http.post("/api/v1/aggregate", json=selection).json()
    response = command(
        env, "aggregate", "--spec", "-", "--json", data=json.dumps(selection).encode()
    )
    assert response.returncode == 0, response.stderr
    assert response.stderr == b""
    assert json.loads(response.stdout) == expected
    assert expected["rows"][0]["metrics"]["median_eur_per_m2"] == "200.00"
    response = command(env, "datasets", "list", "--json")
    assert json.loads(response.stdout) == http.get("/api/v1/datasets").json()
    response = command(
        env, "datasets", "show", "--snapshot-id", "s1-" + "a" * 64, "--json"
    )
    assert response.returncode == 3 and not response.stdout
    assert json.loads(response.stderr)["error"]["code"] == "snapshot_not_found"
    for raw in (b'{"x":1,"x":2}', b'{"x":NaN}', b"[]", b" " * 65537):
        response = command(env, "aggregate", "--spec", "-", "--json", data=raw)
        assert response.returncode == 2 and not response.stdout
        assert json.loads(response.stderr)["error"]["code"] in (
            "invalid_request",
            "limit_exceeded",
        )


def test_cli_export_pair(live, tmp_path):
    http, env, sid = live
    selection = spec(sid)
    raw = json.dumps(selection).encode()
    expected = http.post(
        "/api/v1/export", json=dict(operation="aggregate", spec=selection, format="csv")
    )
    target = tmp_path / "report.csv"
    sidecar = target.with_suffix(".analysis.json")
    args = (
        "export",
        "--operation",
        "aggregate",
        "--spec",
        "-",
        "--output",
        str(target),
    )
    response = command(env, *args, data=raw)
    assert response.returncode == 0, response.stderr
    assert not response.stdout and not response.stderr
    assert target.read_bytes() == expected.content
    artifact = json.loads(sidecar.read_bytes())
    assert artifact["analysis_id"] == expected.headers["x-analysis-id"]
    assert artifact["csv_sha256"] == hashlib.sha256(target.read_bytes()).hexdigest()
    assert (
        http.post("/api/v1/aggregate", json=artifact["spec"]).json()["analysis_id"]
        == artifact["analysis_id"]
    )
    assert command(env, *args, data=raw).returncode == 2
    assert command(env, *args, "--force", data=raw).returncode == 0
    sidecar.unlink()
    victim = tmp_path / "victim"
    victim.write_text("unchanged")
    sidecar.symlink_to(victim)
    assert command(env, *args, "--force", data=raw).returncode == 2
    assert victim.read_text() == "unchanged"
    assert not list(tmp_path.glob(".propmetrics-*"))
    stdout = command(env, "export", "--operation", "aggregate", "--spec", "-", data=raw)
    assert (
        stdout.returncode == 0
        and stdout.stdout == expected.content
        and not stdout.stderr
    )


def test_partial_publication(tmp_path, monkeypatch):
    first, second = tmp_path / "a.csv", tmp_path / "a.analysis.json"
    real = os.link

    def link(source, target):
        if target == second:
            raise OSError("test failure")
        return real(source, target)

    monkeypatch.setattr(cli.os, "link", link)
    with pytest.raises(client.ClientError) as error:
        cli.publish([(first, b"csv"), (second, b"json")])
    assert "Partial publication" in error.value.envelope["error"]["message"]
    assert first.read_bytes() == b"csv" and not second.exists()
    assert not list(tmp_path.glob(".propmetrics-*"))


def test_mcp_protocol(live):
    http, env, sid = live
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "propmetrics.mcp_server"], env=env, cwd=ROOT
    )

    async def verify():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                initialized = await session.initialize()
                assert initialized.serverInfo.name == "propmetrics"
                listed = await session.list_tools()
                tools = {t.name: t for t in listed.tools}
                assert set(tools) == set(client.TOOLS)
                for tool in tools.values():
                    Draft202012Validator.check_schema(tool.inputSchema)
                    Draft202012Validator.check_schema(tool.outputSchema)
                    assert tool.annotations.readOnlyHint
                selection = spec(sid)
                zones = {k: v for k, v in selection.items() if k != "group_by"}
                detail = http.get("/api/v1/datasets/" + sid).json()
                rid = detail["date_releases"][0]["release_id"]
                calls = [
                    ("list_datasets", {}, http.get("/api/v1/datasets").json()),
                    ("list_datasets", {"snapshot_id": sid}, detail),
                    (
                        "list_municipalities",
                        {"snapshot_id": sid, "reference_date": "2023-01-01"},
                        http.get(
                            "/api/v1/municipalities",
                            params={"snapshot_id": sid, "reference_date": "2023-01-01"},
                        ).json(),
                    ),
                    (
                        "list_land_uses",
                        {"snapshot_id": sid, "reference_date": "2023-01-01"},
                        http.get(
                            "/api/v1/land-uses",
                            params={"snapshot_id": sid, "reference_date": "2023-01-01"},
                        ).json(),
                    ),
                    (
                        "aggregate_land_values",
                        selection,
                        http.post("/api/v1/aggregate", json=selection).json(),
                    ),
                    (
                        "query_zones",
                        zones,
                        http.post("/api/v1/zones/query", json=zones).json(),
                    ),
                    (
                        "get_zone",
                        dict(
                            snapshot_id=sid,
                            release_id=rid,
                            reference_date="2023-01-01",
                            source_zone_id="z1",
                        ),
                        http.get(
                            f"/api/v1/zones/{rid}/2023-01-01/ejE",
                            params={"snapshot_id": sid},
                        ).json(),
                    ),
                    ("get_methodology", {}, http.get("/api/v1/methodology").json()),
                ]
                for name, args, expected in calls:
                    result = await session.call_tool(name, args)
                    assert not result.isError, (name, result)
                    assert result.structuredContent == expected
                    assert json.loads(result.content[0].text) == expected
                    Draft202012Validator(tools[name].outputSchema).validate(expected)
                export_args = dict(operation="aggregate", spec=selection, format="csv")
                result = await session.call_tool("export_analysis", export_args)
                assert not result.isError, result
                payload = result.structuredContent
                csv_response = http.post("/api/v1/export", json=export_args)
                assert payload["csv"].encode() == csv_response.content
                assert (
                    payload["artifact"]["csv_sha256"]
                    == csv_response.headers["x-csv-sha256"]
                )
                for name, args in (
                    ("aggregate_land_values", selection | {"extra": 1}),
                    ("export_analysis", export_args | {"path": "/tmp/never"}),
                    ("get_methodology", {"url": "https://example.com"}),
                    ("admin_refresh", {}),
                ):
                    result = await session.call_tool(name, args)
                    assert result.isError and result.structuredContent["error"][
                        "code"
                    ] in ("invalid_request", "unsupported_operation")

    anyio.run(verify)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8000",
        "https://127.0.0.1:8000",
        "http://127.0.0.1:8000/other",
        "http://example.com:8000",
        "http://user@127.0.0.1:8000",
    ],
)
def test_loopback_only(url):
    with pytest.raises(client.ClientError):
        client.APIClient(url)


def test_export_size(live):
    _, env, sid = live
    with pytest.raises(client.ClientError) as err:
        client.APIClient(env["PROPMETRICS_API_URL"]).export(
            dict(operation="aggregate", spec=spec(sid), format="csv"), limit=10
        )
    assert err.value.envelope["error"]["code"] == "limit_exceeded"
