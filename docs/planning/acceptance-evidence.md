# PropMetrics 2.0 — acceptance and evidence register

Companion to [implementation specification](implementation-spec.md) and [v1 wire contract](api-contract.md), baseline `02cd8889073d847f28f6b8a0ab602d7502061fdf`. All case IDs below are **specified only**, not implemented or executed by this planning mission. Existing legacy tests are potential reuse, not passing evidence. Prior audits reported missing pytest/dependencies/data and no completed runtime suite. No official NRW data has been acquired or validated. Test commands below are proposed future commands.

## 1. Independent fixture definition and oracle

Design fixture sources as small tracked text/GeoJSON + expected results, materialize into isolated temporary Parquet/GeoParquet via the actual ingestion path; use separate independently written expected JSON/CSV or stdlib Decimal arithmetic, never derive expected values using the production SQL or API. Commit text fixture definitions and hash manifest, not large raw files. If ZIP/shapefile reader requires binary fixtures, generate small deterministic archives locally with approved tools and record hashes. Fixture is deliberately fictional; IDs/codes/names are not actual official NRW attributes. Select a documented test-only source mapping and CRS, not assumed real-source columns.

| Release label | Reference date | Municipality | Zone source ID | Use | EUR/m² |
| --- | --- | --- | --- | --- | ---: |
| r23 | 2023-01-01 | A | z1 | RES | 100 |
| r23 | 2023-01-01 | A | z2 | RES | 300 |
| r23 | 2023-01-01 | B | z3 | RES | 400 |
| r24 | 2024-01-01 | A | z1 | RES | 150 |
| r24 | 2024-01-01 | A | z4 | RES | 450 |
| r24 | 2024-01-01 | B | z3 | RES | 500 |
| r23 | 2023-01-01 | A | z5 | COM | 1000 |
| r24 | 2024-01-01 | A | z5 | COM | 1100 |

A and B are display aliases for synthetic string municipality IDs `00000001` and `00000002`; additional dictionary municipality C (ID `00000003`) has no accepted RES records and tests valid empty selection. RES/COM are synthetic taxonomy entries. Labels r23/r24 are explanatory aliases; actual generated release IDs/snapshot hash follow spec. Keep a clean candidate with zero rejects and a separate adverse candidate with invalid rows; never use rejected rows to compute expected eligible counts. Synthetic fixture explicitly defines comparability evidence for RES A/B between dates in one snapshot, and separate variant marks it unknown/non-comparable; repeated z1/z3 does not prove equivalence.

Expected residential groups (exact decimal strings in implementation response, numeric notation here for readability):

| Date | Municipality | Count | Min | P25 | Median | P75 | Max |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2023-01-01 | A | 2 | 100 | 150 | 200 | 250 | 300 |
| 2023-01-01 | B | 1 | 400 | 400 | 400 | 400 | 400 |
| 2024-01-01 | A | 2 | 150 | 225 | 300 | 375 | 450 |
| 2024-01-01 | B | 1 | 500 | 500 | 500 | 500 | 500 |

A+B RES per date: r23 sorted 100,300,400 → count 3, min 100, p25 200, median 300, p75 350, max 400; r24 150,450,500 → count 3, min 150, p25 300, median 450, p75 475, max 500. Both dates return two rows, total six observations, not a pooled median or distinct-zone count. A across dates would have four observations, median 225 if incorrectly pooled (must not be returned). COM stays separate. C/RES single date: count 0, all numeric metrics null; date-only multi-date selection yields one zero row per date; municipality-grouped selection returns no rows and empty_dates. A r23→r24 confirmed comparison delta 100, 50%; B delta 100, 25%. Unknown/non-comparable or empty side has null delta and specific warning. A r24 histogram with edges [100,150,300,450] gives bins 0,1,1, underflow 0, overflow 0 (150 belongs to second bin, 450 last inclusive); edges [200,400] give bin 0, underflow 1, overflow 1. Additional independent precision fixture uses values 100.005 and 100.015 (median 100.010→100.01 half-even, min→100.00 and max→100.02); only synthetic mapping declares three source decimals.

Spatial oracle: synthetic WGS84 squares near (7,51) for geometry tests, not actual zones. r23 z1 polygon [7.000,51.000]–[7.010,51.010]; z2 [7.020,51.000]–[7.030,51.010]; z3 [7.040,51.000]–[7.050,51.010]. Close rings, use x=lon/y=lat; r24 z1 same square, z4 split/changed polygon [7.025,51.000]–[7.035,51.010], z3 same square; COM features outside target bbox. Viewport [7.001,51.001,7.009,51.009] matches z1 only for A/RES/date; bbox [7.010,51.002,7.015,51.008] touching z1 boundary also matches (intersects inclusive). Outside bbox returns zero. Point in polygon (7.005,51.005) true; outside (7.015,51.005) false. Include known CRS transform control from an independently trusted reference, tolerance defined in POC before test implementation; do not generate expected coordinates with the same production transformation. Verify original geometry drives selection even if display simplifies. Add multipolygon, invalid/self-intersecting ring, missing CRS, wrong axes, oversized geometry and nonfinite coordinates candidates. Corrected r24 candidate changes z4 value to 550 (A median 350, count 2) and source hash, retains prior snapshot r24 median 300. For stale-cursor, promotion and concurrency tests, keep both snapshots accessible.

Adverse ingestion rows separately test invalid date, missing/zero/negative/nonfinite value, unknown code, missing municipality, missing/invalid geometry, exact duplicate vs conflicting same key, locale decimal and dates. Build expected reject counts per candidate input; assert source=accepted+rejected and reason ledger. If multiple issues per row, deterministic primary reason and secondary diagnostics, count each rejected row once. Include archive traversal, absolute path, symlink, ambiguous layers, expansion bounds, missing sidecars, checksum mismatch, retry exhaustion, same-day distinct archives and idempotent retry. Include multi-date release and same release selected twice in compare: release-wide coverage emitted once, no inflated totals. Fixture cases never require official archives or network.

## 2. Stable case index

Priority C = critical gate case, H = high; all initially specified. M indicates earliest target milestone (see spec). Each table row defines an acceptance story; split into stable suffixed subcases as QA toolkit creates implementation cases, retain parent IDs. A failure is not evidence of success; critical failures/skips/unrun block corresponding gate.

| ID | Priority / M | Surface and expected outcome |
| --- | --- | --- |
| BASE-01 | H / M0 | Pinned baseline and clean isolated env; legacy dependency/test collection and behavior inventory recorded, old UI screenshots only if actually rendered; blockers logged. |
| BASE-02 | C / M2 | Fresh-clone frozen locks and explicit test dependencies; fixture runtime works without real data or model credentials after setup; no silent skip. |
| ING-01 | C / M2 | Synthetic archive receipt hash, unique raw identities, bounds, retries and checksum verification; traversal/absolute/symlink/duplicate/bomb/missing sidecars/ambiguous layer rejected before unsafe extraction. |
| ING-02 | C / M2 | Known source mapping dates/decimal precision/IDs; invalid date or value cannot crash/broaden; preserve leading zero codes, geometry, lineage; quality counts reconcile. |
| ING-03 | C / M2 | Candidate duplicate policy, missing required field/CRS and conflicting ID fail closed; row rejects ledger and scoped coverage; no silent drop or unapproved repairs. |
| ING-04 | C / M2 | Identical archive/config is idempotent, same day/different archive distinct ID, manifest/data hashes immutable; corrupted artifact not served. |
| ING-05 | C / M2 | Failed candidate leaves active snapshot and readiness unchanged, explicit promotion then rollback; restart honors pointer and rejects corrupted pointer. |
| ING-06 | C / M2 | Real rights/source mapping/thresholds approval prerequisite; default commands never fetch official data or promote unreviewed candidate. |
| ANA-01 | C / M2 | Oracle group rows/count/median/min/max/p25/p75 match §1, even and odd populations, exact decimal rounding, no longitudinal zone count or time pooling. |
| ANA-02 | C / M2 | Empty C count=0/null metrics; zero/negative/nonfinite never enter accepted population; distinguish invalid identifier from valid empty selection. |
| ANA-03 | C / M2 | Multiple dates separate; date/municipality/use grouping deterministic; COM excluded unless explicit grouping; no month/unsupported metric or silent range expansion. |
| ANA-04 | C / M2 | Histogram boundary rules, under/overflow and count reconciliation; invalid/nonascending/too many edges rejected; no client bin count arithmetic. |
| ANA-05 | C / M2 | Compare same/different cohorts, confirmed delta, unknown/non-comparable or empty gives null delta + reasons; no longitudinal identity assumption. |
| ANA-06 | C / M2 | Analysis ID deterministic across permutations of set inputs and clients; changed metric/version/snapshot/operation/spec produces different ID; ordered A/B and edges not normalized away; verify wire-contract canonical digest, bbox/sort retained and page/geometry excluded. |
| HTTP-01 | C / M2 | Full saved OpenAPI includes every route, strict request/response/error schema and examples; generated TS drift check; no reduced Actions schema used as canonical. |
| HTTP-02 | C / M2 | Invalid JSON, extra keys, empty/duplicate filters, unknown IDs/date/enum, invalid numeric type, oversized inputs; typed status and error code, no broadening. |
| HTTP-03 | C / M2 | Discovery and metadata bound to exact snapshot; readiness fails when no verified active snapshot, no stale metadata; liveness separate; retired/unknown snapshot explicit error. |
| HTTP-04 | C / M2 | Bound SQL with injection-like ID/search text; no arbitrary SQL/URL/path/admin/LLM/parser endpoints on default service; sanitized errors, no credentials. |
| HTTP-05 | C / M2 | CSV equality after defined text escaping, stable order/columns/decimal strings, headers, SHA256 and exact query artifact; header-only only for zero output rows, zero population date-only yields explicit null-metric row; comparison/histogram parity. |
| HTTP-06 | C / M2 | Oversize export fails before sending, body/result/deadline/concurrency/rate limits cover all analytical routes including export, canceled spool cleanup; no silent partial CSV. |
| HTTP-07 | C / M2 | Concurrent reads and promotion/rollback: each response old or new snapshot only, no mixed count/rows/vocab/export, independent connections; cache disabled or keys version-isolated. |
| GEO-01 | C / M4 | Known polygon/point/intersections from §1, transform control, valid geometry and axis order; include touching boundary; rejects missing/invalid CRS. |
| GEO-02 | C / M4 | Map/query/table/detail stable zone keys and value; original geometry inclusion unaffected by simplification; geometry size/vertex limits and explicit unavailable/truncated state. |
| GEO-03 | C / M4 | Bbox finite/ordered/bounded, invalid/huge extent explicit error; cursor binds query/sort/snapshot/page size/geometry, payload-limited pages progress with explicit geometry_incomplete; no duplicate/missing pages, corrected snapshot cursor cannot silently rebind. |
| AGT-01 | C / M4 | Deterministic stdio initialize/list/call and strict schema/output; stdout protocol only, same results/errors as HTTP, unknown tool/extra keys denied. |
| AGT-02 | C / M4 | CLI JSON/stdout/stderr/exit codes, valid and denied calls, exact same aggregate/compare rows/metadata as HTTP; no model/network beyond local API. |
| AGT-03 | C / M4 | Export tool small result with query artifact; large result typed limit and CLI recipe; no tool filesystem path, CLI explicit output/overwrite and partial-publication failure policy; CSV checksum and parity; artifact from pinned envelope/manifest. |
| AGT-04 | C / M4 | Same snapshot/spec/ID from browser, CLI and MCP; share/import reopen exact analysis; changed/retired snapshot/version error not silent replacement. |
| AGT-05 | H / M5 | Clean host setup for ≥1 MCP client and shell-capable client, portable skill examples use discovered IDs, sources and limitations; no fabricated live transcript. |
| UI-01 | C / M3 | Actual published Marisma pinned consumer, both themes/light-dark; generated client uses canonical types, no independent metric code. |
| UI-02 | C / M4 | First meaningful fixture result without prompt/account; URL committed filters and back/forward restore; async cancellation/late response cannot overwrite newer selection. |
| UI-03 | C / M4 | Loading/empty/error/retry/invalid URL/no snapshot/limit states distinct; export only exact committed successful analysis; source text escaped. |
| UI-04 | C / M4 | Explore map and table alternative with filter/zone/legend/units and bounded viewport; keyboard retrieval no map dependency; mobile filter panel/focus. |
| UI-05 | C / M5 | Compare aligned scale/bin counts and accessible table; actual metrics/coverage and unknown/non-comparable warnings; no misleading trend; overview separate dates. |
| UI-06 | H / M6 | Reviewed screenshot baselines desktop/mobile, both accent families/modes, zoom/keyboard/focus/contrast/reduced motion/overlays, manual accessibility plus automation; ledger with real issue evidence. |
| E2E-01 | C / M4 | Real local browser+API+synthetic dataset, filter/map/inspect/export/reopen and independent oracle, MCP/CLI parity; no mock-only pass. |
| E2E-02 | C / M5 | Two-date residential compare A/B, oracle/CSV and same agent result; no-data/noncomparable variants visible; no real claims from synthetic. |
| REAL-01 | C / M1b | Approved official source receipts (license/attribution, download/reference dates, SHA/size, schema/IDs/CRS/precision, coverage/quality/thresholds), separate approved acquisition/normalization; explicitly blocked/unrun until available. |
| REAL-02 | C / M5 | Approved real release(s) ≥2 supported distinct dates; independently sample official rows/geometry/value and reconcile quality counts, document historical comparability/limits; never infer matched zones. |
| REAL-03 | C / M5 | Approved real browser/API/CLI/MCP parity, real comparison/export/reopen and metadata, actual supported municipality/cohort/date choices; release blocker if unrun. |
| OPS-01 | C / M2 | Clean setup/check/test commands; deterministic local fixture/reset, no real data/model/network at test runtime; full schema artifact + lock evidence. |
| OPS-02 | C / M6 | Nonroot container/static build, read-only data, loopback default, readiness/restart/recovery and bounded logs; no secrets/paths; approved dependencies and security review. |
| OPS-03 | C / M6 | Realistic dataset benchmark with size, hardware, concurrent requests, cold/warm p95, payload sizes and map responsiveness; compare to approved budgets, record failures and revised budget rationale. |
| OPS-04 | C / M6 | Abuse limits, cancellation, bounded state/disk, injection/XSS/CSV formula cases, no wildcard public CORS, no outbound model access, no API mutation; dependency/container review. |
| DEMO-01 | C / M7 | One-command validated local demo, fresh restart/reset, pinned real subset+license/attribution, prewarmed/fallback assets, actual workflow and evidence receipt; synthetic labeled and not official release proof. |
| DEMO-02 | H / M7 | Rehearsed 16:9 story, screenshot gallery, real before/after, README/skill/setup/runbook, Loom script/manifest; live agent optional with disclosed fallback; recording/publishing only if separately approved. |
| REL-01 | C / M7 | Review critical executed evidence tied to revision/snapshot/env; unresolved critical or unavailable real data blocks official release; external deployment/hosting/budget/security separately approved. |

## 3. Legacy coverage audit seeds

Static pointers for future audit (do not mark implemented/executed until inspect and rerun):
- `tests/test_api_day2.py`, `tests/test_cache_and_health.py`: candidate HTTP/health/cache characterization; update expected envelope and snapshot isolation; not proof of v1.
- `tests/test_admin_refresh.py`: legacy refresh behavior characterization, replace with operator promotion/rollback and public denial.
- `tests/test_coercions_and_metrics.py`, `tests/test_golden_dataset.py`: useful intent (coercion/median/golden) but prior workers found real-file dependency; fixture and independent oracle required.
- `tests/test_intent_parse.py`, `tests/test_llm_front.py`: quarantine legacy behavior; new tests assert default surface not accessible, no model SDK/key/network. Prior findings on parser fallback and cache collision are risk evidence, not v1 tests.
- `tests/conftest.py`: skip-if-missing legacy Parquet; replace for v1 fixture suite. `scripts/acceptance.py`, `scripts/export_openapi.py`, `scripts/make_demo_parquet.py`: evaluate reusable scripts; full OpenAPI, no mismatched demo path or future date defaults.

## 4. Evidence receipt template

For every case/subcase record: case_id; parent ID; spec revision + code revision; contract_version/metric_version; data kind (synthetic/real/none), snapshot/release/fixture and artifact hashes; environment OS/architecture/runtime/browser versions, dependency lock hashes; command and configuration (sanitized); timestamp UTC; expected and observed result; state (specified/referenced/implemented/executed as separate fields); outcome (pass/fail/unrun/blocked); artifact relative path and checksum; defect/ref and next step; reviewer. If an execution is skipped, outcome unrun with reason; never pass. No secrets or personal local paths in public receipts.

Proposed repo structure: `docs/testing/cases/` contract questions/stories/generated cases and coverage mapping; `docs/testing/evidence/<revision>/<run-id>/` sanitized manifest/reports/links, screenshots/traces and benchmark receipt (large artifacts ignored or approved storage). Save full OpenAPI and generated client diff check. Use QA toolkit discovery/answers/review before cases, inspect test references separately from execution. Manual tests include reviewer observations and exact viewport/theme/fixture; automated tests include actual command and report. Any changed contract, fixture, dependency or code invalidates affected older acceptance evidence until rerun.

Gate mapping: M2/G3a requires critical ING/ANA/HTTP/BASE-02/OPS-01 synthetic evidence; M3/G3b requires UI-01 and reviewed design; M4/G3c adds GEO/AGT/UI/E2E-01; M5/G4 adds REAL and historical E2E/agent setup; M6/G5 requires critical UI/accessibility/security/OPS and budget evidence; M7 requires DEMO/REL. Real source evidence cannot be substituted by synthetic cases; if unavailable explicitly record blocked and label fixture-only demo. High-priority deviations reviewed; no critical failure or unrun silently waived. Release receipt lists every deferred case, approved decision, reviewer and evidence. No tests were run for this register.

## 5. Execution update — 2026-12-01

Sections 1–4 above preserve the planning-time state, not the current runtime status. Workers 1–4 implemented and executed the v2 service, spatial API, official 2023/2024 data pipeline, Marisma UI, MCP and CLI adapters and local demo. The [Worker 4 receipt](../testing/evidence/worker4/receipt.md) records exact execution results, prior revisions, hashes, browser/audit/benchmark and agent receipts, and outstanding acceptance subcases. A passing subset is not a final release gate; do not infer completion of unrun cases.

Resumed workers 1–2: [browser accessibility, parity and container receipt](../testing/evidence/worker-resume1/receipt.md) and [live HTTP resource lifetime/official performance receipt](../testing/evidence/worker-resume2/receipt.md). HTTP-06 live cancellation, spool cleanup, bounded body/result/concurrency/rate/deadline and slow-reader evidence now executed; OPS-03 process-fresh official latency and overload measurements pass the recorded backend targets, with OS cache and rendering limitations explicit. Full critical-subcase reconciliation, manual visual/keyboard/zoom review, bundle optimization and final current-image release verification remain open.

Resumed worker 3: [feature-split, browser, local demo and current container receipt](../testing/evidence/worker-resume3/receipt.md). OPS-03 initial JS reduced ~78.3%, optional map/chart failure leaves analytical tables usable; actual browser demand-loading and fallback regressions, narrow navbar correction, fixture and official E2E, new actual SDK/CLI/HTTP parity and 16:9 technical demo/reset, current-image nonroot/read-only/restart smoke all executed. Map frame cadence is not GPU FPS, large deferred map chunk remains, narrated/manual review and independent official geometry/coverage, isolated corrected-real promotion and final critical case reconciliation remain open; see receipt for exact evidence and limitations.

Resumed worker 4: [independent official source-coordinate and promotion receipt](../testing/evidence/worker-resume4/receipt.md). REAL-02 now includes complete accepted DBF scalar/coverage/dictionary reconciliation and 128 direct raw SHP geometry samples (21,418 vertices), with original edge and lineage checks, projected edges, area and bounds. ING-05/HTTP-07/GEO-03 corrected official processing release (same raw hashes) published in an isolated store under live pinned HTTP reads, six concurrent rollback/reactivation switches, exact CSV/analysis/dictionary/zones, stale cursor rejection and restart; original official store unchanged. Offline fixture regression detects changed coverage/geometry despite consistent manifest hashes. 120 backend tests pass, zero skipped. Full critical-subcase mapping and remaining UI/mobile/manual review remain unfinished; no completion claim.
