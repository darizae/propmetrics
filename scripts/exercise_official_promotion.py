"""Exercise a corrected official processing release over real loopback HTTP.

Use retained, reviewed official snapshots from the same raw archives. Metadata
is copied into an isolated store; only immutable Parquet bytes are hardlinked.
The original catalog and active pointer are never written.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import csv
from hashlib import sha256
import io
from pathlib import Path
import os
import shutil
import tempfile
import threading
import time

import httpx

from propmetrics.storage import Store, atomic_json, load_json
from scripts.benchmark_v2 import local_server

BASE = "/api/v1"
DAY = "2024-01-01"
OLD = "s1-7c5f307fad4b2c674f2dcba90c920e3b0499d16e84d203007111d343979d8ffb"


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def get(client, path, **params):
    response = client.get(path, params=params)
    response.raise_for_status()
    return response.json()


def post(client, route, payload):
    response = client.post(BASE + route, json=payload)
    response.raise_for_status()
    return response


def check_pinned(client, snapshot):
    sid = snapshot["snapshot_id"]
    rid = next(
        x["release_id"]
        for x in snapshot["identity"]["date_releases"]
        if x["reference_date"] == DAY
    )
    selection = {
        "snapshot_id": sid,
        "reference_dates": [DAY],
        "municipality_ids": ["05111000"],
        "land_use_codes": ["W"],
    }
    spec = dict(selection, group_by=["reference_date"])
    aggregate = post(client, "/aggregate", spec).json()
    require(
        aggregate["snapshot_id"] == sid
        and aggregate["releases"] == [{"reference_date": DAY, "release_id": rid}],
        "aggregate_snapshot_mismatch",
    )
    row = aggregate["rows"][0]
    require(
        row["release_id"] == rid
        and row["metrics"]["median_eur_per_m2"] == "960.00"
        and row["metrics"]["observation_count"] == 102,
        "independent_official_oracle_mismatch",
    )
    export = post(
        client, "/export", {"operation": "aggregate", "spec": spec, "format": "csv"}
    )
    checksum = sha256(export.content).hexdigest()
    require(
        export.headers["x-snapshot-id"] == sid
        and export.headers["x-analysis-id"] == aggregate["analysis_id"]
        and export.headers["x-csv-sha256"] == checksum
        and int(export.headers["content-length"]) == len(export.content),
        "csv_header_or_hash",
    )
    exported = list(csv.DictReader(io.StringIO(export.text)))
    require(
        len(exported) == 1
        and exported[0]["release_id"] == rid
        and exported[0]["median_eur_per_m2"] == "960.00"
        and exported[0]["observation_count"] == "102",
        "csv_row",
    )
    dictionary = get(
        client,
        BASE + "/municipalities",
        snapshot_id=sid,
        reference_date=DAY,
        q="05111000",
    )
    require(
        dictionary["snapshot_id"] == sid
        and dictionary["release_id"] == rid
        and [r["municipality_id"] for r in dictionary["items"]] == ["05111000"],
        "dictionary_snapshot",
    )
    zones = post(client, "/zones/query", dict(selection, page_size=2)).json()
    require(
        zones["snapshot_id"] == sid
        and zones["observation_count"] == 102
        and zones["has_more"]
        and zones["next_cursor"]
        and all(item["record"]["release_id"] == rid for item in zones["items"]),
        "zones_snapshot",
    )
    return {
        "snapshot_id": sid,
        "release_id": rid,
        "analysis_id": aggregate["analysis_id"],
        "csv_sha256": checksum,
        "median": row["metrics"]["median_eur_per_m2"],
        "count": row["metrics"]["observation_count"],
        "zone_analysis_id": zones["analysis_id"],
    }, zones["next_cursor"]


def exercise(source, isolated, old_id):
    original_pointer = (source.root / "active.json").read_bytes()
    old = source.snapshot(old_id)
    new = source.active()
    new_id = new["snapshot_id"]
    require(old_id != new_id, "need_corrected_snapshot")
    # Old generation exists before the new corrected release was promoted.
    old_catalogs = []
    for path in (source.root / "catalogs").glob("g1-*.json"):
        cat = load_json(path)
        if cat["active_snapshot_id"] == old_id and new_id not in cat["snapshots"]:
            old_catalogs.append((path, cat))
    require(len(old_catalogs) == 1, "old_catalog_not_unique")
    catalog_path, old_catalog = old_catalogs[0]
    isolated.root.mkdir()
    (isolated.root / "catalogs").mkdir()
    shutil.copy2(catalog_path, isolated.root / "catalogs" / catalog_path.name)
    atomic_json(isolated.root / "active.json", {"generation": catalog_path.stem})
    for dirname in ("snapshots", "reviews", "releases"):
        (isolated.root / dirname).mkdir()
    all_snapshots = [source.snapshot(sid) for sid in old_catalog["snapshots"]] + [new]
    for snap in all_snapshots:
        sid = snap["snapshot_id"]
        if sid != new_id:
            shutil.copy2(
                source.root / "snapshots" / (sid + ".json"),
                isolated.root / "snapshots" / (sid + ".json"),
            )
        review_hash = snap.get(
            "official_review_sha256", snap["identity"].get("official_review_sha256")
        )
        name = review_hash + ".json"
        shutil.copy2(source.root / "reviews" / name, isolated.root / "reviews" / name)
        for rid in snap["identity"]["release_ids"]:
            dst = isolated.release_path(rid)
            if dst.exists():
                continue
            dst.mkdir()
            for f in source.release_path(rid).iterdir():
                if f.name == "zones.parquet":
                    os.link(f, dst / f.name)
                else:
                    shutil.copy2(f, dst / f.name)
    review = load_json(
        source.root / "reviews" / (new["official_review_sha256"] + ".json")
    )
    release_ids = new["identity"]["release_ids"]
    for snap in (old, new):
        require(snap["identity"]["data_kind"] == "official", "not_official")
    old_hashes = {
        source.release(r)["sources"][0]["archive_sha256"]
        for r in old["identity"]["release_ids"]
    }
    new_hashes = {
        source.release(r)["sources"][0]["archive_sha256"] for r in release_ids
    }
    require(old_hashes == new_hashes, "source_archive_changed")
    require(isolated.active()["snapshot_id"] == old_id, "initial_active")
    failed = []
    for candidate in (None, deepcopy(review)):
        if candidate:
            candidate["releases"][0]["source_scalar_rows_verified"] = 0
        try:
            isolated.publish(
                release_ids,
                official_review=candidate,
                default_cohorts=new["default_cohorts"],
            )
        except ValueError as exc:
            failed.append(str(exc))
        else:
            raise RuntimeError("unreviewed_promotion_succeeded")
        require(
            isolated.active()["snapshot_id"] == old_id,
            "failed_candidate_changed_active",
        )
    with local_server(isolated.root) as (url, ready_sid, _):
        require(ready_sid == old_id, "initial_ready")
        with httpx.Client(base_url=url, timeout=40, trust_env=False) as client:
            pre, old_cursor = check_pinned(client, old)
            before_catalog = get(client, BASE + "/datasets")
            require(
                before_catalog["active_snapshot_id"] == old_id
                and new_id not in [r["snapshot_id"] for r in before_catalog["items"]],
                "new_visible_before_promotion",
            )
            pre_unretained = client.get(BASE + "/datasets/" + new_id)
            require(pre_unretained.status_code == 404, "new_retained_before_promotion")
            # Run old pinned HTTP reads while the actual publish validates and
            # writes immutable review/snapshot/catalog objects and pointer.
            start = threading.Barrier(2)
            events = []

            def read_old_during_publish():
                with httpx.Client(base_url=url, timeout=40, trust_env=False) as c:
                    start.wait(timeout=10)
                    t = time.monotonic()
                    result, _ = check_pinned(c, old)
                    return result, t, time.monotonic()

            with ThreadPoolExecutor(max_workers=2) as pool:
                reading = pool.submit(read_old_during_publish)
                start.wait(timeout=10)
                t0 = time.monotonic()
                promoted = isolated.publish(
                    release_ids,
                    official_review=review,
                    default_cohorts=new["default_cohorts"],
                )
                t1 = time.monotonic()
                result, read_start, read_end = reading.result()
                require(
                    promoted == new_id and result == pre,
                    "promotion_identity_or_old_result",
                )
                require(
                    max(t0, read_start) < min(t1, read_end), "no_publish_read_overlap"
                )
            require(
                get(client, "/health/ready")["snapshot_id"] == new_id,
                "promoted_not_ready",
            )
            new_result, _ = check_pinned(client, new)
            require(
                new_result["analysis_id"] != pre["analysis_id"]
                and new_result["csv_sha256"] != pre["csv_sha256"],
                "snapshot_identity_not_distinct",
            )
            stale = client.post(
                BASE + "/zones/query",
                json={
                    "snapshot_id": new_id,
                    "reference_dates": [DAY],
                    "municipality_ids": ["05111000"],
                    "land_use_codes": ["W"],
                    "page_size": 2,
                    "cursor": old_cursor,
                },
            )
            require(
                stale.status_code == 400
                and stale.json()["error"]["code"] == "invalid_cursor",
                "stale_cursor_rebound",
            )
            # Two independent TCP readers keep explicit old/new IDs. Writer
            # performs actual rollback/re-activation while both readers run.
            barrier = threading.Barrier(3)

            def reader(snap, expected):
                results = []
                with httpx.Client(base_url=url, timeout=40, trust_env=False) as c:
                    barrier.wait(timeout=10)
                    for _ in range(3):
                        t = time.monotonic()
                        observed, _ = check_pinned(c, snap)
                        require(observed == expected, "pinned_read_changed")
                        results.append((t, time.monotonic()))
                return results

            def switch():
                barrier.wait(timeout=10)
                for sid in (old_id, new_id, old_id, new_id, old_id, new_id):
                    begin = time.monotonic()
                    isolated.rollback(sid)
                    require(
                        get(client, "/health/ready")["snapshot_id"] == sid,
                        "rollback_readiness",
                    )
                    events.append((begin, time.monotonic(), sid))

            with ThreadPoolExecutor(max_workers=3) as pool:
                a = pool.submit(reader, old, pre)
                b = pool.submit(reader, new, new_result)
                w = pool.submit(switch)
                w.result()
                spans = a.result() + b.result()
            overlaps = sum(
                any(max(s, a) < min(e, b) for a, b in spans) for s, e, _ in events
            )
            require(overlaps > 0, "no_rollback_read_overlap")
            catalog = get(client, BASE + "/datasets")
            require(
                catalog["active_snapshot_id"] == new_id
                and {old_id, new_id} <= {r["snapshot_id"] for r in catalog["items"]},
                "retained_catalog",
            )
            require(
                get(client, BASE + "/datasets/" + new_id)["snapshot_id"] == new_id,
                "new_detail",
            )
            # Original cursor still pages original pinned snapshot after switches.
            continued = post(
                client,
                "/zones/query",
                {
                    "snapshot_id": old_id,
                    "reference_dates": [DAY],
                    "municipality_ids": ["05111000"],
                    "land_use_codes": ["W"],
                    "page_size": 2,
                    "cursor": old_cursor,
                },
            ).json()
            require(
                continued["snapshot_id"] == old_id and continued["returned_count"] == 2,
                "retained_cursor",
            )
    with local_server(isolated.root) as (url, restarted, _):
        require(restarted == new_id, "restart_active")
        with httpx.Client(base_url=url, timeout=40, trust_env=False) as client:
            require(
                check_pinned(client, new)[0] == new_result
                and check_pinned(client, old)[0] == pre,
                "restart_pinned_results",
            )
    require(
        (source.root / "active.json").read_bytes() == original_pointer,
        "source_pointer_changed",
    )
    return {
        "old": pre,
        "corrected": new_result,
        "archive_sha256": sorted(old_hashes),
        "rejected_promotions": failed,
        "pre_promotion_new_status": pre_unretained.status_code,
        "promotion_overlapped_read": True,
        "rollback_switches": len(events),
        "switches_overlapping_reader_spans": overlaps,
        "concurrent_read_sequences": len(spans),
        "calls_per_read_sequence": 4,
        "stale_cursor_status": stale.status_code,
        "old_cursor_still_valid": True,
        "retained_catalog": True,
        "restart": True,
        "source_pointer_unchanged": True,
        "note": "Corrected processing versions of the same official source archives, not a new official publisher revision. Unchanged independent Düsseldorf W count/median; release IDs, analysis IDs and CSV bytes must differ.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default="data/v2-official")
    parser.add_argument("--old", default=OLD)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    source = Store(args.root)
    # Same volume as source for safe immutable hardlinks.
    with tempfile.TemporaryDirectory(
        dir=source.root.parent, prefix="pm-promotion-"
    ) as tmp:
        result = exercise(source, Store(Path(tmp) / "store"), args.old)
    atomic_json(args.output, result)
    print(
        "verified official promotion, rollback, restart",
        result["corrected"]["snapshot_id"],
    )


if __name__ == "__main__":
    main()
