# Local demonstration and recovery

Run make install once. For the fictional fixture, make serve. For reviewed official archives, make official-prepare-v2 explicitly, then make demo-official-v2. Neither serving command performs remote acquisition. Open the loopback browser URL. Stop with Ctrl-C. Re-run the same command to restart; retained snapshots and their immutable IDs persist. The fixture target resets to the original fictional oracle. Offline official rebuild: .venv/bin/python -m scripts.prepare_official_v2 --offline. Do not delete the store to fix a readiness error; investigate manifest/hash integrity, then use operator-only Store.rollback (see storage.py) for an already reviewed retained snapshot.

## Rehearsal script (3–4 min; no recording or publication performed)

1. Overview: distinguish land reference values from transaction prices, select Düsseldorf, exact code W, 2023-01-01. Verified median EUR 1,200/m² across 101 accepted observations.
2. Explore: use a bounded viewport in Düsseldorf, inspect a zone using either polygon or table row, inspect date and release identity. The offline map has no third-party tile request. A geometry status is not a value status.
3. Compare: select Düsseldorf W in 2023 versus 2024. The verified medians are 1,200 and 960 EUR/m² (101 and 102 observations). Historical comparability is unknown; no delta is displayed. Inspect exact histogram counts and export CSV + artifact.
4. Agent: run .venv/bin/python -m scripts.agent_smoke_v2 --output /tmp/propmetrics-agent-evidence.json against the official service. This is a deterministic actual MCP SDK + CLI + HTTP check, not a model transcript. Reopen the downloaded analysis artifact in Agent; analysis identity must match. Switch themes and narrow the viewport.

## Docker (local only)

Build: docker build -f Dockerfile.v2 -t propmetrics-v2-local .

Create a separate read-only serving copy of the validated store that is readable by UID 10001 (copy active.json, catalogs, snapshots, releases and, for official, reviews; do not copy credentials or raw archives). Do not alter source permissions. Then:

    docker run --rm --read-only --tmpfs /tmp:rw,noexec,nosuid,size=128m --cap-drop ALL --security-opt no-new-privileges -p 127.0.0.1:8000:8000 -v "$PWD/data/serving-copy:/data:ro" propmetrics-v2-local

The image is non-root and serves the built UI. Readiness verifies the selected store. To repeat the automated fixture container smoke (use a separately prepared fixture serving copy, not the official store):

    .venv/bin/python -m scripts.container_smoke_v2 --image propmetrics-v2-local --store data/serving-copy --output /tmp/propmetrics-container-smoke.json

The smoke asserts the pinned fixture snapshot, exact aggregate, read-only root and data mount, non-root UID, dropped capabilities, no-new-privileges, loopback-only publication, CSP, retired-route denial and exact result after restart; it removes its own container. Docker can reassign an ephemeral host port on restart, so both bindings are checked. The latest executed receipt is [container-smoke.json](../testing/evidence/worker-resume3/container-smoke.json). This is not a hardened public deployment assessment.

## Screenshots

Gallery captures from actual official-data browser E2E: overview, explore, compare, dark Tidal Blue, narrow mobile and Agent. Screenshots are from Chromium automated workflows, not hand-designed mockups. Capture size 1440×1000 desktop, 360×800 mobile viewport (full-page images). For the reproducible 16:9 technical walkthrough against a running reviewed official local service:

    cd frontend
    PM_BROWSER_URL=http://127.0.0.1:8000 PM_DEMO_OUTPUT=test-results/demo-16x9 node tests/rehearse-demo.mjs

This verifies the exact pinned official snapshot, opens the overview and bounded map, retrieves zone detail with Enter, exports the comparison CSV and artifact, independently runs the real SDK/CLI/HTTP parity smoke, reopens the exact artifact, switches themes, checks narrow layout, and resets in a fresh browser context. It writes viewport screenshots, hashes, measured step durations and agent results; it does not record narration or publish media. The [executed gallery and manifest](gallery-16x9/manifest.json) are separate from the earlier full-page gallery. Comprehensive manual visual/accessibility sign-off (including actual assistive technology and browser zoom) remains open. No Loom was published. Legacy screenshots in artifacts/shots are historical assets, not newly executed before-state evidence.

## Local performance and abuse checks

Against an already prepared official store, run:

    .venv/bin/python -m scripts.benchmark_v2 --local-root data/v2-official --rounds 10 --output /tmp/propmetrics-benchmark.json

This starts and stops its own ephemeral loopback Uvicorn process per analytical operation and mixed overload probe; it does not restart an existing demo or clear OS caches. It measures first analytical request after readiness, 40 warm requests per operation (four concurrently), payload sizes, typed overload and recovery. Default budgets are 1s aggregate/compare and 2s bounded zone p95. See the [executed worker 2 receipt](../testing/evidence/worker-resume2/receipt.md). The separate loopback fixture regression suite tests actual disconnect, spool closure, upload/transport deadline and backpressure; run .venv/bin/python -m pytest -q tests_v2/test_live_limits.py. A CSV transfer interrupted after headers is incomplete: discard it unless expected length and SHA-256 both verify.

## Offline official release verification and rollback rehearsal

For the existing pinned raw archives and current reviewed releases:

    .venv/bin/python -m scripts.audit_official_geometry --output /tmp/propmetrics-coordinate-audit.json

The additional audit verifies every accepted scalar observation, all coverage groups and names directly against raw DBF, and deterministic samples of original and projected SHP vertices without invoking the normalizer. It never publishes or downloads. On a store retaining the reviewed shape-2 predecessor as well as the current shape-3 release:

    .venv/bin/python -m scripts.exercise_official_promotion --output /tmp/propmetrics-promotion.json

This creates a temporary isolated catalog with copied metadata and hardlinks of immutable Parquet only, rejects invalid promotion, publishes the reviewed corrected processing release and checks old/new pinned TCP reads through concurrent rollback and restart. It needs the retained historical catalog (not just a fresh single-snapshot store) and does not mutate the actual active store. See [executed worker 4 receipt](../testing/evidence/worker-resume4/receipt.md).
