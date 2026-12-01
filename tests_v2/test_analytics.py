"""Independent numeric oracle and strict analytical-contract checks."""

import copy
from decimal import Decimal
import hashlib
import json

import pytest
from pydantic import ValidationError

from propmetrics.analytics import analyze
from propmetrics.contracts import AggregateSpec, ContractError, analysis_id
from propmetrics.fixture import FIXTURE, create_fixture, make_archive
from propmetrics.ingestion import normalize_fixture
from propmetrics.storage import Store, load_json

A, B, C = "00000001", "00000002", "00000003"
D23, D24 = "2023-01-01", "2024-01-01"


@pytest.fixture
def dataset(tmp_path):
    store = Store(tmp_path / "store")
    return store, create_fixture(store.root)


def selection(day=D23, ids=None):
    return dict(
        reference_dates=[day], municipality_ids=ids or [A], land_use_codes=["RES"]
    )


def aggregate(store, sid, **kwargs):
    return analyze(
        store,
        "aggregate",
        dict(
            snapshot_id=sid, **(selection() | {"group_by": ["reference_date"]} | kwargs)
        ),
    )


def metrics(n, *values):
    return dict(
        observation_count=n,
        **dict(
            zip(
                (
                    "min_eur_per_m2",
                    "p25_eur_per_m2",
                    "median_eur_per_m2",
                    "p75_eur_per_m2",
                    "max_eur_per_m2",
                ),
                values,
                strict=True,
            )
        ),
    )


def test_aggregate_oracle_and_order(dataset):
    store, sid = dataset
    result = aggregate(
        store,
        sid,
        reference_dates=[D24, D23],
        municipality_ids=[B, A],
        group_by=["municipality_id", "reference_date"],
    )
    assert result["observation_count"] == 6
    assert result["data_kind"] == "synthetic"
    assert result["empty"] is False
    assert result["row_count"] == 4
    assert result["empty_dates"] == []
    assert [
        (r["reference_date"], r["municipality_id"], r["land_use_code"], r["metrics"])
        for r in result["rows"]
    ] == [
        (D23, A, None, metrics(2, "100.00", "150.00", "200.00", "250.00", "300.00")),
        (D23, B, None, metrics(1, *["400.00"] * 5)),
        (D24, A, None, metrics(2, "150.00", "225.00", "300.00", "375.00", "450.00")),
        (D24, B, None, metrics(1, *["500.00"] * 5)),
    ]
    assert len(result["coverage"]) == 2
    assert all(
        c["source_count"] == c["accepted_count"] == 4 and c["rejected_count"] == 0
        for c in result["coverage"]
    )
    pooled = aggregate(store, sid, reference_dates=[D23, D24], municipality_ids=[A, B])
    assert [r["metrics"] for r in pooled["rows"]] == [
        metrics(3, "100.00", "200.00", "300.00", "350.00", "400.00"),
        metrics(3, "150.00", "300.00", "450.00", "475.00", "500.00"),
    ]
    both = aggregate(
        store,
        sid,
        land_use_codes=["RES", "COM"],
        group_by=["land_use_code", "reference_date"],
    )
    assert [
        (r["land_use_code"], r["metrics"]["observation_count"]) for r in both["rows"]
    ] == [("COM", 1), ("RES", 2)]


def test_empty_vs_invalid(dataset):
    store, sid = dataset
    empty = aggregate(store, sid, reference_dates=[D24, D23], municipality_ids=[C])
    assert empty["empty"] and empty["observation_count"] == 0
    assert empty["row_count"] == 2
    assert empty["empty_dates"] == [D23, D24]
    assert all(r["metrics"] == metrics(0, *[None] * 5) for r in empty["rows"])
    grouped = aggregate(
        store, sid, municipality_ids=[C], group_by=["reference_date", "municipality_id"]
    )
    assert grouped["rows"] == [] and grouped["empty_dates"] == [D23]
    for args, code in [
        ({"municipality_ids": ["unknown"]}, "invalid_selection"),
        ({"municipality_ids": ["' OR 1=1 --"]}, "invalid_selection"),
        ({"land_use_codes": ["unknown"]}, "invalid_selection"),
        ({"reference_dates": ["1999-01-01"]}, "unsupported_date"),
    ]:
        with pytest.raises(ContractError) as err:
            aggregate(store, sid, **args)
        assert err.value.code == code
    with pytest.raises(ContractError, match="unknown_snapshot"):
        aggregate(store, "s1-" + "0" * 64)


@pytest.mark.parametrize(
    "changes",
    [
        {"reference_dates": []},
        {"reference_dates": [D23, D23]},
        {"reference_dates": ["2023-02-29"]},
        {"reference_dates": ["2023-1-01"]},
        {"municipality_ids": []},
        {"municipality_ids": None},
        {"municipality_ids": [1]},
        {"municipality_ids": [A, A]},
        {"municipality_ids": [A] * 31},
        {"land_use_codes": []},
        {"land_use_codes": ["RES", "RES"]},
        {"land_use_codes": ["RES", "COM"]},
        {"canonical_cohort_id": "unknown"},
        {"all_municipalities": True},
        {"group_by": ["month"]},
        {"group_by": ["municipality_id"]},
        {"group_by": ["reference_date", "reference_date"]},
        {"sql": "SELECT 1"},
    ],
)
def test_strict_request_rejection(changes):
    request = dict(
        snapshot_id="s1-" + "a" * 64, **selection(), group_by=["reference_date"]
    )
    with pytest.raises(ValidationError):
        AggregateSpec.model_validate(request | changes)


@pytest.mark.parametrize("value", [False, 1, 0, "true", None])
def test_all_municipalities_strict(value):
    request = dict(
        snapshot_id="s1-" + "a" * 64,
        reference_dates=[D23],
        all_municipalities=value,
        land_use_codes=["RES"],
        group_by=["reference_date"],
    )
    with pytest.raises(ValidationError):
        AggregateSpec.model_validate(request)


def test_all_municipalities(dataset):
    store, sid = dataset
    result = analyze(
        store,
        "aggregate",
        dict(
            snapshot_id=sid,
            reference_dates=[D23],
            all_municipalities=True,
            land_use_codes=["RES"],
            group_by=["reference_date"],
        ),
    )
    assert result["rows"][0]["metrics"]["observation_count"] == 3


def test_histogram_oracle(dataset):
    store, sid = dataset

    def run(edges, ids=None):
        return analyze(
            store,
            "distribution",
            dict(snapshot_id=sid, **selection(D24, ids), edges=edges),
        )

    result = run(["100", "150.00", "300", "450"])
    assert result["edges"] == ["100", "150", "300", "450"]
    assert result["bins"] == [
        dict(lower="100", upper="150", upper_inclusive=False, observation_count=0),
        dict(lower="150", upper="300", upper_inclusive=False, observation_count=1),
        dict(lower="300", upper="450", upper_inclusive=True, observation_count=1),
    ]
    assert result["underflow_count"] == result["overflow_count"] == 0
    assert result["observation_count"] == 2
    result = run(["200", "400"])
    assert result["underflow_count"] == result["overflow_count"] == 1
    assert result["bins"][0]["observation_count"] == 0
    assert run(["-0.00", "450"])["edges"] == ["0", "450"]
    assert run(["0", "1000"], [C])["empty"]
    for edges in (
        ["1"],
        ["2", "1"],
        ["2", "2.00"],
        ["NaN", "2"],
        [1, 2],
        ["1e0", "2"],
        ["0.000000001", "2"],
        [str(i) for i in range(52)],
    ):
        with pytest.raises(ValidationError):
            run(edges)


def test_comparison_evidence_and_scope(dataset):
    store, sid = dataset

    def compare(snapshot, a, b):
        return analyze(store, "compare", dict(snapshot_id=snapshot, a=a, b=b))

    a, b = selection(D23), selection(D24)
    result = compare(sid, a, b)
    assert result["comparability"]["status"] == "confirmed"
    assert result["median_delta_eur_per_m2"] == "100.00"
    assert result["median_delta_percent"] == "50.00"
    reverse = compare(sid, b, a)
    assert reverse["median_delta_eur_per_m2"] == "-100.00"
    assert reverse["median_delta_percent"] == "-33.33"
    assert reverse["analysis_id"] != result["analysis_id"]
    result_b = compare(sid, selection(D23, [B]), selection(D24, [B]))
    assert result_b["median_delta_percent"] == "25.00"
    assert compare(sid, a, a)["comparability"]["status"] == "unknown"
    empty = compare(sid, selection(D23, [C]), b)
    assert not empty["empty"] and empty["a"]["metrics"]["observation_count"] == 0
    assert empty["median_delta_percent"] is None
    assert "empty_side" in empty["comparability"]["reason_codes"]
    assert compare(sid, selection(D23, [C]), selection(D24, [C]))["empty"]
    old = store.snapshot(sid)
    unknown = store.publish(old["identity"]["release_ids"])
    result = compare(unknown, a, b)
    assert (
        result["comparability"]["status"] == "unknown"
        and result["median_delta_eur_per_m2"] is None
    )
    negative = copy.deepcopy(old["compatibility"][0])
    negative.update(
        status="not_comparable",
        reason_codes=["coverage_discontinuity"],
        evidence_ref="fixture-negative",
    )
    incompatible = store.publish(
        old["identity"]["release_ids"],
        compatibility=[old["compatibility"][0], negative],
    )
    result = compare(incompatible, a, b)
    assert result["comparability"]["status"] == "not_comparable"
    assert result["median_delta_percent"] is None
    assert len(compare(sid, a, a)["coverage"]) == 1


def test_canonical_identity_and_corrected_snapshot(dataset):
    store, sid = dataset
    result = aggregate(
        store,
        sid,
        reference_dates=[D24, D23],
        municipality_ids=[B, A],
        group_by=["municipality_id", "reference_date"],
    )
    other = aggregate(
        store,
        sid,
        reference_dates=[D23, D24],
        municipality_ids=[A, B],
        group_by=["reference_date", "municipality_id"],
    )
    assert result == other
    assert result["analysis_id"] != aggregate(store, sid)["analysis_id"]
    # Independent canonical serializer and fixed vector from reviewed contract.
    spec = dict(
        snapshot_id="s1-" + "a" * 64, **selection(), group_by=["reference_date"]
    )
    releases = [dict(reference_date=D23, release_id="r1-" + "b" * 64)]
    cohorts = [
        dict(
            **releases[0],
            side="selection",
            land_use_codes=["RES"],
            mapping_version=None,
        )
    ]
    preimage = dict(
        contract_version="v1",
        metric_version="brw-unweighted-v1",
        operation="aggregate",
        spec=spec,
        releases=releases,
        resolved_cohorts=cohorts,
    )
    expected = "a1-4b40618ed100f209857338ca028357c2e79ff7c4fb569b7ea94737f4105f0478"
    assert (
        "a1-"
        + hashlib.sha256(
            json.dumps(
                preimage, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ).encode()
        ).hexdigest()
        == expected
    )
    assert analysis_id("aggregate", spec, releases, cohorts) == expected
    corrected = create_fixture(store.root, corrected=True)
    before = aggregate(store, sid, reference_dates=[D24])
    after = aggregate(store, corrected, reference_dates=[D24])
    assert before["rows"][0]["metrics"]["median_eur_per_m2"] == "300.00"
    assert after["rows"][0]["metrics"]["median_eur_per_m2"] == "350.00"
    assert before["analysis_id"] != after["analysis_id"]


def test_exact_precision_multi_date_release_and_mapping(tmp_path):
    store = Store(tmp_path / "store")
    source = load_json(FIXTURE)
    source["rows"][0]["eur_per_m2"] = "100.005"
    source["rows"][1]["eur_per_m2"] = "100.015"
    cohort = dict(
        canonical_cohort_id="fixture-res",
        label="Fixture residential",
        mapping_version="fixture-map-1",
        member_codes=["RES"],
    )
    source["dictionary"]["land_uses"]["RES"]["canonical_cohorts"] = [cohort]
    rid = normalize_fixture(store, make_archive(tmp_path / "source.zip", source))
    sid = store.publish([rid])
    result = aggregate(store, sid, reference_dates=[D23, D24])
    assert result["rows"][0]["metrics"] == metrics(
        2, "100.00", "100.01", "100.01", "100.01", "100.02"
    )
    assert len(result["coverage"]) == 1 and result["coverage"][0]["source_count"] == 8
    mapped = analyze(
        store,
        "aggregate",
        dict(
            snapshot_id=sid,
            reference_dates=[D23],
            municipality_ids=[A],
            canonical_cohort_id="fixture-res",
            group_by=["reference_date"],
        ),
    )
    assert mapped["rows"][0]["metrics"] == result["rows"][0]["metrics"]
    assert mapped["resolved_cohorts"][0]["mapping_version"] == "fixture-map-1"
    with pytest.raises(ContractError, match="unknown_or_ambiguous_mapping"):
        analyze(
            store,
            "aggregate",
            dict(
                snapshot_id=sid,
                reference_dates=[D23],
                municipality_ids=[A],
                canonical_cohort_id="missing",
                group_by=["reference_date"],
            ),
        )
    histogram = analyze(
        store,
        "distribution",
        dict(snapshot_id=sid, **selection(), edges=["100.005", "100.01", "100.015"]),
    )
    assert [b["observation_count"] for b in histogram["bins"]] == [1, 1]
    # The median is determined before rounding.
    assert Decimal("100.01") == Decimal(
        mapped["rows"][0]["metrics"]["median_eur_per_m2"]
    )


def test_conflicting_subscope_and_explicit_unknown_evidence(dataset):
    store, sid = dataset
    old = store.snapshot(sid)
    evidence = copy.deepcopy(old["compatibility"][0])
    evidence.update(
        status="not_comparable",
        a_municipality_ids=[A],
        b_municipality_ids=[A],
        reason_codes=["coverage_discontinuity"],
        evidence_ref="fixture-negative-subscope",
    )
    changed = store.publish(
        old["identity"]["release_ids"],
        compatibility=[old["compatibility"][0], evidence],
    )
    request = dict(
        snapshot_id=changed, a=selection(D23, [A, B]), b=selection(D24, [A, B])
    )
    assert (
        analyze(store, "compare", request)["comparability"]["status"]
        == "not_comparable"
    )
    evidence.update(status="unknown", reason_codes=["unverified_mapping"])
    changed = store.publish(old["identity"]["release_ids"], compatibility=[evidence])
    result = analyze(
        store, "compare", dict(snapshot_id=changed, a=selection(D23), b=selection(D24))
    )
    assert result["comparability"] == dict(
        status="unknown",
        reason_codes=["unverified_mapping"],
        evidence_refs=["fixture-negative-subscope"],
    )
    assert result["median_delta_eur_per_m2"] is None


def test_independent_quantile_oracle_across_group_sizes(tmp_path):
    import random
    import statistics

    store = Store(tmp_path / "store")
    source = load_json(FIXTURE)
    source["reference_dates"] = [D23]
    base = source["rows"][0]
    source["rows"] = []
    rng = random.Random(9217)
    expected = {}
    for n in range(1, 17):
        mid = f"fixture-{n:02}"
        source["dictionary"]["municipalities"][mid] = dict(
            name=mid, district=None, region=None
        )
        values = [Decimal(rng.randrange(1, 10000000)) / Decimal(1000) for _ in range(n)]
        for i, v in enumerate(values):
            source["rows"].append(
                dict(
                    base,
                    municipality_id=mid,
                    source_zone_id=f"{mid}-{i}",
                    eur_per_m2=str(v),
                )
            )
        qs = (
            statistics.quantiles(values, n=4, method="inclusive")
            if n > 1
            else values * 3
        )
        expected[mid] = metrics(
            n, *(format(x, ".2f") for x in [min(values), *qs, max(values)])
        )
    rid = normalize_fixture(store, make_archive(tmp_path / "varied.zip", source))
    sid = store.publish([rid])
    result = analyze(
        store,
        "aggregate",
        dict(
            snapshot_id=sid,
            reference_dates=[D23],
            all_municipalities=True,
            land_use_codes=["RES"],
            group_by=["reference_date", "municipality_id"],
        ),
    )
    assert {r["municipality_id"]: r["metrics"] for r in result["rows"]} == expected
    assert result["observation_count"] == 136


def test_group_limit_is_not_partial(dataset, monkeypatch):
    store, sid = dataset
    monkeypatch.setattr("propmetrics.analytics.MAX_GROUPS", 1)
    with pytest.raises(ContractError, match="max_groups"):
        aggregate(
            store,
            sid,
            municipality_ids=[A, B],
            group_by=["reference_date", "municipality_id"],
        )
    with pytest.raises(ContractError, match="max_groups"):
        aggregate(store, sid, reference_dates=[D23, D24])


def test_inconsistent_multi_date_taxonomy(tmp_path):
    store = Store(tmp_path / "store")
    source = load_json(FIXTURE)
    original = create_fixture(store.root)
    old = store.snapshot(original)
    rid23 = old["identity"]["date_releases"][0]["release_id"]
    source["reference_dates"] = [D24]
    source["rows"] = [r for r in source["rows"] if r["reference_date"] == D24]
    source["dictionary"]["land_uses"]["RES"]["taxonomy_version"] = "inconsistent"
    rid24 = normalize_fixture(
        store, make_archive(tmp_path / "inconsistent.zip", source)
    )
    sid = store.publish([rid23, rid24])
    with pytest.raises(ContractError, match="inconsistent_taxonomy"):
        aggregate(store, sid, reference_dates=[D23, D24])
    assert aggregate(store, sid, reference_dates=[D24])["observation_count"] == 2
