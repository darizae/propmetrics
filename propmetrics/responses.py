"""Public v1 response DTOs, shared by discovery and analysis."""

from typing import Literal, Annotated
from pydantic import BaseModel, ConfigDict, Field
from .contracts import AggregateSpec, HistogramSpec, CompareSpec, ZoneSpec


class Wire(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Detail(Wire):
    field: str
    reason: str


class ErrorBody(Wire):
    code: str
    message: str
    details: list[Detail]
    request_id: str
    retryable: bool


class ErrorResponse(Wire):
    error: ErrorBody


class Live(Wire):
    status: Literal["alive"]


class Ready(Wire):
    status: Literal["ready"]
    snapshot_id: str
    contract_version: Literal["v1"]


class DateRelease(Wire):
    reference_date: str
    release_id: str


class ResolvedCohort(DateRelease):
    side: Literal["selection", "a", "b"]
    land_use_codes: list[str]
    mapping_version: str | None


class ReasonCount(Wire):
    reason: str
    count: int


class Coverage(Wire):
    release_id: str
    scope: Literal["release"]
    reference_dates: list[str]
    source_count: int
    accepted_count: int
    rejected_count: int
    rejected_by_reason: list[ReasonCount]


class Limitation(Wire):
    code: str
    message: str
    evidence_ref: str | None


class Metrics(Wire):
    observation_count: int
    min_eur_per_m2: str | None
    p25_eur_per_m2: str | None
    median_eur_per_m2: str | None
    p75_eur_per_m2: str | None
    max_eur_per_m2: str | None


class Envelope(Wire):
    contract_version: Literal["v1"]
    metric_version: Literal["brw-unweighted-v1"]
    snapshot_id: str
    data_kind: Literal["synthetic", "official"]
    analysis_id: str
    releases: list[DateRelease]
    resolved_cohorts: list[ResolvedCohort]
    units: Literal["EUR/m2"]
    methodology_path: Literal["/api/v1/methodology"]
    coverage: list[Coverage]
    limitations: list[Limitation]
    observation_count: int
    empty: bool


class AggregateRow(DateRelease):
    municipality_id: str | None
    land_use_code: str | None
    metrics: Metrics


class AggregateResult(Envelope):
    operation: Literal["aggregate"]
    normalized_spec: AggregateSpec
    rows: list[AggregateRow]
    row_count: int
    empty_dates: list[str]


class Bin(Wire):
    lower: str
    upper: str
    upper_inclusive: bool
    observation_count: int


class DistributionResult(Envelope):
    operation: Literal["distribution"]
    normalized_spec: HistogramSpec
    edges: list[str]
    bins: list[Bin]
    underflow_count: int
    overflow_count: int


class CompareSide(DateRelease):
    metrics: Metrics
    limitations: list[Limitation]


class Comparability(Wire):
    status: Literal["confirmed", "unknown", "not_comparable"]
    reason_codes: list[str]
    evidence_refs: list[str]


class CompareResult(Envelope):
    operation: Literal["compare"]
    normalized_spec: CompareSpec
    a: CompareSide
    b: CompareSide
    comparability: Comparability
    median_delta_eur_per_m2: str | None
    median_delta_percent: str | None


class Page(Wire):
    next_cursor: str | None
    has_more: bool


class Dataset(Wire):
    snapshot_id: str
    reference_dates: list[str]
    release_ids: list[str]
    data_kind: Literal["synthetic", "official"]


class Datasets(Page):
    items: list[Dataset]
    active_snapshot_id: str | None
    catalog_generation: str


class Source(Wire):
    source_key: str
    url: str
    publisher: str
    retrieved_at_utc: str
    archive_sha256: str
    archive_bytes: int
    license_name: str
    license_url: str
    attribution: str
    metadata_urls: list[str]


class ArtifactHash(Wire):
    kind: str
    sha256: str


class Release(Wire):
    release_id: str
    reference_dates: list[str]
    schema_version: str
    processing_version: str
    mapping_version: str
    source_crs: str
    analysis_crs: str
    display_crs: str
    sources: list[Source]
    artifact_sha256: list[ArtifactHash]
    quality_report_sha256: str


class Evidence(Wire):
    evidence_ref: str
    a: DateRelease
    b: DateRelease
    a_municipality_ids: list[str] | None = None
    b_municipality_ids: list[str] | None = None
    a_all_municipalities: Literal[True] | None = None
    b_all_municipalities: Literal[True] | None = None
    a_land_use_codes: list[str]
    b_land_use_codes: list[str]
    a_mapping_version: str | None
    b_mapping_version: str | None
    status: Literal["confirmed", "unknown", "not_comparable"]
    reason_codes: list[str]
    public_summary: str
    references: list[str]


class DefaultCohort(Wire):
    reference_date: str
    land_use_code: str | None
    canonical_cohort_id: str | None


class DatasetDetail(Wire):
    snapshot_id: str
    data_kind: Literal["synthetic", "official"]
    date_releases: list[DateRelease]
    releases: list[Release]
    coverage: list[Coverage]
    comparability_evidence: list[Evidence]
    default_cohorts: list[DefaultCohort]
    limitations: list[Limitation]


class Municipality(Wire):
    municipality_id: str
    name: str
    district: str | None
    region: str | None


class Cohort(Wire):
    canonical_cohort_id: str
    label: str
    mapping_version: str
    member_codes: list[str]


class LandUse(Wire):
    land_use_code: str
    label: str
    taxonomy_version: str
    canonical_cohorts: list[Cohort]


class DictionaryPage(Page):
    snapshot_id: str
    reference_date: str
    release_id: str


class Municipalities(DictionaryPage):
    items: list[Municipality]


class LandUses(DictionaryPage):
    items: list[LandUse]


class MetricDefinition(Wire):
    name: str
    description: str


class Methodology(Wire):
    contract_version: Literal["v1"]
    metric_version: Literal["brw-unweighted-v1"]
    units: Literal["EUR/m2"]
    metric_definitions: list[MetricDefinition]
    cohort_policy: str
    rounding_policy: str
    limitations: list[Limitation]


class ZoneRecord(DateRelease):
    source_zone_id: str
    municipality_id: str
    municipality_name: str
    land_use_code: str
    land_use_label: str
    eur_per_m2: str
    district: str | None
    plz: str | None


Position = Annotated[list[float], Field(min_length=2, max_length=2)]
Ring = Annotated[list[Position], Field(min_length=4)]
PolygonCoordinates = Annotated[list[Ring], Field(min_length=1)]


class Polygon(Wire):
    type: Literal["Polygon"]
    coordinates: PolygonCoordinates


class MultiPolygon(Wire):
    type: Literal["MultiPolygon"]
    coordinates: Annotated[list[PolygonCoordinates], Field(min_length=1)]


class GeometryInfo(Wire):
    status: Literal["not_requested", "original", "simplified", "unavailable"]
    tolerance_m: str | None
    reason: str | None


class ZoneItem(Wire):
    record: ZoneRecord
    geometry: Annotated[Polygon | MultiPolygon, Field(discriminator="type")] | None
    geometry_info: GeometryInfo


class ZonesResult(Envelope, Page):
    operation: Literal["zones"]
    normalized_spec: ZoneSpec
    items: list[ZoneItem]
    returned_count: int
    geometry_incomplete: bool


class ZoneDetail(Wire):
    snapshot_id: str
    data_kind: Literal["synthetic", "official"]
    contract_version: Literal["v1"]
    metric_version: Literal["brw-unweighted-v1"]
    units: Literal["EUR/m2"]
    item: ZoneItem
    coverage: list[Coverage]
    limitations: list[Limitation]
    methodology_path: Literal["/api/v1/methodology"]
