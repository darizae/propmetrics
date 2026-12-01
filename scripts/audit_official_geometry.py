"""Offline independent coverage and source-coordinate audit of retained NRW releases.

This is an additional audit, not a promotion or a new source acquisition. Read
raw DBF records and SHP rings directly; do not call the production normalizer.
"""

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import shutil
import tempfile
import zipfile

import pyarrow.parquet as pq
import shapefile
from pyproj import CRS, Transformer
from shapely import from_wkb

from propmetrics.identity import file_digest
from propmetrics.storage import Store, atomic_json, load_json


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def ring_edges(rings, precision=None):
    """Undirected edge multiset: insensitive to ring start and orientation."""
    edges = Counter()
    for ring in rings:
        points = [
            tuple(p[:2])
            if precision is None
            else tuple(round(v, precision) for v in p[:2])
            for p in ring
        ]
        require(len(points) >= 4 and points[0] == points[-1], "unclosed_ring")
        edges.update(tuple(sorted((a, b))) for a, b in zip(points, points[1:]))
    return edges


def polygon_rings(geom):
    require(geom.is_valid and not geom.is_empty, "invalid_stored_geometry")
    polygons = [geom] if geom.geom_type == "Polygon" else list(geom.geoms)
    require(all(p.geom_type == "Polygon" for p in polygons), "not_polygonal")
    return [list(r.coords) for p in polygons for r in (p.exterior, *p.interiors)]


def coverage(rows, day):
    counts = Counter()
    for row in rows:
        key = (row["municipality_id"], row["land_use_code"])
        require(row["reference_date"] == day, "coverage_date_mismatch")
        require(key not in counts, "duplicate_coverage_group")
        counts[key] = row["observation_count"]
    return counts


def audit(store, rid, sample_size=64):
    m = store.release(rid)
    day = m["reference_dates"][0]
    require(m["identity"]["data_kind"] == "official", "not_official")
    path = store.release_path(rid)
    quality = load_json(path / "quality.json")
    lineage_rows = load_json(path / "lineage.json")
    lineage = {x["row_index"]: x for x in lineage_rows}
    rejects = {x["row_index"]: x for x in quality["rejects"]}
    require(
        len(lineage) == len(lineage_rows) and len(rejects) == len(quality["rejects"]),
        "duplicate_row_index",
    )
    sha = m["sources"][0]["archive_sha256"]
    raw = store.root / "raw" / (sha + ".zip")
    require(file_digest(raw) == sha, "archive_checksum_mismatch")
    scalar_columns = [
        "source_zone_id",
        "municipality_id",
        "land_use_code",
        "eur_per_m2",
        "reference_date",
    ]
    rows = pq.read_table(path / "zones.parquet", columns=scalar_columns).to_pylist()
    by_key = {r["source_zone_id"]: r for r in rows}
    require(
        len(by_key) == len(rows) == len(lineage)
        and set(by_key) == {x["source_zone_id"] for x in lineage.values()},
        "duplicate_or_missing_accepted_key",
    )
    source_counts, accepted_counts, reject_counts = Counter(), Counter(), Counter()
    source_keys = set()
    names = defaultdict(set)
    base = f"BRW_{day[:4]}_Polygon"
    with zipfile.ZipFile(raw) as z, z.open(base + ".dbf") as dbf:
        require(
            CRS.from_wkt(z.read(base + ".prj").decode()).to_epsg() == 25832,
            "unexpected_source_crs",
        )
        require(
            z.read(base + ".cpg").decode().strip().upper() == "UTF-8",
            "unexpected_source_encoding",
        )
        with shapefile.Reader(dbf=dbf, encoding="utf-8") as reader:
            n = reader.numRecords
            require(
                set(lineage).isdisjoint(rejects)
                and set(lineage) | set(rejects) == set(range(n)),
                "lineage_partition",
            )
            for i, record in enumerate(
                reader.iterRecords(
                    fields=["GESL", "GENA", "WNUM", "STAG", "NUTA", "BRW"]
                )
            ):
                a = record.as_dict()
                key = (a["GESL"], a["NUTA"])
                names[key[0]].add(a["GENA"])
                source_counts[key] += 1
                source_key = a["GESL"] + ":" + a["WNUM"]
                require(source_key not in source_keys, "duplicate_source_key")
                source_keys.add(source_key)
                require(a["STAG"] == day, "source_date_mismatch")
                if i in rejects:
                    r = rejects[i]
                    require(
                        key == (r["municipality_id"], r["land_use_code"]),
                        "reject_scope_mismatch",
                    )
                    reject_counts[r["reason"]] += 1
                else:
                    require(
                        lineage[i]["source_zone_id"] == source_key,
                        "lineage_key_mismatch",
                    )
                    row = by_key[source_key]
                    require(
                        (
                            row["municipality_id"],
                            row["land_use_code"],
                            str(row["reference_date"]),
                            row["eur_per_m2"],
                        )
                        == (*key, day, Decimal(a["BRW"].replace(",", "."))),
                        "source_scalar_mismatch",
                    )
                    accepted_counts[key] += 1
    ambiguous = {k: sorted(v) for k, v in names.items() if len(v) > 1}
    require(ambiguous == quality["ambiguous_municipalities"], "ambiguous_name_mismatch")
    require(
        all(
            r["municipality_id"] in ambiguous
            if r["reason"] == "ambiguous_municipality_name"
            else r["municipality_id"] not in ambiguous
            for r in rejects.values()
        ),
        "ambiguous_rejection_mismatch",
    )
    require(
        all(k[0] not in ambiguous for k in accepted_counts),
        "ambiguous_municipality_accepted",
    )
    require(
        source_counts == coverage(quality["source_coverage"], day),
        "source_coverage_mismatch",
    )
    require(
        accepted_counts == coverage(quality["coverage"], day),
        "accepted_coverage_mismatch",
    )
    require(
        reject_counts
        == {r["reason"]: r["count"] for r in quality["rejected_by_reason"]},
        "reject_reason_mismatch",
    )
    require(
        n == quality["source_count"]
        and len(rows) == quality["accepted_count"]
        and len(rejects) == quality["rejected_count"],
        "quality_totals_mismatch",
    )
    dictionary = load_json(path / "dictionary.json")["municipalities"]
    require(
        set(dictionary) == {m for m, _ in accepted_counts},
        "municipality_dictionary_scope",
    )
    require(
        all(dictionary[k]["name"] == next(iter(names[k])) for k in dictionary),
        "municipality_dictionary_name",
    )

    # Evenly spaced accepted source indexes, including the first and last.
    # Direct SHP/SHX streams copied to bounded temporary local files; no extractall.
    indices = sorted(lineage)
    count = min(sample_size, len(indices))
    require(count > 0, "empty_sample")
    chosen = [
        indices[i * (len(indices) - 1) // max(1, count - 1)] for i in range(count)
    ]
    chosen_keys = [lineage[i]["source_zone_id"] for i in chosen]
    geometries = {
        r["source_zone_id"]: r
        for r in pq.read_table(
            path / "zones.parquet",
            columns=[
                "source_zone_id",
                "geometry",
                "display_geometry",
                "bbox_w",
                "bbox_s",
                "bbox_e",
                "bbox_n",
            ],
            filters=[("source_zone_id", "in", chosen_keys)],
        ).to_pylist()
    }
    projector = Transformer.from_crs("EPSG:25832", "EPSG:4326", always_xy=True)
    samples = []
    with (
        tempfile.TemporaryDirectory(prefix="pm-coordinate-audit-") as tmp,
        zipfile.ZipFile(raw) as z,
    ):
        for ext in (".shp", ".shx"):
            with (
                z.open(base + ext) as src,
                (Path(tmp) / (base + ext)).open("wb") as dst,
            ):
                shutil.copyfileobj(src, dst)
        with shapefile.Reader(
            shp=str(Path(tmp) / (base + ".shp")), shx=str(Path(tmp) / (base + ".shx"))
        ) as reader:
            require(reader.numShapes == n, "source_shape_count")
            for i in chosen:
                key = lineage[i]["source_zone_id"]
                source = reader.shape(i)
                offsets = list(source.parts) + [len(source.points)]
                rings = [source.points[a:b] for a, b in zip(offsets, offsets[1:])]
                row = geometries[key]
                original, display = (
                    from_wkb(row["geometry"]),
                    from_wkb(row["display_geometry"]),
                )
                require(
                    sha256(row["geometry"]).hexdigest()
                    == lineage[i]["original_geometry_sha256"],
                    "lineage_geometry_hash",
                )
                require(
                    ring_edges(rings) == ring_edges(polygon_rings(original)),
                    "source_edges_mismatch",
                )
                projected = []
                for ring in rings:
                    x, y = projector.transform(
                        [p[0] for p in ring], [p[1] for p in ring]
                    )
                    projected.append(list(zip(x, y)))
                require(
                    ring_edges(projected, 8) == ring_edges(polygon_rings(display), 8),
                    "projected_edges_mismatch",
                )
                bounds = tuple(row[k] for k in ("bbox_w", "bbox_s", "bbox_e", "bbox_n"))
                require(bounds == display.bounds, "covering_bounds_mismatch")
                # Independent signed area from raw ESRI rings (outer CW, holes CCW).
                area = -sum(
                    sum(
                        (a[0] - ring[0][0]) * (b[1] - ring[0][1])
                        - (b[0] - ring[0][0]) * (a[1] - ring[0][1])
                        for a, b in zip(ring, ring[1:])
                    )
                    / 2
                    for ring in rings
                )
                require(
                    abs(area - original.area) <= max(1e-5, original.area * 1e-9),
                    "source_area_mismatch",
                )
                samples.append(
                    {
                        "source_row": i,
                        "source_zone_id": key,
                        "rings": len(rings),
                        "vertices": sum(map(len, rings)),
                        "geometry_sha256": lineage[i]["original_geometry_sha256"],
                        "bbox": bounds,
                    }
                )
    return {
        "release_id": rid,
        "archive_sha256": sha,
        "reference_date": day,
        "source_count": n,
        "accepted_count": len(rows),
        "rejected_count": len(rejects),
        "source_coverage_groups": len(source_counts),
        "accepted_coverage_groups": len(accepted_counts),
        "accepted_municipalities": len(dictionary),
        "ambiguous_municipalities": len(ambiguous),
        "rejected_by_reason": dict(reject_counts),
        "geometry_samples": samples,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default="data/v2-official")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--samples", type=int, default=64)
    args = parser.parse_args()
    require(1 <= args.samples <= 512, "invalid_sample_size")
    store = Store(args.root)
    active = store.active()
    report = {
        "snapshot_id": active["snapshot_id"],
        "method": "Direct raw DBF reconciliation; evenly spaced raw SHP ring/edge and signed area checks; independently projected coordinates to 8 decimals using the same installed PROJ library.",
        "releases": [
            audit(store, rid, args.samples) for rid in active["identity"]["release_ids"]
        ],
    }
    atomic_json(args.output, report)
    print(
        "verified",
        report["snapshot_id"],
        [len(r["geometry_samples"]) for r in report["releases"]],
    )


if __name__ == "__main__":
    main()
