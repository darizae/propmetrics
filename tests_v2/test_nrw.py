"""Small synthetic shapefile fixtures for the official-format adapter; never real evidence."""

from hashlib import sha256
import zipfile
import httpx
import pytest
import shapefile
from pyproj import CRS
import pyarrow.parquet as pq

from propmetrics import acquire_nrw as acq
from propmetrics.normalize_nrw import normalize, REQUIRED
from propmetrics.review_nrw import verify
from propmetrics.storage import Store, load_json


def archive(tmp_path, *, conflict=False, duplicate=False, wrong_crs=False):
    base = tmp_path / "BRW_2023_Polygon"
    rows = [
        {
            "GESL": "05111000",
            "GENA": "Düsseldorf",
            "WNUM": "1",
            "NUTA": "W",
            "BRW": "1200,50",
        },
        {"GESL": "05315000", "GENA": "Köln", "WNUM": "2", "NUTA": "WA", "BRW": "900"},
    ]
    if conflict:
        rows.extend(
            [
                {
                    "GESL": "05162008",
                    "GENA": "A",
                    "WNUM": "3",
                    "NUTA": "W",
                    "BRW": "100",
                },
                {
                    "GESL": "05162008",
                    "GENA": "B",
                    "WNUM": "4",
                    "NUTA": "W",
                    "BRW": "200",
                },
            ]
        )
    if duplicate:
        rows.append(rows[0].copy())
    with shapefile.Writer(
        str(base), shapeType=shapefile.POLYGON, encoding="utf-8"
    ) as writer:
        for field in sorted(REQUIRED):
            writer.field(field, "C", size=40)
        for i, row in enumerate(rows):
            x = 350000 + i * 200
            y = 5670000
            writer.poly(
                [[[x, y], [x, y + 100], [x + 100, y + 100], [x + 100, y], [x, y]]]
            )
            data = dict(
                BRWZNR=str(i),
                STAG="2023-01-01",
                BRKE="1",
                ENTW="B",
                PLZ="12345",
                ORTST="Test",
                **row,
            )
            writer.record(*[data[f] for f in sorted(REQUIRED)])
    base.with_suffix(".prj").write_text(
        CRS.from_epsg(4326 if wrong_crs else 25832).to_wkt()
    )
    base.with_suffix(".cpg").write_text("UTF-8")
    output = tmp_path / "fixture.zip"
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for p in tmp_path.glob(base.name + ".*"):
            z.write(p, p.name)
    return output.read_bytes()


def transport(raw, statuses=None, media="application/zip"):
    statuses = list(statuses or [200])
    calls = []

    def handler(req):
        calls.append(str(req.url))
        status = statuses.pop(0) if statuses else 200
        return httpx.Response(
            status,
            headers={"Content-Type": media, "Content-Length": str(len(raw))},
            stream=httpx.ByteStream(raw),
        )

    return httpx.MockTransport(handler), calls


def acquired(tmp_path, **kwargs):
    raw = archive(tmp_path, **kwargs)
    tr, _ = transport(raw)
    store = Store(tmp_path / "store")
    receipt = acq.acquire(
        store, 2023, expected_sha256=sha256(raw).hexdigest(), transport=tr
    )
    return store, receipt["archive_sha256"]


def test_official_format_clean_and_verified(tmp_path):
    store, sha = acquired(tmp_path)
    rid = normalize(store, 2023, sha)
    assert normalize(store, 2023, sha) == rid
    q = load_json(store.release_path(rid) / "quality.json")
    assert (q["source_count"], q["accepted_count"], q["rejected_count"]) == (2, 2, 0)
    rows = pq.read_table(store.release_path(rid) / "zones.parquet").to_pylist()
    assert str(rows[0]["eur_per_m2"]) == "1200.50000000"
    assert rows[0]["source_zone_id"] == "05111000:1"
    assert rows[0]["bbox_w"] < rows[0]["bbox_e"]
    with pytest.raises(ValueError, match="official_promotion"):
        store.publish([rid])
    verified = verify(store, rid)
    assert verified["source_scalar_rows_verified"] == 2
    review = {"review_version": "nrw-local-1", "releases": [verified]}
    wrong = {
        "review_version": "nrw-local-1",
        "releases": [dict(verified, source_scalar_rows_verified=0)],
    }
    with pytest.raises(ValueError, match="review_mismatch"):
        store.publish([rid], official_review=wrong)
    sid = store.publish([rid], official_review=review)
    assert store.active()["snapshot_id"] == sid
    assert store.active()["identity"]["data_kind"] == "official"


def test_ambiguous_names_quarantined(tmp_path):
    store, sha = acquired(tmp_path, conflict=True)
    rid = normalize(store, 2023, sha)
    q = load_json(store.release_path(rid) / "quality.json")
    assert q["rejected_count"] == 2
    assert q["ambiguous_municipalities"] == {"05162008": ["A", "B"]}
    assert (
        "05162008"
        not in load_json(store.release_path(rid) / "dictionary.json")["municipalities"]
    )
    with pytest.raises(ValueError, match="excessive_rejections"):
        verify(store, rid)
    assert not (store.root / "active.json").exists()


@pytest.mark.parametrize(
    "kwargs,message",
    [
        ({"duplicate": True}, "conflicting_zone_key"),
        ({"wrong_crs": True}, "unknown_source_crs_or_encoding"),
    ],
)
def test_structural_failure(tmp_path, kwargs, message):
    store, sha = acquired(tmp_path, **kwargs)
    with pytest.raises(ValueError, match=message):
        normalize(store, 2023, sha)
    assert not (store.root / "active.json").exists()


def test_acquisition_retry_checksum_and_redirect(tmp_path, monkeypatch):
    monkeypatch.setattr(acq.time, "sleep", lambda _: None)
    raw = b"synthetic-format-bytes"
    store = Store(tmp_path)
    tr, calls = transport(raw, [503, 200])
    receipt = acq.acquire(
        store, 2023, expected_sha256=sha256(raw).hexdigest(), transport=tr
    )
    assert len(calls) == 2 and len(set(calls)) == 1
    assert receipt["archive_bytes"] == len(raw)
    tr, _ = transport(raw)
    with pytest.raises(ValueError, match="archive_checksum_mismatch"):
        acq.acquire(store, 2023, expected_sha256="0" * 64, transport=tr)
    assert not list((store.root / "raw").glob("*.part"))
    tr, calls = transport(raw, [302])
    with pytest.raises(ValueError, match="unexpected_source_response"):
        acq.acquire(store, 2023, transport=tr)
    assert len(calls) == 1
    tr, calls = transport(raw, [503, 503, 503])
    with pytest.raises(ValueError, match="source_retry_exhausted"):
        acq.acquire(store, 2023, transport=tr)
    assert len(calls) == 3


def test_independent_source_coordinate_audit(tmp_path):
    from scripts.audit_official_geometry import audit
    from propmetrics.identity import file_digest
    from propmetrics.storage import atomic_json

    store, sha = acquired(tmp_path)
    rid = normalize(store, 2023, sha)
    report = audit(store, rid)
    assert report["accepted_count"] == 2
    assert report["source_coverage_groups"] == report["accepted_coverage_groups"] == 2
    assert [s["vertices"] for s in report["geometry_samples"]] == [5, 5]
    path = store.release_path(rid)
    manifest = store.release(rid)
    quality = load_json(path / "quality.json")
    quality["coverage"][0]["observation_count"] += 1
    atomic_json(path / "quality.json", quality)
    manifest["artifacts"]["quality.json"] = file_digest(path / "quality.json")
    atomic_json(path / "manifest.json", manifest)
    # Even if the manifest hash matches, independent source counts must detect the defect.
    with pytest.raises(ValueError, match="accepted_coverage_mismatch"):
        audit(store, rid)
    quality["coverage"][0]["observation_count"] -= 1
    atomic_json(path / "quality.json", quality)
    manifest["artifacts"]["quality.json"] = file_digest(path / "quality.json")
    # Replace original geometry with another valid polygon, and update the
    # lineage hash and manifest so only the independent coordinate audit detects it.
    table = pq.read_table(path / "zones.parquet")
    rows = table.to_pylist()
    rows[0]["geometry"] = rows[1]["geometry"]
    import pyarrow as pa

    pq.write_table(
        pa.Table.from_pylist(rows, schema=table.schema), path / "zones.parquet"
    )
    lineage = load_json(path / "lineage.json")
    lineage[0]["original_geometry_sha256"] = sha256(rows[0]["geometry"]).hexdigest()
    atomic_json(path / "lineage.json", lineage)
    for artifact in ("zones.parquet", "lineage.json"):
        manifest["artifacts"][artifact] = file_digest(path / artifact)
    atomic_json(path / "manifest.json", manifest)
    with pytest.raises(ValueError, match="source_edges_mismatch"):
        audit(store, rid)
