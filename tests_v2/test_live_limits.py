"""Loopback HTTP/TCP regression tests for admission and resource lifetime.

Hooks deliberately hold a real DuckDB query or the actual CSV encoder at a
known point; no external traffic and no synthetic pass claims about real data.
"""

from contextlib import contextmanager
import hashlib
import io
import json
import socket
import threading
import time
from types import SimpleNamespace

import httpx
import pytest
import uvicorn

from propmetrics import api, export
from propmetrics.analytics import connection
from propmetrics.contracts import ContractError
from propmetrics.deadline import cancellation, check_deadline
from propmetrics.fixture import create_fixture


@pytest.fixture
def dataset(tmp_path):
    root = tmp_path / "store"
    sid = create_fixture(root)
    spec = dict(
        snapshot_id=sid,
        reference_dates=["2023-01-01"],
        municipality_ids=["00000001"],
        land_use_codes=["RES"],
        group_by=["reference_date"],
    )
    return root, spec


@contextmanager
def live(root, **limits):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    port = sock.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(
            api.create_app(root, **limits),
            log_level="warning",
            access_log=False,
            proxy_headers=False,
            lifespan="off",
            http="h11",
            ws="none",
        )
    )
    thread = threading.Thread(
        target=server.run, kwargs={"sockets": [sock]}, daemon=True
    )
    thread.start()
    try:
        until = time.monotonic() + 5
        while not server.started and time.monotonic() < until:
            time.sleep(0.01)
        assert server.started
        with httpx.Client(
            base_url=f"http://127.0.0.1:{port}", timeout=5, trust_env=False
        ) as client:
            yield client, port
    finally:
        server.should_exit = True
        thread.join(6)
        sock.close()
        assert not thread.is_alive(), "loopback server failed to stop"


def raw_post(port, path, body, *, length=None, receive_buffer=None):
    raw = socket.socket()
    raw.settimeout(3)
    if receive_buffer:
        raw.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, receive_buffer)
    raw.connect(("127.0.0.1", port))
    raw.sendall(
        f"POST /api/v1/{path} HTTP/1.1\r\nHost: localhost\r\n"
        f"Content-Type: application/json\r\nContent-Length: {len(body) if length is None else length}\r\n"
        "Connection: close\r\n\r\n".encode()
        + body
    )
    return raw


def recovery(client, spec):
    until = time.monotonic() + 3
    while time.monotonic() < until:
        result = client.post("/api/v1/aggregate", json=spec)
        if result.status_code == 200:
            assert result.json()["rows"][0]["metrics"]["median_eur_per_m2"] == "200.00"
            return
        assert result.status_code == 429, result.text
        assert result.json()["error"]["code"] == "concurrency_limited"
        time.sleep(0.025)
    pytest.fail("admission was not recovered within 3 seconds")


def export_body(spec):
    return json.dumps(dict(operation="aggregate", format="csv", spec=spec)).encode()


def test_disconnect_during_real_duckdb_query(dataset, monkeypatch):
    root, spec = dataset
    entered, cleaned = threading.Event(), threading.Event()
    original = api.analyze

    def slow(*args):
        if not entered.is_set():
            try:
                with connection() as conn:
                    entered.set()
                    conn.execute(
                        "SELECT sum(sin(i)) FROM range(10000000000) t(i)"
                    ).fetchone()
            except ContractError as exc:
                assert exc.code == "deadline_exceeded"
                assert cancellation.get().event.is_set()
                cleaned.set()
                raise
            pytest.fail("expensive query was not interrupted")
        return original(*args)

    monkeypatch.setattr(api, "analyze", slow)
    with live(root, burst=1000, max_concurrent=1, analysis_seconds=10) as (
        client,
        port,
    ):
        raw = raw_post(port, "aggregate", json.dumps(spec).encode())
        try:
            assert entered.wait(2)
            busy = client.post(
                "/api/v1/export",
                content=export_body(spec),
                headers={"content-type": "application/json"},
            )
            assert busy.status_code == 429
            assert busy.json()["error"]["code"] == "concurrency_limited"
            assert client.get("/health/live").status_code == 200
        finally:
            raw.close()
        assert cleaned.wait(3), (
            "disconnect did not interrupt DuckDB before its 10s deadline"
        )
        recovery(client, spec)


def test_disconnect_closes_csv_spool_before_releasing_admission(dataset, monkeypatch):
    root, spec = dataset
    entered, cancelled, release, closed = (threading.Event() for _ in range(4))
    original = export.rows

    class Spool(io.BytesIO):
        def close(self):
            super().close()
            closed.set()

    def hold(result):
        yield from original(result)
        entered.set()
        try:
            assert cancellation.get().event.wait(3)
            cancelled.set()
            assert release.wait(3)
            check_deadline()
        finally:
            release.set()

    monkeypatch.setattr(export, "io", SimpleNamespace(BytesIO=Spool))
    monkeypatch.setattr(export, "rows", hold)
    with live(root, burst=1000, max_concurrent=1) as (client, port):
        raw = raw_post(port, "export", export_body(spec))
        try:
            assert entered.wait(2)
            raw.close()
            assert cancelled.wait(2)
            assert not closed.is_set()
            busy = client.post("/api/v1/aggregate", json=spec)
            assert busy.status_code == 429
            assert busy.json()["error"]["code"] == "concurrency_limited"
        finally:
            raw.close()
            release.set()
        assert closed.wait(2)
        recovery(client, spec)
        monkeypatch.setattr(export, "rows", original)
        result = client.post(
            "/api/v1/export",
            content=export_body(spec),
            headers={"content-type": "application/json"},
        )
        assert result.status_code == 200
        assert (
            hashlib.sha256(result.content).hexdigest() == result.headers["x-csv-sha256"]
        )
        assert len(result.content) == int(result.headers["content-length"])


@pytest.mark.parametrize("disconnect", [True, False], ids=["disconnect", "deadline"])
def test_slow_reader_keeps_admission_until_cleanup(dataset, monkeypatch, disconnect):
    root, spec = dataset
    original = export.rows

    def repeated(result):
        # Amplify real fixture CSV rows solely to exercise TCP backpressure.
        # This is not a numerical accuracy test.
        row = next(original(result))
        for _ in range(19000):
            yield row

    monkeypatch.setattr(export, "rows", repeated)
    with live(
        root, burst=1000, max_concurrent=1, export_seconds=30 if disconnect else 1.5
    ) as (client, port):
        raw = raw_post(port, "export", export_body(spec), receive_buffer=1024)
        try:
            headers = b""
            while b"\r\n\r\n" not in headers:
                chunk = raw.recv(1024)
                assert chunk, "connection closed before CSV headers"
                headers += chunk
            assert b"200 OK" in headers
            # The small receive buffer and multi-MiB response force send backpressure.
            busy = client.post("/api/v1/aggregate", json=spec)
            assert busy.status_code == 429, busy.text
            assert busy.json()["error"]["code"] == "concurrency_limited"
            if not disconnect:
                # Do not close the reader: the server itself must release the
                # slot at the export deadline even while the TCP peer stalls.
                recovery(client, spec)
        finally:
            raw.close()
        recovery(client, spec)


def test_live_abuse_limits_and_recovery(dataset, monkeypatch):
    root, spec = dataset
    with live(root, burst=1000, max_concurrent=1, analysis_seconds=0.5) as (
        client,
        port,
    ):
        with raw_post(port, "aggregate", b"{", length=2000) as slow:
            response = b""
            while b"deadline_exceeded" not in response:
                chunk = slow.recv(4096)
                assert chunk
                response += chunk
            assert b"504 Gateway Timeout" in response
        recovery(client, spec)
        oversized = client.post(
            "/api/v1/aggregate",
            content=b" " * (api.MAX_BODY + 1),
            headers={"content-type": "application/json"},
        )
        assert oversized.status_code == 413
        assert oversized.json()["error"]["code"] == "limit_exceeded"
        chunked = client.post(
            "/api/v1/aggregate",
            content=iter([b" " * 16384] * 5),
            headers={"content-type": "application/json"},
        )
        assert chunked.status_code == 413
        assert chunked.json()["error"]["code"] == "limit_exceeded"
        # Disconnect partway through the upload, before parsing or worker entry.
        raw = raw_post(port, "aggregate", b"{", length=2000)
        raw.close()
        recovery(client, spec)
        monkeypatch.setattr(export, "MAX_BYTES", 100)
        bad = client.post(
            "/api/v1/export",
            content=export_body(spec),
            headers={"content-type": "application/json"},
        )
        assert bad.status_code == 413
        assert bad.headers["content-type"] == "application/json"
        assert "x-csv-sha256" not in bad.headers
        assert bad.json()["error"]["code"] == "limit_exceeded"
        recovery(client, spec)

    with live(root, burst=1, rate=0) as (client, _):
        assert client.post("/api/v1/aggregate", json=spec).status_code == 200
        rejected = client.post(
            "/api/v1/export",
            content=export_body(spec),
            headers={
                "content-type": "application/json",
                "x-forwarded-for": "192.0.2.1",
            },
        )
        assert rejected.status_code == 429
        assert rejected.json()["error"]["code"] == "rate_limited"
        assert rejected.headers["retry-after"] == "1"
        assert client.get("/health/live").status_code == 200
