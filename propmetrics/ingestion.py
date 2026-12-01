"""Synthetic source adapter and immutable exact-decimal GeoParquet candidate writer.

Official source mappings must be implemented and verified separately; never label
fixture values as official observations.
"""

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import math
import os
import tempfile

import pyarrow as pa
import pyarrow.parquet as pq
from pyproj import CRS, Transformer
from shapely import get_coordinates
from shapely.geometry import shape
from shapely.ops import transform
from shapely.errors import GEOSException

from .archive import ArchiveLimits, extract_archive
from .identity import (
    canonical,
    digest,
    file_digest,
    parse_date,
    parse_decimal,
    check_id,
)
from .storage import atomic_json, load_json, sync_dir

SCHEMA_VERSION = "1"
PROCESSING_VERSION = "fixture-1"
MAPPING_VERSION = "fixture-1"
FIELDS = {
    "reference_date",
    "source_zone_id",
    "municipality_id",
    "land_use_code",
    "eur_per_m2",
    "geometry",
}


def geometry_pair(raw, source_crs):
    try:
        geom = shape(raw)
        if (
            geom.geom_type not in ("Polygon", "MultiPolygon")
            or geom.has_z
            or geom.is_empty
            or not geom.is_valid
        ):
            raise ValueError("invalid_geometry")
        if not all(math.isfinite(x) for pair in get_coordinates(geom) for x in pair):
            raise ValueError("invalid_geometry")
        display = transform(
            Transformer.from_crs(source_crs, 4326, always_xy=True).transform, geom
        )
        w, s, e, n = display.bounds
        if (
            not display.is_valid
            or display.is_empty
            or not (-180 <= w <= e <= 180 and -90 <= s <= n <= 90)
        ):
            raise ValueError("invalid_geometry")
        return geom, display
    except (GEOSException, TypeError, KeyError, AttributeError, IndexError, ValueError):
        raise ValueError("invalid_geometry") from None


def normalize_fixture(store, archive: Path, *, expected_sha256=None):
    archive = Path(archive)
    if archive.stat().st_size > ArchiveLimits().compressed:
        raise ValueError("archive_compressed_limit")
    checksum = file_digest(archive)
    if expected_sha256 is not None and checksum != expected_sha256:
        raise ValueError("archive_checksum_mismatch")
    with store.writer():
        raw = store.root / "raw" / (checksum + ".zip")
        if raw.exists():
            if file_digest(raw) != checksum:
                raise ValueError("corrupt_raw_archive")
        else:
            raw.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=raw.parent, delete=False) as out:
                temp = Path(out.name)
                try:
                    with archive.open("rb") as source:
                        copied = 0
                        while chunk := source.read(1024 * 1024):
                            copied += len(chunk)
                            if copied > ArchiveLimits().compressed:
                                raise ValueError("archive_compressed_limit")
                            out.write(chunk)
                    out.flush()
                    os.fsync(out.fileno())
                    if file_digest(temp) != checksum:
                        raise ValueError("archive_changed")
                    os.replace(temp, raw)
                    sync_dir(raw.parent)
                finally:
                    temp.unlink(missing_ok=True)
        with tempfile.TemporaryDirectory(dir=store.root, prefix="candidate-") as tmp:
            work = Path(tmp)
            extract_archive(raw, work / "extracted")
            source = load_json(work / "extracted" / "source.json")
            if source.get("data_kind") != "synthetic":
                raise ValueError("official_mapping_not_implemented")
            if source.get("source_crs") not in ("EPSG:4326", "EPSG:25832"):
                raise ValueError("unknown_crs")
            crs = CRS.from_user_input(source["source_crs"])
            dictionary = source["dictionary"]
            municipalities = dictionary["municipalities"]
            uses = dictionary["land_uses"]
            for key in (*municipalities, *uses):
                check_id(key)
            for entry in municipalities.values():
                if not isinstance(entry.get("name"), str) or not entry["name"]:
                    raise ValueError("invalid_dictionary")
            for entry in uses.values():
                if not isinstance(entry.get("label"), str) or not entry["label"]:
                    raise ValueError("invalid_dictionary")
            dates = sorted(source["reference_dates"])
            if not dates or len(dates) != len(set(dates)):
                raise ValueError("invalid_reference_dates")
            for day in dates:
                parse_date(day)
            interpretation = dict(
                source_crs=source["source_crs"],
                units="EUR/m2",
                duplicate_policy="reject_exact_fail_conflicting",
                license="Synthetic fixture only",
                geometry="original_and_unsimplified_wgs84",
                precision="decimal(26,8)",
            )
            identity = dict(
                data_kind="synthetic",
                source_archives=[
                    dict(source_key=source["source_key"], sha256=checksum)
                ],
                schema_version=SCHEMA_VERSION,
                processing_version=PROCESSING_VERSION,
                mapping_version=MAPPING_VERSION,
                config_sha256=digest(interpretation),
            )
            rid = "r1-" + digest(identity)
            target = store.release_path(rid)
            if target.exists():
                store.release(rid)
                return rid
            accepted, rejects, lineage, keys = [], [], [], {}
            for i, row in enumerate(source["rows"]):
                if not isinstance(row, dict) or not FIELDS <= row.keys():
                    raise ValueError("missing_source_columns")
                try:
                    fingerprint = digest(row)
                except ValueError:
                    # JSON non-finite numeric literals are invalid source data.
                    # Keep a deterministic diagnostic pointer to the raw archive.
                    fingerprint = digest({"archive_sha256": checksum, "row_index": i})
                    rejects.append(
                        dict(
                            row_index=i,
                            fingerprint=fingerprint,
                            reason="nonfinite_source_literal",
                        )
                    )
                    continue
                try:
                    day = parse_date(row["reference_date"])
                    if day.isoformat() not in dates:
                        raise ValueError("invalid_date")
                    zone = check_id(row["source_zone_id"])
                    key = (day, zone)
                    if key in keys:
                        if keys[key] != fingerprint:
                            raise RuntimeError("conflicting_zone_key")
                        raise ValueError("exact_duplicate")
                    keys[key] = fingerprint
                    municipality = check_id(row["municipality_id"])
                    use = check_id(row["land_use_code"])
                    if municipality not in municipalities:
                        raise ValueError("unknown_municipality")
                    if use not in uses:
                        raise ValueError("unknown_land_use")
                    value = parse_decimal(row["eur_per_m2"])
                    if value <= 0:
                        raise ValueError("invalid_value")
                    geom, display = geometry_pair(row["geometry"], crs)
                except ValueError as exc:
                    rejects.append(
                        dict(row_index=i, fingerprint=fingerprint, reason=str(exc))
                    )
                    continue
                accepted.append(
                    dict(
                        release_id=rid,
                        reference_date=day,
                        source_zone_id=zone,
                        municipality_id=municipality,
                        land_use_code=use,
                        eur_per_m2=value,
                        geometry=geom.wkb,
                        display_geometry=display.wkb,
                        district=row.get("district"),
                        plz=row.get("plz"),
                    )
                )
                lineage.append(
                    dict(
                        row_index=i,
                        fingerprint=fingerprint,
                        reference_date=day.isoformat(),
                        source_zone_id=zone,
                    )
                )
            if not accepted:
                raise ValueError("no_usable_observations")
            accepted.sort(key=lambda r: (r["reference_date"], r["source_zone_id"]))
            coverage = Counter(
                (
                    r["reference_date"].isoformat(),
                    r["municipality_id"],
                    r["land_use_code"],
                )
                for r in accepted
            )
            quality = dict(
                source_count=len(source["rows"]),
                accepted_count=len(accepted),
                rejected_count=len(rejects),
                rejected_by_reason=[
                    dict(reason=k, count=v)
                    for k, v in sorted(Counter(r["reason"] for r in rejects).items())
                ],
                coverage=[
                    dict(
                        reference_date=d,
                        municipality_id=m,
                        land_use_code=u,
                        observation_count=n,
                    )
                    for (d, m, u), n in sorted(coverage.items())
                ],
                rejects=rejects,
                validator_version=PROCESSING_VERSION,
            )
            if (
                quality["source_count"]
                != quality["accepted_count"] + quality["rejected_count"]
            ):
                raise ValueError("quality_count_mismatch")
            candidate = work / "release"
            candidate.mkdir()
            geo = dict(
                version="1.1.0",
                primary_column="geometry",
                columns={
                    name: dict(
                        encoding="WKB",
                        geometry_types=sorted(
                            {shape_type for shape_type in ("Polygon", "MultiPolygon")}
                        ),
                        crs=column_crs.to_json_dict(),
                    )
                    for name, column_crs in [
                        ("geometry", crs),
                        ("display_geometry", CRS.from_epsg(4326)),
                    ]
                },
            )
            schema = pa.schema(
                [
                    ("release_id", pa.string()),
                    ("reference_date", pa.date32()),
                    ("source_zone_id", pa.string()),
                    ("municipality_id", pa.string()),
                    ("land_use_code", pa.string()),
                    ("eur_per_m2", pa.decimal128(26, 8)),
                    ("geometry", pa.binary()),
                    ("display_geometry", pa.binary()),
                    ("district", pa.string()),
                    ("plz", pa.string()),
                ],
                metadata={b"geo": canonical(geo)},
            )
            pq.write_table(
                pa.Table.from_pylist(accepted, schema=schema),
                candidate / "zones.parquet",
                compression="zstd",
            )
            for name, obj in [
                ("quality.json", quality),
                ("dictionary.json", dictionary),
                ("lineage.json", lineage),
            ]:
                atomic_json(candidate / name, obj)
            receipt = dict(
                source_key=source["source_key"],
                url="urn:propmetrics:synthetic:" + source["source_key"],
                publisher="PropMetrics fictional fixture",
                retrieved_at_utc=datetime.now(timezone.utc).isoformat(),
                archive_sha256=checksum,
                archive_bytes=raw.stat().st_size,
                license_name="Synthetic fixture only",
                license_url="urn:propmetrics:synthetic",
                attribution="Fictional data, not official NRW values",
                metadata_urls=[],
            )
            manifest = dict(
                release_id=rid,
                identity=identity,
                reference_dates=dates,
                source_crs=source["source_crs"],
                analysis_crs=source["source_crs"],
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
            for path in candidate.iterdir():
                with path.open("rb") as f:
                    os.fsync(f.fileno())
            sync_dir(candidate)
            os.rename(candidate, target)
            sync_dir(target.parent)
            store.release(rid)
            return rid
