"""Exact unsimplified viewport selection; bounded display-only geometry."""

from decimal import Decimal
from contextlib import contextmanager
import json

from pyproj import Transformer
from shapely import from_wkb, get_num_coordinates, to_geojson
from shapely.errors import GEOSException
from pyproj.exceptions import ProjError
from shapely.geometry import box
from shapely.ops import transform
from shapely.prepared import prep

from .analytics import (
    Analysis,
    connection,
    COVERAGE_LIMIT,
    OFFICIAL_LIMIT,
    checked_count,
)
from .contracts import ContractError, CONTRACT_VERSION, METRIC_VERSION
from .deadline import check_deadline
from .identity import canonical, decimal_string, check_id, parse_date
from .cursors import unb64
from .storage import hash_id, load_json

MAX_VERTICES = 10_000
MAX_GEOMETRY_BYTES = 256 * 1024
MAX_JSON = 2 * 1024 * 1024
FIELDS = (
    "release_id",
    "reference_date",
    "source_zone_id",
    "municipality_id",
    "land_use_code",
    "eur_per_m2",
    "district",
    "plz",
)
KEY = "release_id, reference_date, source_zone_id"
TO_METRIC = Transformer.from_crs(4326, 25832, always_xy=True).transform
TO_WGS = Transformer.from_crs(25832, 4326, always_xy=True).transform


def display_geometry(raw, requested, bbox=None):
    info = dict(status="not_requested", tolerance_m=None, reason=None)
    if not requested:
        return None, info
    check_deadline()
    geom = from_wkb(raw)

    # Keep exact display coordinates if bounded. Simplify only for presentation,
    # at fixed metric tolerances chosen by viewport span; never for selection.
    def encode(g):
        if (
            get_num_coordinates(g) > MAX_VERTICES
            or not g.is_valid
            or g.is_empty
            or g.geom_type not in ("Polygon", "MultiPolygon")
        ):
            return None
        w, s, e, n = g.bounds
        if not (-180 <= w <= e <= 180 and -90 <= s <= n <= 90):
            return None
        obj = json.loads(to_geojson(g))
        return obj if len(canonical(obj)) <= MAX_GEOMETRY_BYTES else None

    encoded = encode(geom)
    if encoded is not None:
        return encoded, dict(info, status="original")
    span = max(bbox[2] - bbox[0], bbox[3] - bbox[1]) if bbox else 0
    tolerance = 20 if span >= 0.5 else 5 if span >= 0.1 else 1
    try:
        projected = transform(TO_METRIC, geom)
        simplified = transform(
            TO_WGS, projected.simplify(tolerance, preserve_topology=True)
        )
        encoded = encode(simplified)
    except (GEOSException, ProjError, ValueError):
        return None, dict(info, status="unavailable", reason="simplification_failed")
    if encoded is not None:
        return encoded, dict(info, status="simplified", tolerance_m=str(tolerance))
    return None, dict(info, status="unavailable", reason="geometry_limit")


class Zones:
    def __init__(self, store, spec):
        self.spec = spec
        self.analysis = Analysis(store, spec.snapshot_id)
        self.analysis.resolve(spec)
        self.sql, self.args = self.analysis.population(self.analysis.cohorts[0])
        self.order = KEY
        if spec.sort != "zone_key":
            self.order = (
                "eur_per_m2 "
                + ("DESC" if spec.sort == "value_desc" else "ASC")
                + ", "
                + KEY
            )

    def prepare(self, conn):
        if self.spec.bbox is None:
            return self.sql
        viewport = prep(box(*self.spec.bbox))

        def intersects(raw):
            check_deadline()
            return bool(viewport.intersects(from_wkb(raw)))

        conn.create_function("viewport_intersects", intersects, ["BLOB"], "BOOLEAN")
        # Reviewed official releases have exact WGS84 covering columns.
        # Materialize only coarse candidates before the authoritative GEOS test.
        rid = self.analysis.cohorts[0]["release_id"]
        manifest = load_json(self.analysis.store.release_path(rid) / "manifest.json")
        if manifest["identity"]["processing_version"] in ("nrw-shape-2", "nrw-shape-3"):
            w, s, e, n = self.spec.bbox
            self.args.extend([e, w, n, s])
            return (
                "WITH candidates AS MATERIALIZED (SELECT * FROM ("
                + self.sql
                + ") WHERE bbox_w <= ? AND bbox_e >= ? AND bbox_s <= ? AND bbox_n >= ?) "
                + "SELECT * FROM candidates WHERE viewport_intersects(display_geometry)"
            )
        return self.sql + " AND viewport_intersects(display_geometry)"

    def record(self, row):
        result = dict(zip(FIELDS, row))
        result["reference_date"] = result["reference_date"].isoformat()
        result["eur_per_m2"] = decimal_string(result["eur_per_m2"])
        dictionary = self.analysis.dictionary(result["release_id"])
        result["municipality_name"] = dictionary["municipalities"][
            result["municipality_id"]
        ]["name"]
        result["land_use_label"] = dictionary["land_uses"][result["land_use_code"]][
            "label"
        ]
        return result

    def count(self, conn, sql):
        return conn.execute("SELECT count(*) FROM (" + sql + ")", self.args).fetchone()[
            0
        ]

    def envelope(self, count):
        return self.analysis.envelope("zones", self.spec, count)

    def position(self, record):
        return [
            record[k]
            for k in ("release_id", "reference_date", "source_zone_id", "eur_per_m2")
        ]

    def after(self, position):
        if position is None:
            return "", []
        rid, day, zone, value = position
        if self.spec.sort == "zone_key":
            return f" WHERE ({KEY}) > (?, CAST(? AS DATE), ?)", [rid, day, zone]
        op = "<" if self.spec.sort == "value_desc" else ">"
        return (
            f" WHERE eur_per_m2 {op} ? OR (eur_per_m2 = ? AND ({KEY}) > (?, CAST(? AS DATE), ?))",
            [Decimal(value), Decimal(value), rid, day, zone],
        )

    def page(self, query, cursors, max_json=MAX_JSON):
        with connection() as conn:
            sql = self.prepare(conn)
            envelope = self.envelope(0)
            scope = [
                "zones",
                1,
                self.spec.snapshot_id,
                envelope["analysis_id"],
                query.page_size,
                query.include_geometry,
            ]
            pos = cursors.decode(query.cursor, scope) if query.cursor else None
            count = checked_count(self.count(conn, sql))
            envelope.update(observation_count=count, empty=count == 0)
            where, params = self.after(pos)
            columns = ", ".join(FIELDS) + (
                ", display_geometry" if query.include_geometry else ""
            )
            raw = conn.execute(
                f"SELECT {columns} FROM ({sql}){where} ORDER BY {self.order} LIMIT ?",
                [*self.args, *params, query.page_size + 1],
            )
            items = []
            item_bytes = 0

            def result(more):
                return dict(
                    **envelope,
                    items=items,
                    returned_count=len(items),
                    has_more=more,
                    next_cursor=cursors.encode(
                        scope, self.position(items[-1]["record"])
                    )
                    if more
                    else None,
                    geometry_incomplete=any(
                        i["geometry_info"]["status"] == "unavailable" for i in items
                    ),
                )

            def fits(more):
                # Serialize each item once, rather than repeatedly serializing
                # all preceding geometries. Empty [] already includes brackets.
                return (
                    len(canonical({**result(more), "items": []}))
                    + item_bytes
                    + max(0, len(items) - 1)
                    <= max_json
                )

            # Fetch a single row at a time; don't accumulate unbounded WKB.
            row = raw.fetchone()
            while row is not None and len(items) < query.page_size:
                check_deadline()
                record = self.record(row[: len(FIELDS)])
                geom, info = display_geometry(
                    row[-1] if query.include_geometry else None,
                    query.include_geometry,
                    self.spec.bbox,
                )
                item = dict(record=record, geometry=geom, geometry_info=info)
                next_row = raw.fetchone()
                items.append(item)
                item_bytes += len(canonical(item))
                if not fits(next_row is not None):
                    if len(items) > 1:
                        items.pop()
                        return result(True)
                    if geom is not None:
                        item.update(
                            geometry=None,
                            geometry_info=dict(
                                status="unavailable",
                                tolerance_m=None,
                                reason="response_limit",
                            ),
                        )
                    item_bytes = len(canonical(item))
                    if not fits(next_row is not None):
                        raise ContractError(
                            "limit_exceeded", "response", "max_json_bytes"
                        )
                row = next_row
            return result(row is not None)

    @contextmanager
    def export(self, max_rows):
        with connection() as conn:
            sql = self.prepare(conn)
            count = self.count(conn, sql)
            if count > max_rows:
                raise ContractError("limit_exceeded", "export", "max_csv_rows")
            envelope = self.envelope(count)
            raw = conn.execute(
                f"SELECT {', '.join(FIELDS)} FROM ({sql}) ORDER BY {self.order}",
                self.args,
            )

            def records():
                while batch := raw.fetchmany(128):
                    for row in batch:
                        check_deadline()
                        yield self.record(row)

            yield dict(**envelope, records=records())


def zone_detail(store, snapshot_id, release_id, day, encoded):
    try:
        hash_id(snapshot_id, "s1")
        hash_id(release_id, "r1")
        parse_date(day)
        if len(encoded) > 684:
            raise ValueError("too_long")
        source_id = check_id(unb64(encoded).decode("utf-8"))
    except (ValueError, UnicodeError):
        raise ContractError("invalid_request", "zone_key", "invalid_identity") from None
    analysis = Analysis(store, snapshot_id)
    if analysis.dates.get(day) != release_id:
        raise ContractError("zone_not_found")
    with connection() as conn:
        row = conn.execute(
            f"SELECT {', '.join(FIELDS)}, display_geometry FROM read_parquet(?) WHERE reference_date = ? AND source_zone_id = ?",
            [str(store.release_path(release_id) / "zones.parquet"), day, source_id],
        ).fetchone()
    if row is None:
        raise ContractError("zone_not_found")
    reader = Zones.__new__(Zones)
    reader.analysis = analysis
    record = reader.record(row[: len(FIELDS)])
    geom, info = display_geometry(row[-1], True)
    result = dict(
        snapshot_id=snapshot_id,
        data_kind=analysis.snapshot["identity"]["data_kind"],
        contract_version=CONTRACT_VERSION,
        metric_version=METRIC_VERSION,
        units="EUR/m2",
        item=dict(record=record, geometry=geom, geometry_info=info),
        coverage=analysis.coverage([dict(release_id=release_id)]),
        limitations=[
            COVERAGE_LIMIT,
            *(
                [OFFICIAL_LIMIT]
                if analysis.snapshot["identity"]["data_kind"] == "official"
                else []
            ),
        ],
        methodology_path="/api/v1/methodology",
    )
    return result
