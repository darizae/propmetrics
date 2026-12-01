"""Bounded read-only HTTP adapter shared by CLI and MCP."""

import csv
import hashlib
import io
import ipaddress
import json
import os
import re
from typing import Annotated
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from pydantic import Field, TypeAdapter, ValidationError, model_validator

from . import responses as dto
from .contracts import (
    AggregateSpec,
    CompareSpec,
    HistogramSpec,
    ZoneQuery,
    StrictModel,
)
from .cursors import b64
from .export import ExportRequest, PREFIX, COLUMNS, artifact
from .identity import canonical, check_id, parse_date
from .storage import hash_id

JSON_LIMIT = 2 * 1024 * 1024
CSV_LIMIT = 10 * 1024 * 1024
MCP_CSV_LIMIT = 256 * 1024


class ClientError(Exception):
    def __init__(self, envelope, status):
        self.envelope = envelope
        self.status = status
        super().__init__(envelope["error"]["code"])


def fail(code, message, status=422):
    raise ClientError(
        {
            "error": dict(
                code=code,
                message=message,
                details=[],
                request_id=uuid4().hex,
                retryable=status in (429, 503, 504),
            )
        },
        status,
    )


class Empty(StrictModel):
    pass


class Page(StrictModel):
    page_size: Annotated[int, Field(ge=1, le=500)] | None = None
    cursor: Annotated[str, Field(min_length=1, max_length=2048)] | None = None


class DatasetQuery(Page):
    snapshot_id: str | None = None

    @model_validator(mode="after")
    def exclusive(self):
        if self.snapshot_id is not None:
            hash_id(self.snapshot_id, "s1")
            if self.page_size is not None or self.cursor is not None:
                raise ValueError("snapshot_excludes_paging")
        return self


class DictionaryQuery(Page):
    snapshot_id: str
    reference_date: str

    @model_validator(mode="after")
    def identity(self):
        hash_id(self.snapshot_id, "s1")
        parse_date(self.reference_date)
        return self


class MunicipalityQuery(DictionaryQuery):
    q: Annotated[str, Field(max_length=100)] | None = None


class DetailQuery(StrictModel):
    snapshot_id: str
    release_id: str
    reference_date: str
    source_zone_id: str

    @model_validator(mode="after")
    def identity(self):
        hash_id(self.snapshot_id, "s1")
        hash_id(self.release_id, "r1")
        parse_date(self.reference_date)
        check_id(self.source_zone_id)
        return self


TOOLS = {
    "list_datasets": (
        DatasetQuery,
        dto.Datasets | dto.DatasetDetail,
        "Discover retained immutable datasets or retrieve one manifest.",
    ),
    "list_municipalities": (
        MunicipalityQuery,
        dto.Municipalities,
        "Discover municipality IDs for an exact snapshot and reference date.",
    ),
    "list_land_uses": (
        DictionaryQuery,
        dto.LandUses,
        "Discover source land-use codes and approved cohorts.",
    ),
    "get_zone": (
        DetailQuery,
        dto.ZoneDetail,
        "Retrieve a single zone by release, date and source ID.",
    ),
    "query_zones": (
        ZoneQuery,
        dto.ZonesResult,
        "Read bounded pages of zone records and optional viewport geometry.",
    ),
    "aggregate_land_values": (
        AggregateSpec,
        dto.AggregateResult,
        "Unweighted zone-observation statistics in EUR/m², not transaction prices.",
    ),
    "distribution_land_values": (
        HistogramSpec,
        dto.DistributionResult,
        "Count zone observations in explicit value bins.",
    ),
    "compare_land_values": (
        CompareSpec,
        dto.CompareResult,
        "Compare explicit populations; deltas only when evidence confirms comparability.",
    ),
    "export_analysis": (
        ExportRequest,
        None,
        "Return bounded CSV with verified digest and portable analysis artifact; no filesystem writes.",
    ),
    "get_methodology": (
        Empty,
        dto.Methodology,
        "Read metric definitions, scope and limitations.",
    ),
}
OPS = {
    "aggregate": "aggregate_land_values",
    "distribution": "distribution_land_values",
    "compare": "compare_land_values",
    "zones": "query_zones",
}


def base_url(value=None):
    value = (
        value
        if value is not None
        else os.environ.get("PROPMETRICS_API_URL", "http://127.0.0.1:8000")
    )
    try:
        p = urlsplit(value)
        if (
            p.scheme != "http"
            or not p.hostname
            or not ipaddress.ip_address(p.hostname).is_loopback
            or p.username is not None
            or p.password is not None
            or p.path not in ("", "/")
            or p.query
            or p.fragment
            or p.port is None
            or not 1 <= p.port <= 65535
        ):
            raise ValueError()
    except ValueError:
        fail(
            "invalid_request",
            "API URL must be a literal loopback HTTP address and port.",
        )
    return value.rstrip("/")


def validate(name, args):
    if name not in TOOLS:
        fail("unsupported_operation", "Unknown read-only tool.")
    try:
        return (
            TypeAdapter(TOOLS[name][0])
            .validate_python(args)
            .model_dump(exclude_none=True)
        )
    except ValidationError:
        fail("invalid_request", "Arguments do not match the v1 tool input schema.")


class APIClient:
    def __init__(self, url=None):
        self.url = base_url(url)

    def request(
        self, method, path, *, params=None, payload=None, csv_response=False, limit=None
    ):
        cap = limit if limit is not None else CSV_LIMIT if csv_response else JSON_LIMIT
        try:
            with httpx.Client(
                base_url=self.url,
                trust_env=False,
                follow_redirects=False,
                timeout=httpx.Timeout(35, connect=3),
            ) as client:
                with client.stream(
                    method,
                    "/api/v1/" + path,
                    params=params,
                    json=payload,
                    headers={"Accept-Encoding": "identity"},
                ) as response:
                    success = response.status_code == 200
                    if not success:
                        cap = JSON_LIMIT
                    data = bytearray()
                    for chunk in response.iter_bytes(chunk_size=65536):
                        if len(data) + len(chunk) > cap:
                            fail(
                                "limit_exceeded",
                                "Response exceeds adapter limit; use the CLI for larger CSV exports.",
                                413,
                            )
                        data.extend(chunk)
                    raw = bytes(data)
                    headers = response.headers
                    if not success:
                        try:
                            obj = json.loads(raw)
                            dto.ErrorResponse.model_validate(obj)
                        except (ValueError, ValidationError):
                            fail(
                                "resource_unavailable",
                                "Unexpected HTTP error response.",
                                503,
                            )
                        raise ClientError(obj, response.status_code)
                    if csv_response:
                        if not headers.get("content-type", "").startswith("text/csv"):
                            fail("internal_error", "Unexpected CSV media type.", 500)
                        return raw, headers
                    try:
                        return json.loads(raw)
                    except (ValueError, UnicodeError):
                        fail(
                            "internal_error", "Invalid JSON response from service.", 500
                        )
        except httpx.TimeoutException:
            fail("deadline_exceeded", "Local API request timed out.", 504)
        except httpx.HTTPError:
            fail("resource_unavailable", "Local API connection failed.", 503)

    def call(self, name, args):
        args = validate(name, args)
        if name == "export_analysis":
            return self.export(args, limit=MCP_CSV_LIMIT)
        if name == "list_datasets":
            if "snapshot_id" in args:
                result = self.request("GET", "datasets/" + args["snapshot_id"])
                expected = dto.DatasetDetail
            else:
                result = self.request("GET", "datasets", params=args)
                expected = dto.Datasets
        elif name == "get_zone":
            path = "zones/{release_id}/{reference_date}/".format(**args)
            path += b64(args["source_zone_id"].encode("utf-8"))
            result = self.request(
                "GET", path, params={"snapshot_id": args["snapshot_id"]}
            )
            expected = dto.ZoneDetail
        elif name in ("list_municipalities", "list_land_uses", "get_methodology"):
            path = {
                "list_municipalities": "municipalities",
                "list_land_uses": "land-uses",
                "get_methodology": "methodology",
            }[name]
            result = self.request("GET", path, params=args)
            expected = TOOLS[name][1]
        else:
            path = next(op for op, tool in OPS.items() if name == tool)
            result = self.request(
                "POST", "zones/query" if path == "zones" else path, payload=args
            )
            expected = TOOLS[name][1]
        try:
            TypeAdapter(expected).validate_python(result)
        except ValidationError:
            fail("internal_error", "Unexpected HTTP response schema.", 500)
        return result

    def export(self, args, *, limit=CSV_LIMIT):
        args = validate("export_analysis", args)
        op, spec = args["operation"], args["spec"]
        result = self.call(OPS[op], spec | ({"page_size": 1} if op == "zones" else {}))
        manifest = self.call("list_datasets", {"snapshot_id": result["snapshot_id"]})
        if (
            manifest["snapshot_id"] != result["snapshot_id"]
            or manifest["data_kind"] != result["data_kind"]
            or any(r not in manifest["date_releases"] for r in result["releases"])
        ):
            fail("internal_error", "Manifest identity mismatch.", 500)
        raw, headers = self.request(
            "POST", "export", payload=args, csv_response=True, limit=limit
        )
        values = {
            k: headers.get("x-" + k.replace("_", "-"))
            for k in (
                "analysis_id",
                "snapshot_id",
                "contract_version",
                "metric_version",
                "row_count",
                "csv_sha256",
            )
        }
        try:
            if any(
                values[k] != result[k]
                for k in (
                    "analysis_id",
                    "snapshot_id",
                    "contract_version",
                    "metric_version",
                )
            ):
                raise ValueError()
            if values["csv_sha256"] != hashlib.sha256(raw).hexdigest():
                raise ValueError()
            if int(headers["content-length"]) != len(raw):
                raise ValueError()
            text = raw.decode("utf-8")
            reader = csv.reader(io.StringIO(text, newline=""), strict=True)
            columns = PREFIX + COLUMNS[op] + ["limitation_codes"]
            if next(reader) != columns:
                raise ValueError()
            count = 0
            for row in reader:
                count += 1
                if len(row) != len(columns) or row[: len(PREFIX)] != [
                    result[k] for k in PREFIX
                ]:
                    raise ValueError()
            if not re.fullmatch(
                r"0|[1-9][0-9]*", values["row_count"] or ""
            ) or count != int(values["row_count"]):
                raise ValueError()
            if op == "zones" and count != result["observation_count"]:
                raise ValueError()
            if op == "aggregate" and count != len(result["rows"]):
                raise ValueError()
            if op == "compare" and count != 2:
                raise ValueError()
            if op == "distribution" and count != len(result["bins"]) + 2:
                raise ValueError()
        except (
            ValueError,
            KeyError,
            TypeError,
            UnicodeError,
            StopIteration,
            csv.Error,
        ):
            fail(
                "internal_error",
                "CSV identity, digest, length or row-count verification failed.",
                500,
            )
        values["row_count"] = count
        return dict(
            csv=text, headers=values, artifact=artifact(result, values["csv_sha256"])
        )


def json_bytes(obj):
    return canonical(obj) + b"\n"
