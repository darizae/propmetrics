"""Spatial oracle, immutable keyset cursors and full export parity over HTTP."""

import csv
import hashlib
import io
import json

import pytest
from shapely.geometry import Point, shape
from shapely.geometry import MultiPolygon, box

from propmetrics import api, export, zones
from propmetrics.cursors import b64
from propmetrics.fixture import create_fixture
from propmetrics.identity import canonical
from test_http import service as _service, assert_error, BASE, D23, D24, A

service_fixture = _service

PATH = BASE + "/zones/query"
VIEW = [7.0, 51.0, 7.04, 51.02]


def query(sid, **extra):
    return (
        dict(
            snapshot_id=sid,
            reference_dates=[D23],
            municipality_ids=[A],
            land_use_codes=["RES"],
        )
        | extra
    )


def post(client, sid, **extra):
    r = client.post(PATH, json=query(sid, **extra))
    assert r.status_code == 200, r.text
    return r.json()


def ids(result):
    return [i["record"]["source_zone_id"] for i in result["items"]]


@pytest.mark.parametrize(
    "bbox, expected",
    [
        ([7.001, 51.001, 7.009, 51.009], ["z1"]),
        ([7.010, 51.002, 7.015, 51.008], ["z1"]),
        ([7.011, 51.002, 7.015, 51.008], []),
        (VIEW, ["z1", "z2"]),
    ],
)
def test_spatial_oracle(service_fixture, bbox, expected):
    client, _, sid = service_fixture
    result = post(client, sid, bbox=bbox, include_geometry=True)
    table = post(client, sid, bbox=bbox)
    assert ids(result) == ids(table) == expected
    assert result["observation_count"] == len(expected)
    assert result["empty"] == (not expected)
    assert result["analysis_id"] == table["analysis_id"]
    assert result["geometry_incomplete"] is False
    assert all(i["geometry_info"]["status"] == "original" for i in result["items"])
    assert all(
        i["geometry_info"]["status"] == "not_requested" and i["geometry"] is None
        for i in table["items"]
    )
    if expected and expected[0] == "z1":
        geom = shape(result["items"][0]["geometry"])
        assert geom.bounds == pytest.approx((7, 51, 7.01, 51.01))
        assert geom.contains(Point(7.005, 51.005))
        assert not geom.contains(Point(7.015, 51.005))


@pytest.mark.parametrize(
    "extra",
    [
        {"bbox": [7, 51, 7, 52]},
        {"bbox": [7, 51, 9, 52]},
        {"bbox": [179, 51, -179, 52]},
        {"bbox": [7, -91, 8, -90]},
        {"bbox": [7.000000001, 51, 7.1, 51.1]},
        {"bbox": ["7", 51, 8, 52]},
        {"bbox": [True, 51, 8, 52]},
        {"bbox": [7, 51, 8]},
        {"bbox": None},
        {"include_geometry": True},
        {"include_geometry": 1},
        {"page_size": 0},
        {"page_size": 501},
        {"page_size": "1"},
        {"sort": "injected"},
        {"reference_dates": [D23, D24]},
        {"land_use_codes": ["RES", "COM"]},
    ],
)
def test_invalid_spatial(service_fixture, extra):
    client, _, sid = service_fixture
    assert_error(client.post(PATH, json=query(sid, **extra)), 422, "invalid_request")


def test_exact_bbox_wire_precision_and_identity(service_fixture):
    client, _, sid = service_fixture
    raw = json.dumps(query(sid, bbox=VIEW)).replace("7.0,", "7.0000000000000000001,")
    assert_error(
        client.post(PATH, content=raw, headers={"content-type": "application/json"}),
        422,
        "invalid_request",
    )
    first = post(client, sid, bbox=[-0.0, 0, 1, 1])
    second = post(
        client, sid, bbox=[0, 0, 1.0, 1.0], page_size=1, include_geometry=True
    )
    assert first["normalized_spec"]["bbox"] == [0, 0, 1, 1]
    assert first["analysis_id"] == second["analysis_id"]
    preimage = dict(
        contract_version="v1",
        metric_version="brw-unweighted-v1",
        operation="zones",
        spec=first["normalized_spec"] | {"bbox": ["0", "0", "1", "1"]},
        releases=first["releases"],
        resolved_cohorts=first["resolved_cohorts"],
    )
    # Independent canonical JSON serialization, not the identity helper.
    expected = hashlib.sha256(
        json.dumps(
            preimage, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()
    assert first["analysis_id"] == "a1-" + expected
    assert first["analysis_id"] != post(client, sid, bbox=[0, 0, 0.9, 1])["analysis_id"]
    assert (
        first["analysis_id"]
        != post(client, sid, bbox=[0, 0, 1, 1], sort="value_desc")["analysis_id"]
    )


@pytest.mark.parametrize(
    "sort, expected",
    [
        ("zone_key", ["z1", "z2", "z3"]),
        ("value_asc", ["z1", "z2", "z3"]),
        ("value_desc", ["z3", "z2", "z1"]),
    ],
)
def test_keyset_and_csv(service_fixture, sort, expected):
    client, _, sid = service_fixture
    spec = query(sid, municipality_ids=["00000001", "00000002"], sort=sort)
    first = client.post(PATH, json=spec | {"page_size": 1}).json()
    assert first["observation_count"] == 3
    assert first["returned_count"] == 1
    assert first["has_more"]
    assert first["next_cursor"]
    rows = first["items"].copy()
    current = first
    while current["has_more"]:
        r = client.post(
            PATH, json=spec | {"page_size": 1, "cursor": current["next_cursor"]}
        )
        assert r.status_code == 200, r.text
        current = r.json()
        assert current["analysis_id"] == first["analysis_id"]
        rows.extend(current["items"])
    assert [i["record"]["source_zone_id"] for i in rows] == expected
    assert current["next_cursor"] is None
    r = client.post(
        BASE + "/export", json=dict(operation="zones", spec=spec, format="csv")
    )
    assert r.status_code == 200, r.text
    assert r.headers["x-row-count"] == "3"
    assert r.headers["x-analysis-id"] == first["analysis_id"]
    assert r.headers["x-csv-sha256"] == hashlib.sha256(r.content).hexdigest()
    parsed = list(csv.DictReader(io.StringIO(r.text)))
    assert list(parsed[0]) == export.PREFIX + [
        "release_id",
        "reference_date",
        "source_zone_id",
        "municipality_id",
        "municipality_name",
        "land_use_code",
        "land_use_label",
        "eur_per_m2",
        "district",
        "plz",
        "limitation_codes",
    ]
    for row, item in zip(parsed, rows, strict=True):
        assert all(
            row[k] == (v if v is not None else "") for k, v in item["record"].items()
        )
    assert_error(
        client.post(
            BASE + "/export",
            json=dict(operation="zones", spec=spec | {"page_size": 1}, format="csv"),
        ),
        422,
        "invalid_request",
    )


def test_cursor_scope_and_promotion(service_fixture):
    client, root, sid = service_fixture
    first = post(client, sid, bbox=VIEW, page_size=1)
    token = first["next_cursor"]
    for update in (
        {"sort": "value_desc"},
        {"bbox": [7, 51, 7.035, 51.02]},
        {"page_size": 2},
        {"include_geometry": True},
        {"cursor": token + "x"},
    ):
        assert_error(
            client.post(
                PATH, json=query(sid, bbox=VIEW, page_size=1, cursor=token) | update
            ),
            400,
            "invalid_cursor",
        )
    corrected = create_fixture(root, corrected=True)
    assert_error(
        client.post(PATH, json=query(corrected, bbox=VIEW, page_size=1, cursor=token)),
        400,
        "invalid_cursor",
    )
    assert ids(post(client, sid, bbox=VIEW, page_size=1, cursor=token)) == ["z2"]
    assert (
        post(client, sid, reference_dates=[D24], sort="value_desc")["items"][0][
            "record"
        ]["eur_per_m2"]
        == "450"
    )
    assert (
        post(client, corrected, reference_dates=[D24], sort="value_desc")["items"][0][
            "record"
        ]["eur_per_m2"]
        == "550"
    )


def test_detail_and_export_bbox(service_fixture, monkeypatch):
    client, _, sid = service_fixture
    spec = query(sid, bbox=[7.001, 51.001, 7.009, 51.009])
    result = client.post(PATH, json=spec | {"include_geometry": True}).json()
    item = result["items"][0]
    rid = item["record"]["release_id"]
    path = f"{BASE}/zones/{rid}/{D23}/{b64(b'z1')}"
    r = client.get(path, params={"snapshot_id": sid})
    assert r.status_code == 200, r.text
    assert r.json()["item"] == item
    assert_error(
        client.get(path, params={"snapshot_id": sid, "x": 1}), 422, "invalid_request"
    )
    assert_error(
        client.get(path + "=", params={"snapshot_id": sid}), 422, "invalid_request"
    )
    assert_error(
        client.get(
            path.rsplit("/", 1)[0] + "/" + b64(b"missing"), params={"snapshot_id": sid}
        ),
        404,
        "zone_not_found",
    )
    assert_error(
        client.get(path.replace(D23, D24), params={"snapshot_id": sid}),
        404,
        "zone_not_found",
    )

    def csv_result(spec):
        return client.post(
            BASE + "/export", json=dict(operation="zones", spec=spec, format="csv")
        )

    csv_response = csv_result(spec)
    assert csv_response.status_code == 200, csv_response.text
    assert csv_response.headers["x-analysis-id"] == result["analysis_id"]
    assert [
        r["source_zone_id"] for r in csv.DictReader(io.StringIO(csv_response.text))
    ] == ["z1"]
    empty = csv_result(spec | {"bbox": [0, 0, 1, 1]})
    assert empty.headers["x-row-count"] == "0"
    assert len(empty.text.splitlines()) == 1
    monkeypatch.setattr(export, "MAX_ROWS", 1)
    assert_error(csv_result(query(sid)), 413, "limit_exceeded")


def test_payload_progress_and_geometry_limits(service_fixture, monkeypatch):
    client, _, sid = service_fixture
    full = post(client, sid, bbox=VIEW, include_geometry=True)
    first = post(client, sid, bbox=VIEW, include_geometry=True, page_size=1)
    limit = len(canonical(first)) + 8
    assert limit < len(canonical(full))
    monkeypatch.setattr(api, "MAX_JSON", limit)
    limited = post(client, sid, bbox=VIEW, include_geometry=True)
    assert ids(limited) == ["z1"]
    assert limited["has_more"] and limited["observation_count"] == 2
    assert ids(
        post(
            client, sid, bbox=VIEW, include_geometry=True, cursor=limited["next_cursor"]
        )
    ) == ["z2"]
    monkeypatch.setattr(api, "MAX_JSON", 2 * 1024 * 1024)
    monkeypatch.setattr(zones, "MAX_VERTICES", 3)
    unavailable = post(client, sid, bbox=VIEW, include_geometry=True)
    assert ids(unavailable) == ["z1", "z2"]
    assert unavailable["geometry_incomplete"]
    assert all(
        i["geometry"] is None and i["geometry_info"]["status"] == "unavailable"
        for i in unavailable["items"]
    )


def test_multipolygon_geometry():
    geom = MultiPolygon([box(7, 51, 7.01, 51.01), box(7.02, 51, 7.03, 51.01)])
    obj, info = zones.display_geometry(geom.wkb, True, VIEW)
    assert obj["type"] == "MultiPolygon"
    assert shape(obj).equals(geom)
    assert info["status"] == "original"


def test_ties_unicode_detail_and_simplification(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from propmetrics.fixture import FIXTURE, make_archive
    from propmetrics.ingestion import normalize_fixture
    from propmetrics.storage import Store, load_json

    source = load_json(FIXTURE)
    source["reference_dates"] = [D23]
    source["rows"] = [r for r in source["rows"] if r["reference_date"] == D23]
    one = next(r for r in source["rows"] if r["source_zone_id"] == "z1")
    two = next(r for r in source["rows"] if r["source_zone_id"] == "z2")
    one["geometry"] = {
        "type": "Polygon",
        "coordinates": [
            [
                [7, 51],
                [7.005, 51],
                [7.01, 51],
                [7.01, 51.005],
                [7.010001, 51.005001],
                [7.01, 51.005002],
                [7.01, 51.01],
                [7, 51.01],
                [7, 51],
            ]
        ],
    }
    two.update(source_zone_id="z/ü", eur_per_m2="100")
    store = Store(tmp_path / "store")
    rid = normalize_fixture(store, make_archive(tmp_path / "source.zip", source))
    sid = store.publish([rid])
    with TestClient(api.create_app(store.root, burst=1000)) as client:
        for sort in ("value_asc", "value_desc"):
            first = post(client, sid, sort=sort, page_size=1)
            assert ids(first) == ["z/ü"]
            second = post(
                client, sid, sort=sort, page_size=1, cursor=first["next_cursor"]
            )
            assert ids(second) == ["z1"]
            assert not second["has_more"]
        detail = client.get(
            f"{BASE}/zones/{rid}/{D23}/{b64('z/ü'.encode())}",
            params={"snapshot_id": sid},
        )
        assert detail.status_code == 200
        assert detail.json()["item"]["record"]["source_zone_id"] == "z/ü"
        monkeypatch.setattr(zones, "MAX_VERTICES", 6)
        spike = [7.0100005, 51.0050005, 7.010001, 51.0050015]
        result = post(client, sid, bbox=spike, include_geometry=True)
        assert ids(result) == ["z1"]
        assert result["observation_count"] == 1
        item = result["items"][0]
        assert item["geometry_info"]["status"] == "simplified"
        assert item["geometry_info"]["tolerance_m"] == "1"
        assert not shape(item["geometry"]).intersects(box(*spike))
        assert ids(post(client, sid, bbox=spike)) == ["z1"]


def test_cursor_restart_and_export_bytes(service_fixture, monkeypatch):
    from fastapi.testclient import TestClient

    client, root, sid = service_fixture
    first = post(client, sid, page_size=1)
    for token in ("", "x" * 2049):
        assert_error(
            client.post(PATH, json=query(sid, cursor=token)), 400, "invalid_cursor"
        )
    with TestClient(api.create_app(root)) as restarted:
        assert_error(
            restarted.post(
                PATH, json=query(sid, page_size=1, cursor=first["next_cursor"])
            ),
            400,
            "invalid_cursor",
        )
        assert post(restarted, sid, page_size=1)["analysis_id"] == first["analysis_id"]
    monkeypatch.setattr(export, "MAX_BYTES", 30)
    assert_error(
        client.post(
            BASE + "/export",
            json=dict(operation="zones", spec=query(sid), format="csv"),
        ),
        413,
        "limit_exceeded",
    )


def test_first_geometry_cannot_fit_page(service_fixture, monkeypatch):
    client, _, sid = service_fixture
    table = post(client, sid, bbox=VIEW, page_size=1)
    geom = post(client, sid, bbox=VIEW, page_size=1, include_geometry=True)
    limit = len(canonical(table)) + 40
    assert limit < len(canonical(geom))
    monkeypatch.setattr(api, "MAX_JSON", limit)
    page = post(client, sid, bbox=VIEW, page_size=1, include_geometry=True)
    assert ids(page) == ["z1"]
    assert page["geometry_incomplete"] and page["has_more"]
    assert page["items"][0]["geometry_info"] == dict(
        status="unavailable", tolerance_m=None, reason="response_limit"
    )
