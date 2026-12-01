import copy
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import stat
import zipfile

import duckdb
import pytest
from shapely import from_wkb
from shapely.geometry import box

from propmetrics.archive import ArchiveLimits, extract_archive
from propmetrics.fixture import FIXTURE, create_fixture, make_archive
from propmetrics.identity import file_digest
from propmetrics.ingestion import normalize_fixture, geometry_pair
from propmetrics.storage import Store, load_json


@pytest.fixture
def source():
    return load_json(FIXTURE)


def test_fixture_exact_rows_and_geometry(tmp_path):
    store = Store(tmp_path)
    sid = create_fixture(tmp_path)
    snapshot = store.active()
    assert snapshot["snapshot_id"] == sid
    rows = []
    for link in snapshot["identity"]["date_releases"]:
        release = store.release_path(link["release_id"])
        with duckdb.connect() as conn:
            rows += conn.execute(
                "SELECT reference_date, municipality_id, source_zone_id, eur_per_m2, display_geometry FROM read_parquet(?) WHERE land_use_code = ? ORDER BY source_zone_id",
                [str(release / "zones.parquet"), "RES"],
            ).fetchall()
        report = load_json(release / "quality.json")
        assert (
            report["source_count"],
            report["accepted_count"],
            report["rejected_count"],
        ) == (4, 4, 0)
    assert [(str(d), m, z, v) for d, m, z, v, _ in rows] == [
        (d, m, z, Decimal(v))
        for d, m, z, v in [
            ("2023-01-01", "00000001", "z1", "100"),
            ("2023-01-01", "00000001", "z2", "300"),
            ("2023-01-01", "00000002", "z3", "400"),
            ("2024-01-01", "00000001", "z1", "150"),
            ("2024-01-01", "00000002", "z3", "500"),
            ("2024-01-01", "00000001", "z4", "450"),
        ]
    ]
    geometry = from_wkb(rows[0][-1])
    assert geometry.intersects(box(7.010, 51.002, 7.015, 51.008))
    assert not geometry.intersects(box(7.011, 51.002, 7.015, 51.008))
    assert create_fixture(tmp_path) == sid


@pytest.mark.parametrize(
    "bad_name", ["../escape", "/absolute", "C:/bad", "folder\\bad"]
)
def test_archive_paths(tmp_path, bad_name):
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(bad_name, "bad")
    with pytest.raises(ValueError, match="unsafe_archive_member"):
        extract_archive(archive, tmp_path / "extracted")
    assert not (tmp_path / "extracted").exists()


def test_archive_symlink_duplicate_bomb_and_sidecars(tmp_path):
    for names, reason in [
        (["foo.shp"], "missing_layer_sidecars"),
        (["foo.shp", "bar.shp"], "ambiguous_layer"),
        (["Foo", "foo"], "duplicate_archive_member"),
    ]:
        archive = tmp_path / "bad.zip"
        with zipfile.ZipFile(archive, "w") as z:
            for name in names:
                z.writestr(name, "data")
        with pytest.raises(ValueError, match=reason):
            extract_archive(archive, tmp_path / "extracted")
    with zipfile.ZipFile(archive, "w") as z:
        info = zipfile.ZipInfo("link")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        z.writestr(info, "/etc")
    with pytest.raises(ValueError, match="unsafe_archive_member"):
        extract_archive(archive, tmp_path / "extracted")
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("bomb", "a" * 100000)
    with pytest.raises(ValueError, match="archive_expansion_limit"):
        extract_archive(archive, tmp_path / "extracted", limits=ArchiveLimits(ratio=5))


def test_reject_ledger_and_failed_promotion(tmp_path, source):
    root = tmp_path / "store"
    store = Store(root)
    old = create_fixture(root)
    row = source["rows"][0]
    for i, changes in enumerate(
        [
            {"eur_per_m2": "NaN"},
            {"eur_per_m2": "0"},
            {"eur_per_m2": "-1"},
            {"reference_date": "2023-02-31"},
            {"municipality_id": "unknown"},
            {"land_use_code": "unknown"},
            {"geometry": None},
            {"eur_per_m2": "1,25"},
        ]
    ):
        source["rows"].append({**row, "source_zone_id": f"invalid-{i}", **changes})
    source["rows"].append(copy.deepcopy(row))
    archive = make_archive(tmp_path / "bad.zip", source)
    with pytest.raises(ValueError, match="checksum_mismatch"):
        normalize_fixture(store, archive, expected_sha256="0" * 64)
    rid = normalize_fixture(store, archive, expected_sha256=file_digest(archive))
    quality = load_json(store.release_path(rid) / "quality.json")
    assert (
        quality["source_count"],
        quality["accepted_count"],
        quality["rejected_count"],
    ) == (17, 8, 9)
    assert {r["reason"]: r["count"] for r in quality["rejected_by_reason"]} == {
        "invalid_value": 4,
        "invalid_date": 1,
        "unknown_municipality": 1,
        "unknown_land_use": 1,
        "invalid_geometry": 1,
        "exact_duplicate": 1,
    }
    with pytest.raises(ValueError, match="candidate_has_rejects"):
        store.publish([rid])
    assert store.active()["snapshot_id"] == old
    source["rows"].append({**row, "eur_per_m2": "101"})
    with pytest.raises(RuntimeError, match="conflicting_zone_key"):
        normalize_fixture(store, make_archive(archive, source))
    assert store.active()["snapshot_id"] == old
    del source["source_crs"]
    with pytest.raises(ValueError, match="unknown_crs"):
        normalize_fixture(store, make_archive(archive, source))


def test_corrected_retained_rollback_concurrent_read(tmp_path):
    store = Store(tmp_path)
    first = create_fixture(tmp_path)

    def read():
        snap = store.active()
        rid = snap["identity"]["date_releases"][1]["release_id"]
        with duckdb.connect() as con:
            values = con.execute(
                "SELECT eur_per_m2 FROM read_parquet(?) WHERE municipality_id=? AND land_use_code=? ORDER BY eur_per_m2",
                [str(store.release_path(rid) / "zones.parquet"), "00000001", "RES"],
            ).fetchall()
        return snap["snapshot_id"], values

    with ThreadPoolExecutor(max_workers=4) as pool:
        pending = [pool.submit(read) for _ in range(12)]
        second = create_fixture(tmp_path, corrected=True)
        pending += [pool.submit(read) for _ in range(12)]
        results = [f.result() for f in pending]
    assert first != second
    assert all(
        v == [(Decimal(150),), (Decimal(450 if s == first else 550),)]
        for s, v in results
    )
    assert store.snapshot(first)["snapshot_id"] == first
    store.rollback(first)
    assert Store(tmp_path).active()["snapshot_id"] == first
    rid = store.active()["identity"]["release_ids"][0]
    with (store.release_path(rid) / "zones.parquet").open("ab") as f:
        f.write(b"corrupt")
    with pytest.raises(ValueError, match="corrupt_release_artifact"):
        store.active()


def test_crs_control():
    # UTM 32N central meridian intersects equator at (500000, 0).
    raw = {
        "type": "Polygon",
        "coordinates": [
            [[500000, 0], [500001, 0], [500001, 1], [500000, 1], [500000, 0]]
        ],
    }
    original, display = geometry_pair(raw, "EPSG:25832")
    assert original.bounds[0] == 500000
    assert display.bounds[0] == pytest.approx(9, abs=1e-8)
    assert display.bounds[1] == pytest.approx(0, abs=1e-8)


def test_catalog_pointer_corruption_fails_closed(tmp_path):
    store = Store(tmp_path)
    sid = create_fixture(tmp_path)
    (tmp_path / "active.json").write_text('{"generation":"g1-invalid"}')
    with pytest.raises(ValueError, match="invalid_identity"):
        Store(tmp_path).active()
    with pytest.raises(ValueError, match="invalid_identity"):
        store.rollback(sid)


def test_official_gate_and_missing_fields(tmp_path, source):
    store = Store(tmp_path / "store")
    archive = tmp_path / "source.zip"
    source["data_kind"] = "official"
    with pytest.raises(ValueError, match="official_mapping_not_implemented"):
        normalize_fixture(store, make_archive(archive, source))
    source["data_kind"] = "synthetic"
    del source["rows"][0]["source_zone_id"]
    with pytest.raises(ValueError, match="missing_source_columns"):
        normalize_fixture(store, make_archive(archive, source))
    assert not (store.root / "active.json").exists()
