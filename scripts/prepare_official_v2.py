"""Explicit, reproducible acquisition of the two reviewed source archive hashes."""

import argparse
from pathlib import Path
from propmetrics.acquire_nrw import acquire
from propmetrics.normalize_nrw import normalize
from propmetrics.review_nrw import verify, LIMITS
from propmetrics.storage import Store, atomic_json
from propmetrics.identity import file_digest

ARCHIVES = {
    2023: "74203875731b7d960c71fd9d57823107123953de78b4eafdab2665fb7ebef20c",
    2024: "08ad5aca1bf6d1b98c7d686415acc7da95775f7f837eb482930788555565d42a",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default="data/v2-official")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Require existing pinned raw archives; no network",
    )
    args = parser.parse_args()
    store = Store(args.root)
    ids = []
    for year, sha in ARCHIVES.items():
        raw = store.root / "raw" / (sha + ".zip")
        receipt = store.root / "receipts" / f"nrw-brw-{year}-{sha}.json"
        if not raw.is_file() or not receipt.is_file():
            if args.offline:
                raise SystemExit(
                    "Pinned raw archive/receipt missing; use the explicit online prepare command."
                )
            acquire(store, year, expected_sha256=sha)
        if file_digest(raw) != sha:
            raise SystemExit("Pinned archive checksum mismatch.")
        ids.append(normalize(store, year, sha))
    review = {
        "review_version": "nrw-local-1",
        "policy": "All scalar rows independently verified; ambiguous municipality codes quarantined; no historical equivalence inferred.",
        "thresholds": {"total": "0.05", **{k: str(v) for k, v in LIMITS.items()}},
        "releases": [verify(store, rid) for rid in sorted(ids)],
    }
    sid = store.publish(
        ids,
        official_review=review,
        default_cohorts=[
            {
                "reference_date": x["date"],
                "land_use_code": "W",
                "canonical_cohort_id": None,
            }
            for x in review["releases"]
        ],
    )
    atomic_json(Path(args.root) / "latest-local-review.json", review)
    print(sid)


if __name__ == "__main__":
    main()
