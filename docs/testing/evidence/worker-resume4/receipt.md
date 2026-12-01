# Resumed worker 4 — independent official source and corrected-snapshot verification

Mission a886cc5c-be09-4802-8b91-ecb86f481d33, stage 4, 2026-12-01 UTC. Baseline 02cd8889073d847f28f6b8a0ab602d7502061fdf; inherited clean revision 74b3a87039a4837acdff59b3bf1425d43b08fc8a; tested audit/test code revision 994c681087cdba2b35226d46c250ca9f1e424fa5. Runtime application and dependency locks unchanged. Contract v1 / metric brw-unweighted-v1. macOS arm64 / Python 3.13.13, existing frozen dependencies (Python lock SHA256 fa1400a9a1fdee745a93be0e4c39f9775bcce0969bb99a960188e7168c734c36). No network acquisition, new dependency, public exposure, upstream push, or source store mutation.

## REAL-01/02, ING-02/03/04 and GEO-01/02: independent official coordinate and coverage audit

Command (offline):

    .venv/bin/python -m scripts.audit_official_geometry --output docs/testing/evidence/worker-resume4/official-coordinate-audit.json

Exit 0 on both runs, final report SHA256 873c95cabcbf558b3a0f56f28e66d1469f38517119a7ba23056368fa404ab710. Active reviewed snapshot s1-a9dc8801c35bacdee4980a452c21031a2fedf7ebb4a2405a2da4aa834cffbe9b. Both original archive hashes verified against manifest; release and artifact hashes verified through Store. Direct UTF-8 DBF read with restricted fields, independent Decimal conversion of BRW, exact source row index and key partition, every accepted scalar record, per-municipality/land-use/date source and accepted coverage group reconciliation, rejection scope/count reconciliation, municipality dictionary scope and names. No ambiguous municipality code silently resolved; all excluded rows accounted for. The audited sample selects evenly spaced accepted record indexes including first and last, reads raw SHP/SHX directly without invoking production normalizer, compares exact undirected edge multisets, independent signed ESRI ring area with relative tolerance 1e-9 (absolute floor 1e-5 m²), independently projects each raw vertex and compares edges rounded to eight geographic decimals, checks original geometry lineage SHA256 and exact stored WGS84 bounds. Valid nonempty original/display polygons required. Both years have 61 distinct sampled municipalities, including Düsseldorf and Köln.

| Reference date | Source | Accepted | Rejected | Source groups | Accepted groups | Accepted municipalities | Ambiguous municipalities | Geometry samples / vertices |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 2023-01-01 | 63,121 | 61,275 | 1,846 | 3,896 | 3,748 | 382 | 14 | 64 / 10,147 |
| 2024-01-01 | 62,833 | 60,767 | 2,066 | 3,918 | 3,751 | 380 | 16 | 64 / 11,271 |

Total 125,954 source records, 122,042 accepted, 3,912 rejected; 128 sampled raw geometries, 150 rings, 21,418 vertices. See [machine report](official-coordinate-audit.json) for exact release IDs, source hashes and sample keys/hashes/bounds. This is a more independent source-coordinate audit than the previous representative-point-in-bounds check: no use of normalizer's geometry conversion, but it shares installed PROJ and GEOS libraries, and is a sample, not all-geometry equality or independent geodetic authority. Rejected geometry reasons are reconciled from the ledger (12 total) rather than reclassified using a second geometry engine. Exact source code semantics remain conservative: no verified historical equivalence or persistent zone linkage. No raw archive or large geometry artifact committed.

New offline synthetic-format regression test `tests_v2/test_nrw.py::test_independent_source_coordinate_audit`: correct two polygons pass; tampered coverage with matching manifest hash fails `accepted_coverage_mismatch`; substituted valid polygon with adjusted lineage and manifest hashes fails `source_edges_mismatch`. Six official-format adapter tests passed, including this test. Synthetic fixture is not official evidence.

## ING-05/06, HTTP-03/07, GEO-03: corrected-real-processing publication, rollback and restart over TCP

Command:

    .venv/bin/python -m scripts.exercise_official_promotion --output docs/testing/evidence/worker-resume4/official-promotion.json

Final exit 0; [machine report](official-promotion.json), SHA256 f95d25096cbe34e0437e9bbb44ef9e7a825038711c6016f2145d0e2aadf34759. Initial harness run failed KeyError on incorrectly named checksum header x-content-sha256, fixed to contractual x-csv-sha256 plus Content-Length validation and reran entire exercise; no runtime product defect inferred from this harness typo.

Isolated temporary same-volume store: copied immutable metadata, hardlinked only immutable Parquet bytes, independent catalog and active pointer. Old reviewed snapshot s1-7c5f307fad4b2c674f2dcba90c920e3b0499d16e84d203007111d343979d8ffb (nrw-shape-2) and current reviewed snapshot (nrw-shape-3) derive from identical pinned raw official archive digests. This is a corrected processing release, not evidence of a publisher issuing corrected raw values. Initial catalog predates new release. Unreviewed and mismatched-review promotion attempts rejected without changing active pointer; initial readiness remains old; new dataset detail 404. Actual Store.publish then writes corrected snapshot/catalog while a live pinned old read sequence overlaps. Six subsequent rollback/reactivation operations all overlap two independent pinned reader spans and check readiness for the selected active snapshot. Six concurrent four-call read sequences (24 requests) verify aggregate, exact CSV header/length/SHA and row, municipality discovery, zone count/page/release, plus pre/post reads, retained cursor and restarted-process verification. Old cursor presented to new snapshot gets typed 400 invalid_cursor; old cursor still valid for original snapshot while retained. Dataset catalog retains both. A fresh owned Uvicorn restart returns corrected active and exact old/new analyses and CSV again. Temporary metadata and processes cleaned; existing official server 127.0.0.1:8000 still reports current reviewed snapshot. Source pointer byte-for-byte unchanged.

Independent Düsseldorf exact code W 2024 count=102, median=960.00 in each snapshot. Analysis identity and export bytes differ because release/snapshot identity is distinct:

| | Old | Corrected |
| --- | --- | --- |
| Aggregate analysis ID | a1-cb18e6d0b48427b65d20431b927234cb87630e4f8b7d2fa06b0acc83985c43f5 | a1-403dbf933208a13ff4fbe0d4a4dc5a381da004ab368015808844990e147b8770 |
| CSV SHA256 | 81164e8c73da75f572e324e43f1219052a797d8435b50720de26fa5d87b08e25 | 7354d9c026cade67fee910bc38c2f33c4c62ebc9e67370f9d4630233d8ee4fce |

Fixture suite independently verifies a changed numerical value during corrected snapshot publication; official exercise deliberately preserves source observations and tests identity isolation. Hardlinks are read-only by convention in this harness, not a separate security sandbox; no artifact writes are performed. No public traffic or unbounded stress. This complements rather than replaces fixture concurrency and previous live HTTP abort/limit tests.

## Regression and handoff

`make check-v2 test-v2 smoke-v2` → 120 passed in 11.57s, zero skipped, two prior dependency deprecation warnings. Ruff check and formatting pass for application, tests and both new scripts; pip check no broken requirements; git diff --check pass. Real fixture smoke: readiness, aggregate, CSV export, OpenAPI, zone query/detail/export all HTTP 200; snapshot s1-f17c91e162f059485cba284c554012fd26e3aacc611f73051d521fb6e0d58b55, median 200.00; CSV SHA c4558c071f625cb458423d2fb7a215862b72602585e2a3e1a6e3dac0c5de9353, zone CSV SHA 7061ebfeb87009b897275af686729b173d649baf5d8b00d50e26f327f0779fe8. No runtime application, package, frontend or OpenAPI changes; prior browser/container/performance receipts remain applicable to unchanged runtime, not a new browser/container run.

Remaining critical work: exhaustive parent/subcase acceptance reconciliation against actual tests and exact executed evidence; UI-03/04 no-snapshot/limit states and mobile accessible filter panel/focus (inspect before fixing, run actual browser/API fixture and official regressions), add genuinely missing cases. High UI-06 manual zoom/keyboard/focus/overlays and before/after demo review; final clean frozen release check after any changes and completion report only when actual definition of done is met. Current audit and promotion exercise close the specific independent real coverage/geometry sampling and corrected-real-processing concurrency gaps. No final release assertion, no new publisher revision, no recorded live model transcript, narrated recording/publication/hosting/upstream actions are optional and unperformed.
