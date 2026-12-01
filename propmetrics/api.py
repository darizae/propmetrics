"""Read-only PropMetrics v1 service. Run on loopback; no legacy application mounted."""

import os
import json
from decimal import Decimal, DecimalException
import anyio
import secrets
import time
from collections import OrderedDict
from typing import Annotated
from uuid import uuid4

import duckdb
from fastapi import FastAPI, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response, JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect, Request

from .deadline import deadline, check_deadline, cancellation, Cancellation, remaining
from .analytics import Analysis, analyze, COVERAGE_LIMIT, OFFICIAL_LIMIT
from .contracts import (
    AggregateSpec,
    HistogramSpec,
    CompareSpec,
    ContractError,
    ZoneQuery,
    validate_bbox,
)
from .zones import Zones, zone_detail
from .cursors import Cursors
from .export import ExportRequest, export_analysis
from .identity import canonical, parse_date
from .storage import Store, hash_id, load_json
from . import responses as dto

MAX_BODY = 64 * 1024
MAX_JSON = 2 * 1024 * 1024
STATUS = {
    "malformed_json": 400,
    "invalid_cursor": 400,
    "snapshot_not_found": 404,
    "zone_not_found": 404,
    "route_not_found": 404,
    "method_not_allowed": 405,
    "limit_exceeded": 413,
    "unsupported_media_type": 415,
    "invalid_request": 422,
    "invalid_selection": 422,
    "unsupported_date": 422,
    "unsupported_operation": 422,
    "rate_limited": 429,
    "concurrency_limited": 429,
    "not_ready": 503,
    "resource_unavailable": 503,
    "deadline_exceeded": 504,
    "internal_error": 500,
}
MESSAGES = {
    "invalid_selection": "Selection is not valid for this snapshot.",
    "unsupported_date": "Reference date is not available in this snapshot.",
    "invalid_request": "Request does not match the v1 contract.",
    "snapshot_not_found": "Snapshot is not retained.",
    "invalid_cursor": "Cursor is invalid, mismatched or expired.",
    "not_ready": "No verified active snapshot is ready.",
    "resource_unavailable": "Verified data or query resources are unavailable.",
    "internal_error": "Unexpected service failure.",
}


def error(request, code, details=None):
    status = STATUS[code]
    request_id = getattr(request.state, "request_id", uuid4().hex)
    return JSONResponse(
        status_code=status,
        content={
            "error": {
                "code": code,
                "message": MESSAGES.get(
                    code, code.replace("_", " ").capitalize() + "."
                ),
                "details": details or [],
                "request_id": request_id,
                "retryable": status in (429, 503, 504),
            }
        },
        headers={"Retry-After": "1"} if status == 429 else {},
    )


def bounded(model, data):
    check_deadline()
    # Request models contain optional selectors; preserve omissions in normalized_spec,
    # while retaining nullable metric and evidence fields in the response.
    model.model_validate(data)
    raw = canonical(data)
    if len(raw) > MAX_JSON:
        raise ContractError("limit_exceeded", "response", "max_json_bytes")
    return Response(raw, media_type="application/json")


class CSVResponse(Response):
    """Send fully preflighted CSV in bounded chunks with transport backpressure."""

    async def __call__(self, scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": self.status_code,
                "headers": self.raw_headers,
            }
        )
        signal = cancellation.get()
        for offset in range(0, len(self.body), 64 * 1024):
            if signal is not None and signal.event.is_set():
                return
            await send(
                {
                    "type": "http.response.body",
                    "body": self.body[offset : offset + 64 * 1024],
                    "more_body": True,
                }
            )
        await send({"type": "http.response.body", "body": b"", "more_body": False})


def snapshot_analysis(store, sid):
    try:
        hash_id(sid, "s1")
    except ValueError:
        raise ContractError(
            "invalid_request", "snapshot_id", "invalid_identity"
        ) from None
    return Analysis(store, sid)


def create_app(
    root,
    *,
    rate=10.0,
    burst=30,
    max_concurrent=4,
    analysis_seconds=10,
    export_seconds=30,
):
    app = FastAPI(
        title="PropMetrics",
        version="2.0.0",
        docs_url=None,
        redoc_url=None,
        responses={
            status: {"model": dto.ErrorResponse}
            for status in sorted(set(STATUS.values()))
        },
    )
    store = Store(root)
    cursors = Cursors(secrets.token_bytes(32))
    buckets = OrderedDict()
    active = 0

    async def preflight(request):
        if len(request.url.query) > 8192:
            return error(request, "limit_exceeded")
        query_fields = {
            "/api/v1/datasets": {"page_size", "cursor"},
            "/api/v1/municipalities": {
                "snapshot_id",
                "reference_date",
                "q",
                "page_size",
                "cursor",
            },
            "/api/v1/land-uses": {
                "snapshot_id",
                "reference_date",
                "page_size",
                "cursor",
            },
        }.get(
            request.url.path,
            {"snapshot_id"}
            if request.url.path.startswith("/api/v1/zones/")
            and request.method == "GET"
            and len(request.url.path.split("/")) == 7
            else set(),
        )
        query = request.query_params.multi_items()
        if len(query) != len({k for k, _ in query}) or any(
            k not in query_fields for k, _ in query
        ):
            return error(
                request,
                "invalid_request",
                [{"field": "query", "reason": "unknown_or_duplicate_parameter"}],
            )
        if len(request.query_params.get("cursor", "")) > 2048:
            return error(request, "invalid_cursor")
        if request.method == "POST":
            if (
                request.headers.get("content-type", "").split(";")[0].strip().lower()
                != "application/json"
            ):
                return error(request, "unsupported_media_type")
            chunks = bytearray()
            try:
                with anyio.fail_after(min(analysis_seconds, remaining())):
                    async for chunk in request.stream():
                        if len(chunks) + len(chunk) > MAX_BODY:
                            return error(request, "limit_exceeded")
                        chunks.extend(chunk)
            except TimeoutError:
                return error(request, "deadline_exceeded")
            except ClientDisconnect:
                return error(request, "invalid_request")
            # Replay only the bounded validated bytes to the downstream ASGI app.
            request._body = bytes(chunks)
            try:

                def unique(pairs):
                    obj = dict(pairs)
                    if len(obj) != len(pairs):
                        raise ValueError("duplicate key")
                    return obj

                def nonfinite(_):
                    raise ValueError("nonfinite")

                parsed = json.loads(
                    request._body,
                    object_pairs_hook=unique,
                    parse_constant=nonfinite,
                    parse_float=Decimal,
                )
            except (ValueError, RecursionError, DecimalException):
                return error(request, "malformed_json")
            if isinstance(parsed, dict):
                spatial = (
                    parsed
                    if request.url.path == "/api/v1/zones/query"
                    else (
                        parsed.get("spec")
                        if request.url.path == "/api/v1/export"
                        and parsed.get("operation") == "zones"
                        else None
                    )
                )
                if request.url.path == "/api/v1/zones/query":
                    cursor_value = parsed.get("cursor")
                    if (
                        isinstance(cursor_value, str)
                        and not 1 <= len(cursor_value) <= 2048
                    ):
                        return error(request, "invalid_cursor")
                if isinstance(spatial, dict) and "bbox" in spatial:
                    try:
                        validate_bbox(spatial["bbox"])
                    except ValueError:
                        return error(
                            request,
                            "invalid_request",
                            [
                                {
                                    "field": "bbox",
                                    "reason": "invalid_extent_or_precision",
                                }
                            ],
                        )

    class Guard:
        """Hold admission through actual ASGI send and worker cleanup."""

        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            nonlocal active
            if scope["type"] != "http" or not (
                scope["path"].startswith("/api/v1/") or scope["path"] == "/health/ready"
            ):
                await self.app(scope, receive, send)
                return
            request = Request(scope, receive)
            request.state.request_id = uuid4().hex

            async def send_headers(message):
                if message["type"] == "http.response.start":
                    message["headers"] = [
                        *message.get("headers", []),
                        (b"x-request-id", request.state.request_id.encode()),
                        (b"cache-control", b"no-store"),
                        (b"x-content-type-options", b"nosniff"),
                    ]
                await send(message)

            # Direct peer only; never trust supplied forwarding headers.
            now = time.monotonic()
            peer = request.client.host if request.client else "unknown"
            tokens, previous = buckets.pop(peer, (burst, now))
            tokens = min(burst, tokens + (now - previous) * rate)
            buckets[peer] = (max(0, tokens - 1), now)
            if len(buckets) > 1024:
                buckets.popitem(last=False)
            if tokens < 1:
                await error(request, "rate_limited")(scope, receive, send_headers)
                return
            if active >= max_concurrent:
                await error(request, "concurrency_limited")(
                    scope, receive, send_headers
                )
                return
            active += 1
            token = deadline.set(
                time.monotonic()
                + (
                    export_seconds
                    if scope["path"] == "/api/v1/export"
                    else analysis_seconds
                )
            )
            signal = Cancellation()
            cancel_token = cancellation.set(signal)
            disconnected = anyio.Event()
            replayed = False
            replaced = False
            started = False
            successful = False

            async def watch_disconnect():
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        signal.cancel()
                        disconnected.set()
                        return

            async def replay():
                nonlocal replayed
                if not replayed:
                    replayed = True
                    return {
                        "type": "http.request",
                        "body": getattr(request, "_body", b""),
                        "more_body": False,
                    }
                await disconnected.wait()
                return {"type": "http.disconnect"}

            async def guarded_send(message):
                nonlocal replaced, started, successful
                if disconnected.is_set() or replaced:
                    return
                if message["type"] == "http.response.start":
                    # Expiration before headers can still return a typed error.
                    if message["status"] < 400 and remaining() <= 0:
                        replaced = True
                        await error(request, "deadline_exceeded")(
                            scope, replay, send_headers
                        )
                        return
                    started = True
                    successful = message["status"] < 400
                # A stalled transport after successful headers must abort rather
                # than emit a second response or release a still-running worker.
                with anyio.fail_after(remaining() if successful else 1):
                    await send_headers(message)

            try:
                rejection = await preflight(request)
                if rejection is not None:
                    await rejection(scope, receive, send_headers)
                    return
                async with anyio.create_task_group() as group:
                    group.start_soon(watch_disconnect)
                    try:
                        await self.app(scope, replay, guarded_send)
                    except Exception as exc:
                        if started or replaced:
                            raise
                        if not disconnected.is_set():
                            await (await unexpected(request, exc))(
                                scope, replay, guarded_send
                            )
                    finally:
                        group.cancel_scope.cancel()
            finally:
                cancellation.reset(cancel_token)
                deadline.reset(token)
                active -= 1

    app.add_middleware(Guard)

    @app.exception_handler(ContractError)
    async def domain(request, exc):
        return error(
            request,
            exc.code,
            [{"field": exc.field, "reason": exc.reason}] if exc.field else [],
        )

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        issues = exc.errors()
        code = (
            "malformed_json"
            if any(x["type"] == "json_invalid" for x in issues)
            else "invalid_request"
        )
        details = [
            {
                "field": ".".join(
                    str(p) for p in x["loc"] if p not in ("body", "query", "path")
                ),
                "reason": x["type"],
            }
            for x in issues[:20]
        ]
        return error(request, code, details)

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return error(
            request,
            {404: "route_not_found", 405: "method_not_allowed"}.get(
                exc.status_code, "internal_error"
            ),
        )

    @app.exception_handler(Exception)
    async def unexpected(request, exc):
        if isinstance(exc, (OSError, duckdb.Error)) or (
            isinstance(exc, ValueError) and str(exc).startswith("corrupt_")
        ):
            return error(request, "resource_unavailable")
        return error(request, "internal_error")

    @app.get("/health/live", response_model=dto.Live)
    def live():
        return {"status": "alive"}

    @app.get("/health/ready", response_model=dto.Ready)
    def ready():
        try:
            snap = store.active()
        except (OSError, ValueError, KeyError):
            raise ContractError("not_ready") from None
        return {
            "status": "ready",
            "snapshot_id": snap["snapshot_id"],
            "contract_version": "v1",
        }

    @app.get("/api/v1/datasets", response_model=dto.Datasets)
    def datasets(
        page_size: Annotated[int, Query(ge=1, le=500)] = 100,
        cursor: Annotated[str | None, Query(max_length=2048)] = None,
    ):
        generation, catalog = store.catalog()

        def item(sid):
            check_deadline()
            identity = store.snapshot(sid, catalog=catalog)["identity"]
            return dict(
                snapshot_id=sid,
                data_kind=identity["data_kind"],
                release_ids=identity["release_ids"],
                reference_dates=[
                    r["reference_date"] for r in identity["date_releases"]
                ],
            )

        metadata = dict(
            active_snapshot_id=catalog["active_snapshot_id"],
            catalog_generation=generation,
        )
        page = cursors.page(
            catalog["snapshots"],
            ["datasets", generation],
            page_size,
            cursor,
            transform=item,
            fits=lambda page: len(canonical(dict(**page, **metadata))) <= MAX_JSON,
        )
        return bounded(dto.Datasets, dict(**page, **metadata))

    @app.get("/api/v1/datasets/{snapshot_id}", response_model=dto.DatasetDetail)
    def dataset(snapshot_id: str):
        analysis = snapshot_analysis(store, snapshot_id)
        snapshot = analysis.snapshot
        identity = snapshot["identity"]
        releases = []
        for rid in identity["release_ids"]:
            m = load_json(store.release_path(rid) / "manifest.json")
            releases.append(
                dict(
                    release_id=rid,
                    **{
                        k: m["identity"][k]
                        for k in (
                            "schema_version",
                            "processing_version",
                            "mapping_version",
                        )
                    },
                    **{
                        k: m[k]
                        for k in (
                            "reference_dates",
                            "source_crs",
                            "analysis_crs",
                            "display_crs",
                            "sources",
                        )
                    },
                    artifact_sha256=[
                        dict(kind=k, sha256=v)
                        for k, v in sorted(m["artifacts"].items())
                    ],
                    quality_report_sha256=m["artifacts"]["quality.json"],
                )
            )
        return bounded(
            dto.DatasetDetail,
            dict(
                snapshot_id=snapshot_id,
                data_kind=identity["data_kind"],
                date_releases=identity["date_releases"],
                releases=releases,
                coverage=analysis.coverage(identity["date_releases"]),
                comparability_evidence=snapshot["compatibility"],
                default_cohorts=snapshot["default_cohorts"],
                limitations=[
                    COVERAGE_LIMIT,
                    *([OFFICIAL_LIMIT] if identity["data_kind"] == "official" else []),
                ],
            ),
        )

    def dictionary(snapshot_id, reference_date, kind, page_size, cursor, q=""):
        try:
            parse_date(reference_date)
        except ValueError:
            raise ContractError(
                "invalid_request", "reference_date", "invalid_date"
            ) from None
        analysis = snapshot_analysis(store, snapshot_id)
        if reference_date not in analysis.dates:
            raise ContractError("unsupported_date", "reference_date", "unknown_date")
        rid = analysis.dates[reference_date]
        id_key = "municipality_id" if kind == "municipalities" else "land_use_code"
        items = [
            {id_key: k, **v}
            for k, v in sorted(analysis.dictionary(rid)[kind].items())
            if not q
            or q.casefold() in k.casefold()
            or q.casefold() in v["name"].casefold()
        ]
        metadata = dict(
            snapshot_id=snapshot_id, reference_date=reference_date, release_id=rid
        )
        page = cursors.page(
            items,
            [kind, snapshot_id, reference_date, q],
            page_size,
            cursor,
            fits=lambda page: len(canonical(dict(**page, **metadata))) <= MAX_JSON,
        )
        return bounded(
            dto.Municipalities if kind == "municipalities" else dto.LandUses,
            dict(**page, **metadata),
        )

    @app.get("/api/v1/municipalities", response_model=dto.Municipalities)
    def municipalities(
        snapshot_id: str,
        reference_date: str,
        q: Annotated[str, Query(max_length=100)] = "",
        page_size: Annotated[int, Query(ge=1, le=500)] = 100,
        cursor: Annotated[str | None, Query(max_length=2048)] = None,
    ):
        return dictionary(
            snapshot_id, reference_date, "municipalities", page_size, cursor, q
        )

    @app.get("/api/v1/land-uses", response_model=dto.LandUses)
    def land_uses(
        snapshot_id: str,
        reference_date: str,
        page_size: Annotated[int, Query(ge=1, le=500)] = 100,
        cursor: Annotated[str | None, Query(max_length=2048)] = None,
    ):
        return dictionary(snapshot_id, reference_date, "land_uses", page_size, cursor)

    @app.get("/api/v1/methodology", response_model=dto.Methodology)
    def methodology():
        return dict(
            contract_version="v1",
            metric_version="brw-unweighted-v1",
            units="EUR/m2",
            metric_definitions=[
                dict(name=k, description=v)
                for k, v in [
                    (
                        "observation_count",
                        "Count of accepted zone observations, not persistent zones.",
                    ),
                    ("min", "Smallest reference value."),
                    ("p25", "Inclusive linear 25th percentile."),
                    ("median", "Inclusive linear 50th percentile."),
                    ("p75", "Inclusive linear 75th percentile."),
                    ("max", "Largest reference value."),
                ]
            ],
            cohort_policy="Unweighted zone reference values, not transaction prices; dates stay separate. Comparisons require reviewed cohort equivalence.",
            rounding_policy="Exact decimal computation; half-even rounding to two decimal places for metrics.",
            limitations=[COVERAGE_LIMIT],
        )

    @app.post("/api/v1/aggregate", response_model=dto.AggregateResult)
    def aggregate(spec: AggregateSpec):
        return bounded(
            dto.AggregateResult,
            analyze(store, "aggregate", spec.model_dump(exclude_none=True)),
        )

    @app.post("/api/v1/distribution", response_model=dto.DistributionResult)
    def distribution(spec: HistogramSpec):
        return bounded(
            dto.DistributionResult,
            analyze(store, "distribution", spec.model_dump(exclude_none=True)),
        )

    @app.post("/api/v1/compare", response_model=dto.CompareResult)
    def compare(spec: CompareSpec):
        return bounded(
            dto.CompareResult,
            analyze(store, "compare", spec.model_dump(exclude_none=True)),
        )

    @app.post("/api/v1/zones/query", response_model=dto.ZonesResult)
    def zones(query: ZoneQuery):
        return bounded(
            dto.ZonesResult,
            Zones(store, query.semantic()).page(query, cursors, MAX_JSON),
        )

    @app.get(
        "/api/v1/zones/{release_id}/{reference_date}/{encoded_source_zone_id}",
        response_model=dto.ZoneDetail,
    )
    def get_zone(
        release_id: str,
        reference_date: str,
        encoded_source_zone_id: str,
        snapshot_id: str,
    ):
        return bounded(
            dto.ZoneDetail,
            zone_detail(
                store, snapshot_id, release_id, reference_date, encoded_source_zone_id
            ),
        )

    @app.post(
        "/api/v1/export",
        response_class=Response,
        responses={
            200: {
                "content": {"text/csv": {"schema": {"type": "string"}}},
                "headers": {
                    key: {"schema": {"type": "string"}}
                    for key in (
                        "X-Analysis-Id",
                        "X-Snapshot-Id",
                        "X-Contract-Version",
                        "X-Metric-Version",
                        "X-Row-Count",
                        "X-CSV-SHA256",
                        "Content-Disposition",
                        "Content-Length",
                    )
                },
            }
        },
    )
    def export(spec: ExportRequest):
        data, headers = export_analysis(store, spec)
        check_deadline()
        return CSVResponse(data, headers=headers, media_type="text/csv")

    # Fixed local SPA entrypoints; never use arbitrary path fallback.
    ui = Path(__file__).resolve().parents[1] / "frontend" / "dist"
    if (ui / "index.html").is_file() and (ui / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=ui / "assets"), name="ui-assets")

        def index():
            return FileResponse(
                ui / "index.html",
                headers={
                    "Cache-Control": "no-store",
                    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; worker-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
                    "X-Content-Type-Options": "nosniff",
                    "Referrer-Policy": "no-referrer",
                },
            )

        for path in ("/", "/explore", "/compare", "/data", "/agent", "/analysis"):
            app.add_api_route(path, index, methods=["GET"], include_in_schema=False)

    return app


app = create_app(os.environ.get("PROPMETRICS_DATA_ROOT", "data/v2-fixture"))
