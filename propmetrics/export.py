"""Bounded deterministic CSV and portable analysis metadata."""

import hashlib
import io
from typing import Annotated, Literal
from pydantic import Field
from .contracts import (
    StrictModel,
    AggregateSpec,
    HistogramSpec,
    CompareSpec,
    ZoneSpec,
    ContractError,
)
from .deadline import check_deadline
from .analytics import analyze, METRICS
from .zones import Zones, FIELDS

MAX_ROWS = 50_000
MAX_BYTES = 10 * 1024 * 1024
PREFIX = [
    "snapshot_id",
    "analysis_id",
    "contract_version",
    "metric_version",
    "data_kind",
]
METRIC_COLUMNS = ["observation_count", *[f"{m}_eur_per_m2" for m in METRICS]]
DATE = ["release_id", "reference_date"]
COLUMNS = {
    "zones": [
        *FIELDS[:4],
        "municipality_name",
        "land_use_code",
        "land_use_label",
        "eur_per_m2",
        "district",
        "plz",
    ],
    "aggregate": DATE + ["municipality_id", "land_use_code"] + METRIC_COLUMNS,
    "distribution": DATE
    + ["bin_kind", "lower", "upper", "upper_inclusive", "observation_count"],
    "compare": ["side"]
    + DATE
    + METRIC_COLUMNS
    + ["comparability_status", "median_delta_eur_per_m2", "median_delta_percent"],
}


class AggregateExport(StrictModel):
    operation: Literal["aggregate"]
    spec: AggregateSpec
    format: Literal["csv"]


class DistributionExport(StrictModel):
    operation: Literal["distribution"]
    spec: HistogramSpec
    format: Literal["csv"]


class CompareExport(StrictModel):
    operation: Literal["compare"]
    spec: CompareSpec
    format: Literal["csv"]


class ZoneExport(StrictModel):
    operation: Literal["zones"]
    spec: ZoneSpec
    format: Literal["csv"]


ExportRequest = Annotated[
    AggregateExport | DistributionExport | CompareExport | ZoneExport,
    Field(discriminator="operation"),
]


def limitation_codes(*groups):
    return ";".join(sorted({entry["code"] for group in groups for entry in group}))


def rows(result):
    op = result["operation"]
    codes = limitation_codes(result["limitations"])
    if op == "zones":
        for row in result["records"]:
            yield dict(**row, limitation_codes=codes)
    elif op == "aggregate":
        for row in result["rows"]:
            yield {**row, **row["metrics"], "limitation_codes": codes}
    elif op == "distribution":
        date = result["releases"][0]
        yield dict(
            **date,
            bin_kind="underflow",
            lower=None,
            upper=result["edges"][0],
            upper_inclusive=False,
            observation_count=result["underflow_count"],
            limitation_codes=codes,
        )
        for bin in result["bins"]:
            yield dict(**date, **bin, bin_kind="bin", limitation_codes=codes)
        yield dict(
            **date,
            bin_kind="overflow",
            lower=result["edges"][-1],
            upper=None,
            upper_inclusive=False,
            observation_count=result["overflow_count"],
            limitation_codes=codes,
        )
    elif op == "compare":
        for side in ("a", "b"):
            entry = result[side]
            yield dict(
                **entry,
                **entry["metrics"],
                side=side,
                comparability_status=result["comparability"]["status"],
                median_delta_eur_per_m2=result["median_delta_eur_per_m2"],
                median_delta_percent=result["median_delta_percent"],
                limitation_codes=limitation_codes(
                    result["limitations"], entry["limitations"]
                ),
            )


def csv_value(key, value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, str) and key not in {
        *METRIC_COLUMNS,
        "lower",
        "upper",
        "median_delta_eur_per_m2",
        "median_delta_percent",
        "eur_per_m2",
    }:
        if value and (
            value[0] in "'=+-@"
            or value[0].isspace()
            or ord(value[0]) < 32
            or ord(value[0]) == 127
        ):
            return "'" + value
    return value


def encode_csv(result):
    columns = PREFIX + COLUMNS[result["operation"]] + ["limitation_codes"]
    # Bounded in-memory spool, preflight every row and byte before sending.
    with io.BytesIO() as spool:

        def quote(value):
            value = str(value)
            if any(c in value for c in (",", '"', "\r", "\n")):
                return '"' + value.replace('"', '""') + '"'
            return value

        def append(values):
            check_deadline()
            data = (",".join(quote(v) for v in values) + "\n").encode("utf-8")
            if spool.tell() + len(data) > MAX_BYTES:
                raise ContractError("limit_exceeded", "export", "max_csv_bytes")
            spool.write(data)

        append(columns)
        count = 0
        for row in rows(result):
            count += 1
            if count > MAX_ROWS:
                raise ContractError("limit_exceeded", "export", "max_csv_rows")
            append(
                [csv_value(k, result[k] if k in PREFIX else row[k]) for k in columns]
            )
        data = spool.getvalue()
    headers = {
        "X-Analysis-Id": result["analysis_id"],
        "X-Snapshot-Id": result["snapshot_id"],
        "X-Contract-Version": result["contract_version"],
        "X-Metric-Version": result["metric_version"],
        "X-Row-Count": str(count),
        "X-CSV-SHA256": hashlib.sha256(data).hexdigest(),
        "Content-Disposition": f'attachment; filename="propmetrics-{result["operation"]}-{result["analysis_id"]}.csv"',
    }
    return data, headers


def artifact(result, csv_sha256=None):
    return dict(
        artifact_version="1",
        **{
            k: result[k]
            for k in (
                "contract_version",
                "metric_version",
                "operation",
                "snapshot_id",
                "data_kind",
                "analysis_id",
                "releases",
                "resolved_cohorts",
                "coverage",
                "limitations",
            )
        },
        spec=result["normalized_spec"],
        manifest_path="/api/v1/datasets/" + result["snapshot_id"],
        csv_sha256=csv_sha256,
    )


def export_analysis(store, request):
    if request.operation == "zones":
        with Zones(store, request.spec).export(MAX_ROWS) as result:
            return encode_csv(result)
    result = analyze(
        store, request.operation, request.spec.model_dump(exclude_none=True)
    )
    return encode_csv(result)
