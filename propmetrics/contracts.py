"""Strict, shared v1 analytical input models and reproducibility identity."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .identity import check_id, decimal_string, digest, parse_date, parse_decimal
from .storage import hash_id

CONTRACT_VERSION = "v1"
METRIC_VERSION = "brw-unweighted-v1"
GROUPS = ("reference_date", "municipality_id", "land_use_code")


class ContractError(ValueError):
    def __init__(self, code, field="", reason="", message=None):
        self.code = code
        self.field = field
        self.reason = reason
        super().__init__(message or reason or code)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema, handler):
        schema = handler.resolve_ref_schema(handler(core_schema))
        # Optional means omitted, never explicit null. Runtime validation below
        # and this schema agree without sacrificing internal None defaults.
        for field in schema.get("properties", {}).values():
            if field.get("default", False) is None:
                field.pop("default")
                if "anyOf" in field:
                    branches = [b for b in field["anyOf"] if b.get("type") != "null"]
                    if len(branches) == 1:
                        field.pop("anyOf")
                        field.update(branches[0])
                    else:
                        field["anyOf"] = branches
        properties = schema.get("properties", {})
        if "municipality_ids" in properties:
            schema["allOf"] = [
                {
                    "oneOf": [
                        {"required": [a], "not": {"required": [b]}},
                        {"required": [b], "not": {"required": [a]}},
                    ]
                }
                for a, b in (
                    ("municipality_ids", "all_municipalities"),
                    ("land_use_codes", "canonical_cohort_id"),
                )
            ]
        return schema

    @model_validator(mode="before")
    @classmethod
    def reject_nulls(cls, value):
        if isinstance(value, dict) and any(v is None for v in value.values()):
            raise ValueError("null_request_field")
        return value


IDs = Annotated[list[str], Field(min_length=1, max_length=30)]
Codes = Annotated[list[str], Field(min_length=1, max_length=10)]


class SelectionFields(StrictModel):
    reference_dates: Annotated[list[str], Field(min_length=1, max_length=10)]
    municipality_ids: IDs | None = None
    all_municipalities: Literal[True] | None = None
    land_use_codes: Codes | None = None
    canonical_cohort_id: str | None = None

    @model_validator(mode="before")
    @classmethod
    def validate_all_selector(cls, value):
        if (
            isinstance(value, dict)
            and "all_municipalities" in value
            and value["all_municipalities"] is not True
        ):
            raise ValueError("invalid_municipality_selector")
        return value

    @model_validator(mode="after")
    def validate_selection(self):
        if (self.municipality_ids is None) == (self.all_municipalities is None):
            raise ValueError("exactly_one_municipality_selector")
        if (
            self.all_municipalities is not None
            and type(self.all_municipalities) is not bool
        ):
            raise ValueError("invalid_municipality_selector")
        if (self.land_use_codes is None) == (self.canonical_cohort_id is None):
            raise ValueError("exactly_one_land_use_selector")
        for field in ("reference_dates", "municipality_ids", "land_use_codes"):
            values = getattr(self, field)
            if values is not None:
                if len(values) != len(set(values)):
                    raise ValueError("duplicate_selector")
                for value in values:
                    (parse_date if field == "reference_dates" else check_id)(value)
                setattr(self, field, sorted(values))
        if self.canonical_cohort_id is not None:
            check_id(self.canonical_cohort_id)
        return self

    def single(self):
        if len(self.reference_dates) != 1 or len(self.land_use_codes or []) > 1:
            raise ValueError("one_date_and_one_cohort_required")
        return self


class Selection(SelectionFields):
    snapshot_id: str

    @model_validator(mode="after")
    def validate_snapshot(self):
        hash_id(self.snapshot_id, "s1")
        return self


class AggregateSpec(Selection):
    group_by: Annotated[
        list[Literal["reference_date", "municipality_id", "land_use_code"]],
        Field(min_length=1, max_length=3),
    ]

    @model_validator(mode="after")
    def validate_groups(self):
        if "reference_date" not in self.group_by or len(set(self.group_by)) != len(
            self.group_by
        ):
            raise ValueError("invalid_group_by")
        if len(self.land_use_codes or []) > 1 and "land_use_code" not in self.group_by:
            raise ValueError("explicit_codes_require_grouping")
        self.group_by = [key for key in GROUPS if key in self.group_by]
        return self


class HistogramSpec(Selection):
    edges: Annotated[list[str], Field(min_length=2, max_length=51)]

    @model_validator(mode="after")
    def validate_edges(self):
        self.single()
        edges = [parse_decimal(v) for v in self.edges]
        if any(a >= b for a, b in zip(edges, edges[1:])):
            raise ValueError("nonascending_edges")
        self.edges = [decimal_string(v) for v in edges]
        return self


class CompareSpec(StrictModel):
    snapshot_id: str
    a: SelectionFields
    b: SelectionFields

    @model_validator(mode="after")
    def validate_sides(self):
        hash_id(self.snapshot_id, "s1")
        self.a.single()
        self.b.single()
        return self


def analysis_id(operation, spec, releases, cohorts):
    return "a1-" + digest(
        dict(
            contract_version=CONTRACT_VERSION,
            metric_version=METRIC_VERSION,
            operation=operation,
            spec=spec,
            releases=releases,
            resolved_cohorts=cohorts,
        )
    )
