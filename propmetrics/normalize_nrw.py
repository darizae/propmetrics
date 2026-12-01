"""Normalize reviewed NRW 2023/2024 shapefiles, never infer or repair geometry/IDs."""

import argparse
from collections import Counter, defaultdict
import hashlib
import os
from pathlib import Path
import re
import tempfile

import pyarrow as pa
import pyarrow.parquet as pq
from pyproj import CRS, Transformer
import shapefile
from shapely import get_coordinates, transform
from shapely.geometry import shape
from shapely.errors import GEOSException

from .acquire_nrw import BASE, LICENSE_URL, PUBLISHER, SUPPORTED, MODEL
from .archive import ArchiveLimits, extract_archive
from .identity import canonical, digest, file_digest, parse_date, parse_decimal
from .storage import Store, atomic_json, load_json, sync_dir

PROCESSING = "nrw-shape-3"
MAPPING = "nrw-brw-4.1-1"
# Exact codes preserved, including slash combinations. English labels are descriptions
# of the individual documented NUTA codes, never a new pooled classification.
LABELS = {
    "A": "Arable land",
    "AB": "Extraction land",
    "CA": "Campsite",
    "EGA": "Commercial horticulture",
    "F": "Forestry",
    "FGA": "Leisure garden",
    "FH": "Cemetery",
    "FP": "Airport / airfield",
    "G": "Commercial building land",
    "GB": "Public-purpose building land",
    "GE": "Commercial area",
    "GF": "Non-building public-purpose land",
    "GI": "Industrial area",
    "GR": "Grassland",
    "KGA": "Allotment garden",
    "KUP": "Short-rotation / agroforestry",
    "L": "Agricultural land",
    "LG": "Storage area",
    "M": "Mixed building land",
    "MD": "Village area",
    "MDW": "Rural residential area",
    "MI": "Mixed-use area",
    "MK": "Core area",
    "MU": "Urban area",
    "PG": "Private green space",
    "PP": "Private parking",
    "S": "Special-purpose building land",
    "SE": "Recreation special area",
    "SG": "Other private land",
    "SK": "Special-crop land",
    "SN": "Special-use land",
    "SO": "Other special area",
    "SPO": "Sports area",
    "UN": "Unproductive land",
    "W": "Residential building land",
    "WA": "General residential area",
    "WB": "Special residential area",
    "WF": "Water area",
    "WG": "Vineyard",
    "WR": "Pure residential area",
    "WS": "Small settlement area",
}
REQUIRED = {
    "GESL",
    "GENA",
    "WNUM",
    "BRWZNR",
    "BRW",
    "STAG",
    "NUTA",
    "BRKE",
    "ENTW",
    "PLZ",
    "ORTST",
}
# Historical archives include a few hundred unrelated methodology PDFs. Still
# cap every member and aggregate expanded size; never open/execute the PDFs.
LIMITS = ArchiveLimits(members=1024)
CRS_SOURCE = CRS.from_epsg(25832)
CRS_DISPLAY = CRS.from_epsg(4326)
PROJECT = Transformer.from_crs(CRS_SOURCE, CRS_DISPLAY, always_xy=True)


def decode_text(value):
    # Latin1 is only a reversible bytes bridge from PyShp, not source encoding.
    return value.encode("latin1").decode("utf-8", errors="strict")


def source_id(ags, number):
    if not re.fullmatch(r"05[0-9]{6}", ags) or not re.fullmatch(r"[0-9]{1,7}", number):
        raise ValueError("invalid_source_id")
    # WNUM is documented within municipality; numeric polygon BRWZNR alone repeats.
    return f"{ags}:{number}"


def source_value(raw):
    if not re.fullmatch(r"[0-9]{1,5}(?:,[0-9]{1,2})?", raw):
        raise ValueError("invalid_value")
    value = parse_decimal(raw.replace(",", "."))
    if value <= 0:
        raise ValueError("invalid_value")
    return value


def validate_geometry(raw):
    if raw.shapeType != shapefile.POLYGON or not raw.points:
        raise ValueError("invalid_geometry")
    try:
        # Shape rings are interpreted per ESRI polygon orientation. Reject invalid
        # topology instead of make_valid/buffer(0) changing analytical selection.
        geom = shape(raw.__geo_interface__)
        if (
            geom.geom_type not in ("Polygon", "MultiPolygon")
            or geom.is_empty
            or not geom.is_valid
        ):
            raise ValueError("invalid_geometry")
        if not __import__("numpy").isfinite(get_coordinates(geom)).all():
            raise ValueError("invalid_geometry")
        display = transform(geom, PROJECT.transform, interleaved=False)
        west, south, east, north = display.bounds
        if (
            not display.is_valid
            or display.is_empty
            or not (5 <= west <= east <= 10 and 50 <= south <= north <= 53)
        ):
            raise ValueError("invalid_geometry")
        return geom.wkb, display.wkb, (west, south, east, north)
    except (GEOSException, ValueError, TypeError, IndexError, AttributeError):
        raise ValueError("invalid_geometry") from None


def schema():
    geo = dict(
        version="1.1.0",
        primary_column="geometry",
        columns={
            key: dict(
                encoding="WKB",
                geometry_types=["MultiPolygon", "Polygon"],
                crs=crs.to_json_dict(),
            )
            for key, crs in (
                ("geometry", CRS_SOURCE),
                ("display_geometry", CRS_DISPLAY),
            )
        },
    )
    return pa.schema(
        [
            ("release_id", pa.string()),
            ("reference_date", pa.date32()),
            ("source_zone_id", pa.string()),
            ("municipality_id", pa.string()),
            ("land_use_code", pa.string()),
            ("eur_per_m2", pa.decimal128(26, 8)),
            ("geometry", pa.binary()),
            ("display_geometry", pa.binary()),
            ("bbox_w", pa.float64()),
            ("bbox_s", pa.float64()),
            ("bbox_e", pa.float64()),
            ("bbox_n", pa.float64()),
            ("district", pa.string()),
            ("plz", pa.string()),
        ],
        metadata={b"geo": canonical(geo)},
    )


def normalize(store, year, checksum):
    if (
        type(year) is not int
        or year not in SUPPORTED
        or not re.fullmatch(r"[0-9a-f]{64}", checksum)
    ):
        raise ValueError("invalid_official_source_identity")
    day = f"{year}-01-01"
    source_key = f"nrw-brw-{year}"
    raw = store.root / "raw" / (checksum + ".zip")
    receipt = load_json(store.root / "receipts" / f"{source_key}-{checksum}.json")
    if (
        receipt["source_key"] != source_key
        or receipt["archive_sha256"] != checksum
        or receipt["url"] != BASE + f"BRW_{year}_EPSG25832_Shape.zip"
        or receipt["license_url"] != LICENSE_URL
        or receipt["publisher"] != PUBLISHER
        or receipt["archive_bytes"] != raw.stat().st_size
        or file_digest(raw) != checksum
        or raw.stat().st_size > LIMITS.compressed
    ):
        raise ValueError("invalid_official_source_receipt")
    # Bind all mapping/quality choices and rights, not retrieval timestamp.
    interpretation = dict(
        source_crs="EPSG:25832",
        units="EUR/m2",
        precision="BRW character field; decimal comma, up to 5 integer and 2 fractional digits",
        source_key="GESL:WNUM, date-scoped",
        zone_geometry_key="BRWZNR not globally unique",
        source_schema="BRW_Datenmodell v4.1; shapefile character fields",
        data_model=MODEL,
        license_url=LICENSE_URL,
        label_mapping=LABELS,
        duplicate_policy="fail_duplicate_key",
        ambiguous_municipality="quarantine all rows of any GESL with multiple GENA strings in this archive; no name or geometry repair",
        district_encoding="strict UTF-8 per CPG; invalid optional text becomes null and counted",
        optional_plz="five ASCII digits else null and counted",
        geometry="original EPSG:25832 and unsimplified WGS84; invalid topology or out-of-region bounds rejected; exact WGS84 bounding columns for safe candidate prefilter",
        cohort="exact NUTA code; never merge W/WA/WR or infer historical comparability",
        archive_members=LIMITS.members,
        parquet_writer="pyarrow-" + pa.__version__,
    )
    identity = dict(
        data_kind="official",
        source_archives=[dict(source_key=source_key, sha256=checksum)],
        schema_version="1",
        processing_version=PROCESSING,
        mapping_version=MAPPING,
        config_sha256=digest(interpretation),
    )
    rid = "r1-" + digest(identity)
    target = store.release_path(rid)
    with store.writer():
        if target.exists():
            store.release(rid)
            return rid
        with tempfile.TemporaryDirectory(
            dir=store.root, prefix="candidate-nrw-"
        ) as tmp:
            work = Path(tmp)
            layer = f"BRW_{year}_Polygon.shp"
            extract_archive(raw, work / "extracted", limits=LIMITS, layer=layer)
            path = work / "extracted" / layer
            if (
                path.with_suffix(".cpg").read_text().strip().upper() != "UTF-8"
                or CRS.from_wkt(path.with_suffix(".prj").read_text()).to_epsg() != 25832
            ):
                raise ValueError("unknown_source_crs_or_encoding")
            with shapefile.Reader(str(path), encoding="latin1") as reader:
                fields = {f[0]: f for f in reader.fields[1:]}
                if not REQUIRED <= fields.keys() or any(
                    fields[k][1] != "C" for k in REQUIRED
                ):
                    raise ValueError("unknown_source_schema")
                if (
                    reader.shapeType != shapefile.POLYGON
                    or reader.numRecords != reader.numShapes
                ):
                    raise ValueError("record_geometry_count_mismatch")
                names = defaultdict(set)
                source_counts = Counter()
                seen = set()
                for row in reader.iterRecords(fields=sorted(REQUIRED)):
                    attrs = row.as_dict()
                    if attrs["STAG"] != day:
                        raise ValueError("unexpected_reference_date")
                    zone = source_id(attrs["GESL"], attrs["WNUM"])
                    if zone in seen:
                        raise ValueError("conflicting_zone_key")
                    seen.add(zone)
                    name = decode_text(attrs["GENA"])
                    if not name or not name.strip():
                        raise ValueError("invalid_municipality_name")
                    names[attrs["GESL"]].add(name)
                    source_counts[(attrs["GESL"], attrs["NUTA"])] += 1
                if len(seen) != reader.numRecords:
                    raise ValueError("deleted_or_missing_source_records")
                ambiguous = {k: sorted(v) for k, v in names.items() if len(v) != 1}
                municipalities = {
                    k: dict(name=next(iter(v)), district=None, region=None)
                    for k, v in sorted(names.items())
                    if k not in ambiguous
                }
                uses = {}
                for _, code in source_counts:
                    if not code or any(part not in LABELS for part in code.split("/")):
                        raise ValueError("unknown_land_use")
                    uses[code] = dict(
                        label=" / ".join(LABELS[p] for p in code.split("/")),
                        taxonomy_version=MAPPING,
                        canonical_cohorts=[],
                    )
                candidate = work / "release"
                candidate.mkdir()
                rejects, lineage, diagnostics = [], [], []
                accepted_counts = Counter()
                min_value = max_value = None
                batch = []
                written = 0
                expected_day = parse_date(day)
                with pq.ParquetWriter(
                    candidate / "zones.parquet", schema(), compression="zstd"
                ) as writer:
                    for idx, record in enumerate(
                        reader.iterShapeRecords(fields=sorted(REQUIRED))
                    ):
                        a = record.record.as_dict()
                        # Source archive digest + exact record index + lossless raw field values.
                        fingerprint = digest(
                            dict(archive_sha256=checksum, row_index=idx, fields=a)
                        )
                        reason = None
                        try:
                            if a["GESL"] in ambiguous:
                                raise ValueError("ambiguous_municipality_name")
                            if a["BRKE"] != "1":
                                raise ValueError("not_zonal")
                            value = source_value(a["BRW"])
                            original, display, bounds = validate_geometry(record.shape)
                        except ValueError as exc:
                            reason = str(exc)
                        if reason:
                            rejects.append(
                                dict(
                                    row_index=idx,
                                    fingerprint=fingerprint,
                                    municipality_id=a["GESL"],
                                    land_use_code=a["NUTA"],
                                    reason=reason,
                                )
                            )
                            continue
                        zone = source_id(a["GESL"], a["WNUM"])
                        try:
                            district = decode_text(a["ORTST"]) or None
                            if district and any(ord(c) < 32 for c in district):
                                raise UnicodeError("control")
                        except UnicodeError:
                            district = None
                            diagnostics.append(
                                dict(
                                    row_index=idx,
                                    field="ORTST",
                                    reason="invalid_optional_utf8",
                                )
                            )
                        plz = a["PLZ"] if re.fullmatch(r"[0-9]{5}", a["PLZ"]) else None
                        if plz is None:
                            diagnostics.append(
                                dict(
                                    row_index=idx,
                                    field="PLZ",
                                    reason="invalid_optional_plz",
                                )
                            )
                        batch.append(
                            dict(
                                release_id=rid,
                                reference_date=expected_day,
                                source_zone_id=zone,
                                municipality_id=a["GESL"],
                                land_use_code=a["NUTA"],
                                eur_per_m2=value,
                                geometry=original,
                                display_geometry=display,
                                bbox_w=bounds[0],
                                bbox_s=bounds[1],
                                bbox_e=bounds[2],
                                bbox_n=bounds[3],
                                district=district,
                                plz=plz,
                            )
                        )
                        lineage.append(
                            dict(
                                row_index=idx,
                                fingerprint=fingerprint,
                                source_zone_id=zone,
                                reference_date=day,
                                original_geometry_sha256=hashlib.sha256(
                                    original
                                ).hexdigest(),
                                development_condition=a["ENTW"],
                                source_polygon_id=a["BRWZNR"],
                            )
                        )
                        accepted_counts[(a["GESL"], a["NUTA"])] += 1
                        min_value = (
                            value if min_value is None else min(min_value, value)
                        )
                        max_value = (
                            value if max_value is None else max(max_value, value)
                        )
                        written += 1
                        if len(batch) >= 128:
                            writer.write_table(
                                pa.Table.from_pylist(batch, schema=schema())
                            )
                            batch.clear()
                    if batch:
                        writer.write_table(pa.Table.from_pylist(batch, schema=schema()))
                if not written or written + len(rejects) != reader.numRecords:
                    raise ValueError("quality_count_mismatch")
                # No silent zero-coverage municipality: omit unavailable ones from
                # discovery; detailed coverage/diagnostics remain bound to release.
                municipalities = {
                    k: v
                    for k, v in municipalities.items()
                    if any(m == k for m, u in accepted_counts)
                }
                quality = dict(
                    source_count=reader.numRecords,
                    accepted_count=written,
                    rejected_count=len(rejects),
                    rejected_by_reason=[
                        dict(reason=k, count=v)
                        for k, v in sorted(
                            Counter(r["reason"] for r in rejects).items()
                        )
                    ],
                    coverage=[
                        dict(
                            reference_date=day,
                            municipality_id=m,
                            land_use_code=u,
                            observation_count=n,
                        )
                        for (m, u), n in sorted(accepted_counts.items())
                    ],
                    source_coverage=[
                        dict(
                            reference_date=day,
                            municipality_id=m,
                            land_use_code=u,
                            observation_count=n,
                        )
                        for (m, u), n in sorted(source_counts.items())
                    ],
                    rejects=rejects,
                    diagnostics=diagnostics,
                    ambiguous_municipalities=ambiguous,
                    value_range=[str(min_value), str(max_value)],
                    validator_version=PROCESSING,
                )
                for name, obj in (
                    ("quality.json", quality),
                    (
                        "dictionary.json",
                        dict(municipalities=municipalities, land_uses=uses),
                    ),
                    ("lineage.json", lineage),
                ):
                    atomic_json(candidate / name, obj)
                manifest = dict(
                    release_id=rid,
                    identity=identity,
                    reference_dates=[day],
                    source_crs="EPSG:25832",
                    analysis_crs="EPSG:25832",
                    display_crs="EPSG:4326",
                    sources=[receipt],
                    interpretation=interpretation,
                    artifacts={
                        name: file_digest(candidate / name)
                        for name in (
                            "zones.parquet",
                            "quality.json",
                            "dictionary.json",
                            "lineage.json",
                        )
                    },
                )
                atomic_json(candidate / "manifest.json", manifest)
                target.parent.mkdir(parents=True, exist_ok=True)
                for file in candidate.iterdir():
                    with file.open("rb") as stream:
                        os.fsync(stream.fileno())
                sync_dir(candidate)
                os.rename(candidate, target)
                sync_dir(target.parent)
                store.release(rid)
                return rid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default="data/v2-official")
    parser.add_argument("year", type=int, choices=SUPPORTED)
    parser.add_argument("sha256")
    args = parser.parse_args()
    print(normalize(Store(args.root), args.year, args.sha256), flush=True)


if __name__ == "__main__":
    main()
