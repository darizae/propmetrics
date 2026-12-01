"""Independent local verification of official candidates and explicit promotion.

Read source DBF directly and compare every accepted scalar record, reconcile
rejections, independently compare demo cohorts, and sample projected geometry.
No historical comparability is inferred from common source codes.
"""

import argparse
from collections import Counter
from decimal import Decimal
from statistics import median
from pathlib import Path
import zipfile

import pyarrow.parquet as pq
import shapefile
from shapely import from_wkb
from pyproj import Transformer

from .identity import digest, file_digest
from .storage import Store, load_json, atomic_json

LIMITS = {
    "ambiguous_municipality_name": Decimal("0.04"),
    "invalid_geometry": Decimal("0.01"),
    "invalid_value": Decimal("0.002"),
}
DEMO = {"05111000": "W", "05315000": "WA"}


def verify(store, rid):
    m = store.release(rid)
    if m["identity"]["data_kind"] != "official" or m["identity"][
        "processing_version"
    ] not in ("nrw-shape-1", "nrw-shape-2", "nrw-shape-3"):
        raise ValueError("unsupported_review_candidate")
    path = store.release_path(rid)
    q = load_json(path / "quality.json")
    source = m["sources"][0]
    sha = source["archive_sha256"]
    raw = store.root / "raw" / (sha + ".zip")
    if file_digest(raw) != sha:
        raise ValueError("source_checksum_mismatch")
    counts = Counter(x["reason"] for x in q["rejects"])
    n = q["source_count"]
    if (
        not n
        or sum(counts.values()) != q["rejected_count"]
        or sum(counts.values()) / n > 0.05
    ):
        raise ValueError("excessive_rejections")
    if any(k not in LIMITS or Decimal(v) / n > LIMITS[k] for k, v in counts.items()):
        raise ValueError("rejection_threshold_exceeded")
    if dict(counts) != {x["reason"]: x["count"] for x in q["rejected_by_reason"]}:
        raise ValueError("reject_reason_mismatch")
    rejected = {x["row_index"]: x for x in q["rejects"]}
    lineage = load_json(path / "lineage.json")
    by_index = {x["row_index"]: x["source_zone_id"] for x in lineage}
    if (
        len(rejected) != len(q["rejects"])
        or len(by_index) != len(lineage)
        or set(rejected) & set(by_index)
        or set(rejected) | set(by_index) != set(range(n))
    ):
        raise ValueError("lineage_reconciliation_failed")
    cols = [
        "source_zone_id",
        "municipality_id",
        "land_use_code",
        "eur_per_m2",
        "reference_date",
    ]
    rows = pq.read_table(path / "zones.parquet", columns=cols).to_pylist()
    accepted = {x["source_zone_id"]: x for x in rows}
    if (
        len(rows) != len(accepted)
        or len(accepted) != len(lineage)
        or len(accepted) != q["accepted_count"]
    ):
        raise ValueError("accepted_reconciliation_failed")
    day = m["reference_dates"][0]
    year = day[:4]
    base = f"BRW_{year}_Polygon"
    cohorts = {k: [] for k in DEMO}
    sampled = []
    names = Counter()
    # Separate direct archive reader and Decimal parsing, not the normalizer.
    with zipfile.ZipFile(raw) as z, z.open(base + ".dbf") as dbf:
        with shapefile.Reader(dbf=dbf, encoding="latin1") as reader:
            if reader.numRecords != n:
                raise ValueError("source_count_mismatch")
            for i, record in enumerate(reader.iterRecords()):
                a = record.as_dict()
                if a["STAG"] != day:
                    raise ValueError("source_date_mismatch")
                code = a["GESL"]
                names[code] += 1
                if i in rejected:
                    if code in DEMO and a["NUTA"] == DEMO[code]:
                        raise ValueError("demo_cohort_rejected")
                    if (
                        rejected[i]["municipality_id"] != code
                        or rejected[i]["land_use_code"] != a["NUTA"]
                    ):
                        raise ValueError("rejected_record_mismatch")
                    continue
                key = code + ":" + a["WNUM"]
                row = accepted[by_index[i]]
                value = Decimal(a["BRW"].replace(",", "."))
                if (key, code, a["NUTA"], value, day) != (
                    row["source_zone_id"],
                    row["municipality_id"],
                    row["land_use_code"],
                    row["eur_per_m2"],
                    str(row["reference_date"]),
                ):
                    raise ValueError("source_scalar_mismatch")
                if code in DEMO and a["NUTA"] == DEMO[code]:
                    cohorts[code].append(value)
                if len(sampled) < 4 or (
                    code in DEMO
                    and a["NUTA"] == DEMO[code]
                    and not any(s["municipality_id"] == code for s in sampled)
                ):
                    sampled.append(
                        {
                            "row_index": i,
                            "source_zone_id": key,
                            "municipality_id": code,
                            "value": str(value),
                        }
                    )
    keys = {x["source_zone_id"] for x in sampled}
    table = pq.read_table(
        path / "zones.parquet",
        columns=["source_zone_id", "geometry", "display_geometry"]
        + (
            ["bbox_w", "bbox_s", "bbox_e", "bbox_n"]
            if m["identity"]["processing_version"] in ("nrw-shape-2", "nrw-shape-3")
            else []
        ),
        filters=[("source_zone_id", "in", list(keys))],
    ).to_pylist()
    tr = Transformer.from_crs(25832, 4326, always_xy=True)
    for row in table:
        a, b = from_wkb(row["geometry"]), from_wkb(row["display_geometry"])
        pa = a.representative_point()
        x, y = tr.transform(pa.x, pa.y)
        # Independent point transformation must fall inside display bounds (small tolerance).
        w, s, e, north = b.bounds
        if (
            "bbox_w" in row
            and tuple(row[k] for k in ("bbox_w", "bbox_s", "bbox_e", "bbox_n"))
            != b.bounds
        ):
            raise ValueError("sample_covering_bbox_mismatch")
        if not (
            a.is_valid
            and b.is_valid
            and w - 1e-6 <= x <= e + 1e-6
            and s - 1e-6 <= y <= north + 1e-6
        ):
            raise ValueError("sample_geometry_mismatch")
        for sample in sampled:
            if sample["source_zone_id"] == row["source_zone_id"]:
                sample["display_bbox"] = list(b.bounds)
    if len(table) != len(keys) or any(not v for v in cohorts.values()):
        raise ValueError("sample_missing")
    return {
        "release_id": rid,
        "manifest_sha256": digest(m),
        "archive_sha256": sha,
        "date": day,
        "source_count": q["source_count"],
        "accepted_count": len(accepted),
        "rejected_count": len(rejected),
        "rejected_by_reason": dict(counts),
        "excluded_municipality_codes": sorted(q["ambiguous_municipalities"]),
        "optional_diagnostics": dict(Counter(x["reason"] for x in q["diagnostics"])),
        "source_scalar_rows_verified": len(accepted),
        "demo_exact_codes": {
            k: {"land_use_code": DEMO[k], "count": len(v), "median": str(median(v))}
            for k, v in cohorts.items()
        },
        "geometry_samples": sampled,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", default="data/v2-official")
    p.add_argument("--output", required=True)
    p.add_argument(
        "--publish",
        action="store_true",
        help="Explicitly activate only verified candidates",
    )
    p.add_argument("release_ids", nargs="+")
    args = p.parse_args()
    store = Store(args.root)
    review = {
        "review_version": "nrw-local-1",
        "policy": "All scalar rows independently verified; ambiguous municipality codes quarantined; no historical equivalence inferred.",
        "thresholds": {"total": "0.05", **{k: str(v) for k, v in LIMITS.items()}},
        "releases": [verify(store, rid) for rid in sorted(args.release_ids)],
    }
    atomic_json(Path(args.output), review)
    print("review", digest(review), flush=True)
    if args.publish:
        sid = store.publish(
            args.release_ids,
            official_review=review,
            default_cohorts=[
                {
                    "reference_date": x["date"],
                    "land_use_code": "W",
                    "canonical_cohort_id": None,
                }
                for x in review["releases"]
            ],
        )
        print("published", sid, flush=True)


if __name__ == "__main__":
    main()
