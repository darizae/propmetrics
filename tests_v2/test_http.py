"""Actual ASGI service over fixture GeoParquet: wire, limits and CSV parity."""

import asyncio
import csv
import hashlib
import io
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from propmetrics import api, export
from propmetrics.analytics import connection
from propmetrics.deadline import deadline
from propmetrics.fixture import create_fixture
from propmetrics.storage import Store
from propmetrics.contracts import ContractError

D23, D24 = "2023-01-01", "2024-01-01"
A, C = "00000001", "00000003"
BASE = "/api/v1"


def selection(day=D23, municipality=A):
    return dict(
        reference_dates=[day], municipality_ids=[municipality], land_use_codes=["RES"]
    )


@pytest.fixture
def service(tmp_path):
    root = tmp_path / "store"
    sid = create_fixture(root)
    app = api.create_app(root, burst=1000)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, root, sid


def spec(sid, **extra):
    return dict(
        snapshot_id=sid, **(selection() | {"group_by": ["reference_date"]} | extra)
    )


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/json"
    err = response.json()["error"]
    assert set(err) == {"code", "message", "details", "request_id", "retryable"}
    assert err["code"] == code
    assert err["request_id"]
    assert err["retryable"] == (status in (429, 503, 504))
    if status == 429:
        assert response.headers["Retry-After"]


def test_discovery(service):
    client, root, sid = service
    assert client.get("/health/live").json() == {"status": "alive"}
    assert client.get("/health/ready").json() == {
        "status": "ready",
        "snapshot_id": sid,
        "contract_version": "v1",
    }
    catalog = client.get(BASE + "/datasets").json()
    assert catalog["active_snapshot_id"] == sid
    assert catalog["items"][0]["reference_dates"] == [D23, D24]
    manifest = client.get(BASE + "/datasets/" + sid).json()
    assert manifest["data_kind"] == "synthetic"
    assert len(manifest["coverage"]) == 2
    assert manifest["comparability_evidence"][0]["status"] == "confirmed"
    for release in manifest["releases"]:
        assert release["sources"][0]["license_name"] == "Synthetic fixture only"
        assert release["quality_report_sha256"] == next(
            a["sha256"]
            for a in release["artifact_sha256"]
            if a["kind"] == "quality.json"
        )
        for artifact in release["artifact_sha256"]:
            assert (
                artifact["sha256"]
                == hashlib.sha256(
                    (
                        root / "releases" / release["release_id"] / artifact["kind"]
                    ).read_bytes()
                ).hexdigest()
            )
    params = dict(snapshot_id=sid, reference_date=D23, page_size=1)
    first = client.get(BASE + "/municipalities", params=params).json()
    assert first["items"][0]["municipality_id"] == A
    assert first["has_more"]
    second = client.get(
        BASE + "/municipalities", params=params | {"cursor": first["next_cursor"]}
    ).json()
    assert second["items"][0]["municipality_id"] == "00000002"
    for update in ({"q": "A"}, {"page_size": 2}, {"reference_date": D24}):
        assert_error(
            client.get(
                BASE + "/municipalities",
                params=params | {"cursor": first["next_cursor"]} | update,
            ),
            400,
            "invalid_cursor",
        )
    assert_error(
        client.get(
            BASE + "/municipalities",
            params=params | {"cursor": first["next_cursor"] + "x"},
        ),
        400,
        "invalid_cursor",
    )
    assert (
        client.get(
            BASE + "/municipalities", params=params | {"q": "%' OR 1=1 --"}
        ).json()["items"]
        == []
    )
    assert (
        client.get(
            BASE + "/municipalities", params=params | {"q": "fictional municipality c"}
        ).json()["items"][0]["municipality_id"]
        == C
    )
    assert [
        x["land_use_code"]
        for x in client.get(
            BASE + "/land-uses", params=params | {"page_size": 100}
        ).json()["items"]
    ] == ["COM", "RES"]
    assert client.get(BASE + "/methodology").json()["units"] == "EUR/m2"


def test_readiness_and_unknown(service, tmp_path):
    client, root, sid = service
    assert_error(
        client.get(BASE + "/datasets/s1-" + "0" * 64), 404, "snapshot_not_found"
    )
    missing = TestClient(
        api.create_app(tmp_path / "missing"), raise_server_exceptions=False
    )
    assert_error(missing.get("/health/ready"), 503, "not_ready")
    assert_error(missing.get(BASE + "/datasets"), 503, "resource_unavailable")
    assert missing.get("/health/live").status_code == 200
    manifest = client.get(BASE + "/datasets/" + sid).json()
    (
        root / "releases" / manifest["releases"][0]["release_id"] / "quality.json"
    ).write_text("{}")
    assert_error(client.get("/health/ready"), 503, "not_ready")
    assert_error(
        client.post(BASE + "/aggregate", json=spec(sid)), 503, "resource_unavailable"
    )


@pytest.mark.parametrize(
    "changes,status,code",
    [
        ({"municipality_ids": []}, 422, "invalid_request"),
        ({"municipality_ids": [A, A]}, 422, "invalid_request"),
        ({"municipality_ids": ["' OR 1=1 --"]}, 422, "invalid_selection"),
        ({"reference_dates": ["2025-01-01"]}, 422, "unsupported_date"),
        ({"land_use_codes": [7]}, 422, "invalid_request"),
        ({"sql": "SELECT 1"}, 422, "invalid_request"),
        ({"all_municipalities": True}, 422, "invalid_request"),
    ],
)
def test_invalid(service, changes, status, code):
    client, _, sid = service
    assert_error(
        client.post(BASE + "/aggregate", json=spec(sid, **changes)), status, code
    )


def test_malformed_and_retired_routes(service):
    client, _, sid = service
    for data in (b"{", b'{"x":1,"x":2}', b'{"x":NaN}'):
        assert_error(
            client.post(
                BASE + "/aggregate",
                content=data,
                headers={"content-type": "application/json"},
            ),
            400,
            "malformed_json",
        )
    assert_error(
        client.post(BASE + "/aggregate", content="{}"), 415, "unsupported_media_type"
    )
    assert_error(
        client.post(
            BASE + "/aggregate",
            content=b" " * 65537,
            headers={"content-type": "application/json"},
        ),
        413,
        "limit_exceeded",
    )
    for path in (
        "/llm/ask",
        "/intent/parse",
        "/admin/refresh",
        "/aggregate",
        "/download",
        "/api/v1/sql",
    ):
        assert_error(client.post(path, json={}), 404, "route_not_found")
    assert_error(client.get(BASE + "/aggregate"), 405, "method_not_allowed")
    assert_error(
        client.post(
            BASE + "/export",
            json={"operation": "zones", "format": "csv", "spec": spec(sid)},
        ),
        422,
        "invalid_request",
    )


@pytest.mark.parametrize("operation", ["aggregate", "distribution", "compare"])
def test_csv_parity(service, operation):
    client, _, sid = service
    request = {
        "aggregate": spec(sid),
        "distribution": dict(
            snapshot_id=sid, **selection(), edges=["100", "200", "300"]
        ),
        "compare": dict(snapshot_id=sid, a=selection(), b=selection(D24)),
    }[operation]
    response = client.post(BASE + "/" + operation, json=request)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["data_kind"] == "synthetic"
    assert result["normalized_spec"] == request
    csv_response = client.post(
        BASE + "/export",
        json={"operation": operation, "spec": request, "format": "csv"},
    )
    assert csv_response.status_code == 200, csv_response.text
    assert csv_response.headers["content-type"] == "text/csv; charset=utf-8"
    assert csv_response.headers["x-analysis-id"] == result["analysis_id"]
    assert csv_response.headers["x-snapshot-id"] == sid
    assert csv_response.headers["x-contract-version"] == "v1"
    assert csv_response.headers["x-metric-version"] == "brw-unweighted-v1"
    assert (
        csv_response.headers["x-csv-sha256"]
        == hashlib.sha256(csv_response.content).hexdigest()
    )
    assert int(csv_response.headers["content-length"]) == len(csv_response.content)
    assert csv_response.content.endswith(b"\n") and b"\r" not in csv_response.content
    reader = csv.DictReader(io.StringIO(csv_response.text))
    rows = list(reader)
    assert int(csv_response.headers["x-row-count"]) == len(rows)
    assert all(
        r["analysis_id"] == result["analysis_id"] and r["data_kind"] == "synthetic"
        for r in rows
    )
    if operation == "aggregate":
        assert (
            rows[0]["median_eur_per_m2"]
            == result["rows"][0]["metrics"]["median_eur_per_m2"]
            == "200.00"
        )
        assert (
            reader.fieldnames
            == "snapshot_id,analysis_id,contract_version,metric_version,data_kind,release_id,reference_date,municipality_id,land_use_code,observation_count,min_eur_per_m2,p25_eur_per_m2,median_eur_per_m2,p75_eur_per_m2,max_eur_per_m2,limitation_codes".split(
                ","
            )
        )
    elif operation == "distribution":
        assert [int(r["observation_count"]) for r in rows] == [0, 1, 1, 0]
        assert [r["upper_inclusive"] for r in rows] == [
            "false",
            "false",
            "true",
            "false",
        ]
    else:
        assert [r["median_eur_per_m2"] for r in rows] == ["200.00", "300.00"]
        assert [r["median_delta_percent"] for r in rows] == ["50.00", "50.00"]
    assert (
        export.artifact(result, csv_response.headers["x-csv-sha256"])["manifest_path"]
        == BASE + "/datasets/" + sid
    )


def test_empty_and_export_limit(service, monkeypatch):
    client, _, sid = service
    for groups, count in (
        (["reference_date"], 1),
        (["reference_date", "municipality_id"], 0),
    ):
        request = spec(sid, municipality_ids=[C], group_by=groups)
        result = client.post(BASE + "/aggregate", json=request).json()
        assert result["empty"] and result["row_count"] == count
        response = client.post(
            BASE + "/export",
            json=dict(operation="aggregate", spec=request, format="csv"),
        )
        rows = list(csv.DictReader(io.StringIO(response.text)))
        assert len(rows) == count
        if rows:
            assert (
                rows[0]["median_eur_per_m2"] == ""
                and rows[0]["observation_count"] == "0"
            )
    monkeypatch.setattr(export, "MAX_BYTES", 30)
    assert_error(
        client.post(
            BASE + "/export",
            json=dict(operation="aggregate", spec=spec(sid), format="csv"),
        ),
        413,
        "limit_exceeded",
    )
    monkeypatch.setattr(api, "MAX_JSON", 30)
    assert_error(
        client.post(BASE + "/aggregate", json=spec(sid)), 413, "limit_exceeded"
    )


def test_formula_and_csv_escaping():
    for value in ("=1+1", "+1", "-1", "@x", "'x", "\tX", " X", "\rX"):
        assert export.csv_value("municipality_id", value) == "'" + value
    assert export.csv_value("median_delta_percent", "-33.33") == "-33.33"
    result = dict(
        operation="aggregate",
        snapshot_id="s",
        analysis_id="a",
        contract_version="v1",
        metric_version="m",
        data_kind="synthetic",
        limitations=[],
        rows=[
            dict(
                release_id="r",
                reference_date=D23,
                municipality_id="=A\rB",
                land_use_code='C,"D',
                metrics={k: None for k in export.METRIC_COLUMNS},
            )
        ],
    )
    data, _ = export.encode_csv(result)
    row = next(csv.DictReader(io.StringIO(data.decode(), newline="")))
    assert row["municipality_id"] == "'=A\rB"
    assert row["land_use_code"] == 'C,"D'


def test_catalog_cursor_and_retained_snapshot(service):
    client, root, sid = service
    new = create_fixture(root, corrected=True)
    first = client.get(BASE + "/datasets", params={"page_size": 1}).json()
    assert first["has_more"]
    Store(root).rollback(sid)
    assert_error(
        client.get(
            BASE + "/datasets", params={"page_size": 1, "cursor": first["next_cursor"]}
        ),
        400,
        "invalid_cursor",
    )
    for snapshot, median in ((sid, "300.00"), (new, "350.00")):
        result = client.post(
            BASE + "/aggregate", json=spec(snapshot, reference_dates=[D24])
        ).json()
        assert result["rows"][0]["metrics"]["median_eur_per_m2"] == median


def test_rate_limit(service):
    _, root, sid = service
    client = TestClient(
        api.create_app(root, burst=1, rate=0), raise_server_exceptions=False
    )
    assert client.post(BASE + "/aggregate", json=spec(sid)).status_code == 200
    assert_error(
        client.post(
            BASE + "/export",
            json=dict(operation="aggregate", spec=spec(sid), format="csv"),
        ),
        429,
        "rate_limited",
    )


def test_deadline_and_concurrency(service, monkeypatch):
    _, root, sid = service
    entered = threading.Event()
    release = threading.Event()
    original = api.analyze

    def slow(*args):
        entered.set()
        release.wait(2)
        return original(*args)

    monkeypatch.setattr(api, "analyze", slow)

    async def run():
        app = api.create_app(root, burst=100, max_concurrent=1, analysis_seconds=0.1)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://test",
        ) as client:
            first = asyncio.create_task(
                client.post(BASE + "/aggregate", json=spec(sid))
            )
            assert await asyncio.to_thread(entered.wait, 1)
            assert_error(
                await client.post(
                    BASE + "/export",
                    json=dict(operation="aggregate", spec=spec(sid), format="csv"),
                ),
                429,
                "concurrency_limited",
            )
            await asyncio.sleep(0.15)
            release.set()
            assert_error(await first, 504, "deadline_exceeded")
            assert (await client.get("/health/live")).status_code == 200

    asyncio.run(run())


def test_actual_duckdb_interrupt():
    token = deadline.set(time.monotonic() + 0.1)
    try:
        with pytest.raises(ContractError, match="deadline_exceeded"):
            with connection() as conn:
                conn.execute(
                    "SELECT sum(sin(i)) FROM range(10000000000) t(i)"
                ).fetchone()
    finally:
        deadline.reset(token)


def test_schema_drift_and_request_selector_constraints():
    from propmetrics.openapi import PATH, generate
    import json
    from jsonschema import Draft202012Validator

    assert PATH.read_text() == generate()
    schema = json.loads(generate())
    components = schema["components"]["schemas"]
    # Pydantic runtime and generated JSON schema both forbid null selectors.
    aggregate = components["AggregateSpec"]
    validator = Draft202012Validator(aggregate)
    request = spec("s1-" + "0" * 64)
    assert validator.is_valid(request)
    assert not validator.is_valid(request | {"all_municipalities": None})
    assert not validator.is_valid(request | {"all_municipalities": True})
    for path in (
        "/api/v1/aggregate",
        "/api/v1/distribution",
        "/api/v1/compare",
        "/api/v1/export",
    ):
        assert schema["paths"][path]["post"]["responses"]["422"]["content"][
            "application/json"
        ]["schema"]["$ref"].endswith("/ErrorResponse")
    assert set(
        schema["paths"]["/api/v1/export"]["post"]["responses"]["200"]["content"]
    ) == {"text/csv"}


def test_strict_query_and_discovery_payload(service, monkeypatch):
    client, _, sid = service
    params = dict(snapshot_id=sid, reference_date=D23)
    assert_error(
        client.get(BASE + "/land-uses", params=params | {"q": "RES"}),
        422,
        "invalid_request",
    )
    assert_error(
        client.get(
            BASE + "/municipalities",
            params=[*params.items(), ("page_size", 1), ("page_size", 2)],
        ),
        422,
        "invalid_request",
    )
    assert_error(
        client.get(BASE + "/municipalities", params=params | {"cursor": "x" * 2049}),
        400,
        "invalid_cursor",
    )
    # Artificial cap: must return fewer records and keep the original cursor scope.
    first = client.get(BASE + "/municipalities", params=params | {"page_size": 1})
    monkeypatch.setattr(api, "MAX_JSON", len(first.content) + 10)
    response = client.get(BASE + "/municipalities", params=params | {"page_size": 500})
    assert response.status_code == 200, response.text
    page = response.json()
    assert page["has_more"] and len(page["items"]) == 1
    second = client.get(
        BASE + "/municipalities",
        params=params | {"page_size": 500, "cursor": page["next_cursor"]},
    )
    assert second.status_code == 200, second.text
    assert second.json()["items"][0]["municipality_id"] == "00000002"


def test_concurrent_http_promotion_and_rollback(service):
    client, root, sid = service
    from concurrent.futures import ThreadPoolExecutor

    store = Store(root)
    new = create_fixture(root, corrected=True)
    store.rollback(sid)

    def read(index):
        snapshot = new if index % 2 else sid
        expected = "350.00" if snapshot == new else "300.00"
        request = spec(snapshot, reference_dates=[D24])
        result = client.post(BASE + "/aggregate", json=request)
        assert result.status_code == 200, result.text
        result = result.json()
        assert result["rows"][0]["metrics"]["median_eur_per_m2"] == expected
        response = client.post(
            BASE + "/export",
            json=dict(operation="aggregate", spec=request, format="csv"),
        )
        assert response.status_code == 200, response.text
        assert response.headers["x-analysis-id"] == result["analysis_id"]
        assert (
            next(csv.DictReader(io.StringIO(response.text)))["median_eur_per_m2"]
            == expected
        )

    def switch():
        for i in range(8):
            store.rollback(new if i % 2 else sid)

    with ThreadPoolExecutor(max_workers=4) as pool:
        writer = pool.submit(switch)
        reads = [pool.submit(read, i) for i in range(12)]
        writer.result()
        for result in reads:
            result.result()
