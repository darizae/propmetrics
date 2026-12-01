# Worker 1 — fixture ingestion and catalog foundation

Executed 2026-12-01 UTC; baseline `02cd8889073d847f28f6b8a0ab602d7502061fdf`; reviewed specification commit `90e1fe3`; tested code `3eeb7c7e14b43331cae7e273a68a74d7e913b913` (foundation `778976455f29d6a90afd5939774cd124de4ca55d`). Reviewer: implementation worker 1; independent release review pending. This is partial milestone evidence, not release acceptance. Contract v1 / metric brw-unweighted-v1 targeted but analytics and HTTP not yet implemented.

## Reproduction

- Darwin arm64, Python 3.13.13, DuckDB 1.3.2, PyArrow 20.0.0, Shapely 2.1.1, PyProj 3.7.1, FastAPI 0.115.12; pip 26.1. `requirements-v2.lock` SHA256 `dcd2ee7f2dfff7061711f991c709bfc5a1f065bc0620d35bfac16723248dcdaf`. Full freeze pinned, not a platform-independent hashed lock. No dependency vulnerability audit yet.
- `make setup-v2` documented target; actual equivalent installation in a separate fresh `python3.13 -m venv data/lockcheck-venv` followed by `data/lockcheck-venv/bin/python -m pip install -q -r requirements-v2.lock`, `... -m pip check`, `... -m pytest -q tests_v2`: no broken requirements, 11 passed in 8.24s. Tests use temp directories and no network/model credentials. Initial development venv installed the direct version pins and generated freeze.
- Final `make check-v2`: Ruff checks passed; 7 files formatted. `make test-v2`: **11 passed in 0.65s**, no skips. `git diff --cached --check` passed. No legacy runtime suite was run (legacy dependencies not installed).
- `make fixture-v2`: creates a labeled fictional local store at ignored `data/v2-fixture`; snapshot `s1-f17c91e162f059485cba284c554012fd26e3aacc611f73051d521fb6e0d58b55`. A clean separate store tested corrected snapshot `s1-4f74d7011f29e09fe15af02037f01652b5f47f3fee6e818d119da9a534af4c0a`. No official data acquired or served. Fixture source SHA256 `34467740874a1d743618b5a9eb42d5f91707dcbcf81d9e839488e33391eef6f2`.

| Reference date | Release ID | Archive SHA256 | Parquet SHA256 |
| --- | --- | --- | --- |
| 2023-01-01 | r1-c08dc25c9f83d6223e89e750b405f252e8b4eee36524e9f406a2bf07769f9760 | ec02f74751cd645997f30fb2aea372e9c27602a4c8d1b307ccd425ae7a0f0886 | 079c4d4b3d87c7d6f510da80fedec9b8b81668cd8f77d6c9e773978e69219b75 |
| 2024-01-01 | r1-4f8c697971e9e90d30128933844efad0712c6694334707c1252d6b102d0a3113 | 75c9b73abbe95cd9b452931d4e022be619169507eff9070e5d35956e6d581a3a | e7a96646236c2c70b4572a5a18b05d7b79aa5a42bdf8e751f043581fc88a1c7d |

## Executed subcases (parent register remains open where incomplete)

All rows below implemented and executed, outcome pass on synthetic/none data under the above revision and environment; exact test names in `tests_v2/test_ingestion.py` and no skips. Parent case statuses are partial unless all specified expectations are verified.

| Parent | Test / actual result | Remaining |
| --- | --- | --- |
| BASE-02, OPS-01 | Fresh venv lock install, pip check, 11 fixture tests passed. | Full service, cross-platform lock, CI/schema and clean release reproduction. |
| ING-01 | `test_archive_paths` (4 parameter cases), `test_archive_symlink_duplicate_bomb_and_sidecars`, checksum mismatch in `test_reject_ledger_and_failed_promotion` rejected. | HTTP streamed acquisition/retries, actual official layer extraction, additional member-size/collision cases. |
| ING-02, ING-03 | `test_fixture_exact_rows_and_geometry` independently asserted six exact RES rows and date/ID preservation; `test_reject_ledger_and_failed_promotion` asserted 17 source = 8 accepted + 9 rejected with exact reason counts, invalid date/value/geometry/unknown IDs, exact duplicate, conflicting key, missing CRS; `test_official_gate_and_missing_fields` rejects missing columns. | Official locale schema/precision, more geometry and dictionary edge cases, large input/diagnostics. |
| ING-04, ING-05 | Idempotent fixture, corrected snapshot changes identity; `test_corrected_retained_rollback_concurrent_read` checks 24 independent DuckDB reads against old/new snapshot values and rollback/restart plus corrupt artifact detection; `test_catalog_pointer_corruption_fails_closed` fails closed; rejected candidate cannot become active. | HTTP request/lease integration; failure/rollback audit receipts, stronger idempotent logical content replay and bounded metadata checks. |
| ING-06 | Explicit official gate test rejects non-synthetic source; no official data downloaded, default fixture only. | Actual rights and authoritative mapping, source verification and promotion thresholds. |
| GEO-01 | `test_crs_control` checks independent UTM 32N equator/central meridian control, exact original geometry, `test_fixture_exact_rows_and_geometry` checks touching and nonintersecting bbox. | Actual zone API spatial contract, more invalid/multipolygon controls. |
| HTTP-07 | Storage-level concurrent read and promotion test passed. | Full HTTP envelope, export and dictionary consistency across concurrent requests. |

All other register cases unrun. No claim that any full milestone/gate has passed.

## Decisions and next work

Current mission expressly authorized G0/G1 implementation, project-local setup and official public discovery/retrieval subject to rights/resources. Chose existing Python 3.13 over unavailable 3.11, top-level `propmetrics/` and `tests_v2/` to keep legacy sources intact, Shapely/PyProj for validated geometry (no spatial extension download at query time), PyArrow GeoParquet decimal(26,8), DuckDB private connections, fcntl lock/atomic local filesystem catalog. Local branch `propmetrics-2-revamp` preserves the previously detached baseline and reviewed untracked docs. No upstream or infrastructure changes.

Immediate next task: implement strict request DTOs, snapshot-bound selection/cohort validation and exact decimal analytics aggregate/histogram/compare using bound DuckDB queries, canonical identity vector and independent oracle tests. Then build v1 API/discovery/errors/export/readiness and resource limits; do not make legacy app the default. Start official source research independently and verify actual authoritative source rights/IDs/dates/CRS/precision/quality thresholds before normalizing/promoting official data. Fixture-only adapter is explicitly gated and cannot accept official sources. Further work needed: metadata validation for compatibility/default mappings and per-date dictionaries, safe streaming official acquisition/retries, real data normalization and source receipts, bounded geometry vertex/source row limits, rejection diagnostics on failed structural candidates, performance review of per-request file hashing, official promotion review, security/dependency checks, full API, spatial/agent/CLI/frontend/Marisma, E2E, demo and release evidence. No final report or final checkpoint until all critical required evidence is available.
