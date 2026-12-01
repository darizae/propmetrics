"""Materialize the tracked fictional fixture through the real candidate writer."""

import argparse
from pathlib import Path
import tempfile
import zipfile

from .identity import canonical
from .ingestion import normalize_fixture
from .storage import Store, load_json

FIXTURE = Path(__file__).resolve().parents[1] / "tests_v2/fixtures/source.json"


def make_archive(path, source):
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        info = zipfile.ZipInfo("source.json", (2020, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(info, canonical(source))
    return path


def create_fixture(root, *, corrected=False, confirmed=True):
    store = Store(root)
    source = load_json(FIXTURE)
    releases = []
    with tempfile.TemporaryDirectory() as temp:
        for day in source["reference_dates"]:
            rows = [r for r in source["rows"] if r["reference_date"] == day]
            if corrected and day == "2024-01-01":
                next(r for r in rows if r["source_zone_id"] == "z4")["eur_per_m2"] = (
                    "550"
                )
            release = {
                **source,
                "source_key": "fixture-" + day,
                "reference_dates": [day],
                "rows": rows,
            }
            releases.append(
                normalize_fixture(
                    store, make_archive(Path(temp) / "fixture.zip", release)
                )
            )
    dates = source["reference_dates"]
    evidence = dict(
        evidence_ref="fixture-comparability-v1",
        a=dict(reference_date=dates[0], release_id=releases[0]),
        b=dict(reference_date=dates[1], release_id=releases[1]),
        a_municipality_ids=["00000001", "00000002"],
        b_municipality_ids=["00000001", "00000002"],
        a_land_use_codes=["RES"],
        b_land_use_codes=["RES"],
        a_mapping_version=None,
        b_mapping_version=None,
        status="confirmed",
        reason_codes=[],
        public_summary="Fictional fixture cohorts deliberately comparable; no persistent-zone claim.",
        references=["urn:propmetrics:synthetic:oracle"],
    )
    return store.publish(
        releases,
        compatibility=[evidence] if confirmed else [],
        default_cohorts=[
            dict(reference_date=d, land_use_code="RES", canonical_cohort_id=None)
            for d in dates
        ],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default="data/v2-fixture")
    parser.add_argument("--corrected", action="store_true")
    args = parser.parse_args()
    print(create_fixture(args.root, corrected=args.corrected))
