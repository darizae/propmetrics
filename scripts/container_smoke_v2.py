"""Verify a local read-only release image against the known fictional fixture.

Build the image first, and supply a separately readable fixture serving copy.
This never publishes beyond loopback or modifies the host store.
"""

import argparse
import datetime
import json
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

SNAPSHOT = "s1-f17c91e162f059485cba284c554012fd26e3aacc611f73051d521fb6e0d58b55"


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def request(base, path, body=None):
    req = urllib.request.Request(
        base + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=15) as response:
        return response.status, dict(response.headers.items()), response.read()


def ready(base):
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        try:
            status, _, content = request(base, "/health/ready")
            data = json.loads(content)
            assert status == 200 and data["snapshot_id"] == SNAPSHOT
            return data
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            time.sleep(0.5)
    raise RuntimeError("Container did not become ready")


def verify(base):
    status, headers, html = request(base, "/")
    assert status == 200 and b"PropMetrics" in html
    csp = next(v for k, v in headers.items() if k.lower() == "content-security-policy")
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp
    status, _, content = request(
        base,
        "/api/v1/aggregate",
        {
            "snapshot_id": SNAPSHOT,
            "reference_dates": ["2023-01-01"],
            "municipality_ids": ["00000001"],
            "land_use_codes": ["RES"],
            "group_by": ["reference_date"],
        },
    )
    data = json.loads(content)
    assert status == 200 and data["snapshot_id"] == SNAPSHOT
    assert data["rows"][0]["metrics"]["median_eur_per_m2"] == "200.00"
    assert data["rows"][0]["metrics"]["observation_count"] == 2
    for path in ("/admin/refresh", "/llm/ask", "/intent/parse"):
        try:
            request(base, path, {})
        except urllib.error.HTTPError as error:
            assert error.code in (404, 405), (path, error.code)
        else:
            raise AssertionError(f"Retired route accepted: {path}")
    return data, csp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="propmetrics-v2-local")
    parser.add_argument("--store", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    store = args.store.resolve(strict=True)
    assert (store / "active.json").is_file()
    image_id = docker("image", "inspect", args.image, "--format", "{{.Id}}")
    cid = docker(
        "run",
        "--detach",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=128m",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "-p",
        "127.0.0.1::8000",
        "--mount",
        f"type=bind,source={store},target=/data,readonly",
        args.image,
    )
    try:
        inspection = json.loads(docker("inspect", cid))[0]
        config = inspection["HostConfig"]
        assert config["ReadonlyRootfs"] is True
        assert config["CapDrop"] == ["ALL"]
        assert any("no-new-privileges" in opt for opt in config["SecurityOpt"])
        assert any(
            m["Destination"] == "/data" and not m["RW"] for m in inspection["Mounts"]
        )
        binding = docker("port", cid, "8000/tcp")
        assert binding.startswith("127.0.0.1:") and "\n" not in binding
        base = "http://" + binding
        before_ready = ready(base)
        uid = int(docker("exec", cid, "id", "-u"))
        assert uid == 10001
        # The mount and the root filesystem must both reject writing; do not
        # probe any existing file or the fixture pointer.
        probe = (
            "from pathlib import Path\n"
            "for path in ('/data/.container-smoke-probe', '/app/.container-smoke-probe'):\n"
            "    try:\n"
            "        Path(path).touch(exist_ok=False)\n"
            "    except OSError as error:\n"
            "        assert error.errno in (13, 30), error\n"
            "    else:\n"
            "        Path(path).unlink()\n"
            "        raise AssertionError('Unexpected write access: ' + path)\n"
            "print('writes denied')\n"
        )
        assert docker("exec", cid, "python", "-c", probe) == "writes denied"
        aggregate, csp = verify(base)
        docker("restart", cid)
        # Docker may assign a fresh ephemeral loopback port after restart.
        restart_binding = docker("port", cid, "8000/tcp")
        assert restart_binding.startswith("127.0.0.1:") and "\n" not in restart_binding
        restart_base = "http://" + restart_binding
        restart_ready = ready(restart_base)
        restarted, restart_csp = verify(restart_base)
        assert restarted == aggregate and restart_csp == csp
        receipt = {
            "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "image": image_id,
            "uid": uid,
            "read_only_root": True,
            "data_write_denied": True,
            "root_write_denied": True,
            "cap_drop_all": True,
            "no_new_privileges": True,
            "host_binding": binding,
            "restart_host_binding": restart_binding,
            "initial_ready": before_ready,
            "restart_ready": restart_ready,
            "aggregate": aggregate,
            "restart_aggregate_equal": True,
            "legacy_routes_denied": True,
            "csp": csp,
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(receipt, indent=2) + "\n")
        print(f"PASS: image {image_id}, UID {uid}, exact aggregate and restart")
    except Exception:
        print(docker("logs", cid))
        raise
    finally:
        docker("rm", "-f", cid)


if __name__ == "__main__":
    main()
