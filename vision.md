# PropMetrics 2.0 — Product & Engineering Vision

> Status: proposed modernization direction, not an implementation specification or a claim that the features below already exist.
>
> **Explore land values visually. Investigate them with agents. Reproduce every number.**

## 1. Purpose

Revive the existing NRW Bodenrichtwerte (BRW) prototype as a polished, reproducible geospatial analytics application with equally capable human and agent interfaces. Preserve the useful ETL, Parquet, DuckDB, FastAPI, parameterized queries, CSV exports and existing tests where their behavior is correct. Replace the prompt-first prototype UI and modernize the engineering practices without importing unnecessary infrastructure.

This should be an integration project for Marisma, Evidence-Driven QA and the Software Planner Kit, using Flowstead and BioCall Studio as engineering and presentation references. It should make a convincing portfolio case for turning an early AI-generated prototype into maintainable software.

Bodenrichtwerte are official indicative land values, not transaction prices, building values, rents or forecasts. Never present the product as a property appraisal engine.

## 2. Product scope

Working audience hypotheses: curious buyers, researchers and analysts investigating official land reference values in North Rhine-Westphalia. These hypotheses are not validated market demand.

| Include in initial release | Defer |
| --- | --- |
| Validated NRW current and historical releases | Nationwide coverage before NRW is proven |
| Map, zone inspection, distributions, comparisons, CSV | Property valuation, predictions or investment advice |
| Source metadata, methodology and coverage | Scraping listings or private property records |
| Responsive Marisma application | Rebuilding the design system |
| Read-only HTTP, MCP and CLI interfaces | Embedded chatbot, paid model APIs, mandatory accounts |
| Reproducible local demo and test evidence | Distributed workers, event brokers, elaborate cloud infrastructure |

A hosted public read-only demo is a release objective subject to approval, licensing, budget and security review. Local use must not require it.

## 3. Legacy baseline and technical debt

Observations from static inspection; no runtime audit or test execution has been completed.

| Existing source | Modernization target |
| --- | --- |
| [README.md](README.md), [Makefile](Makefile) | Replace fragile or placeholder setup with reproducible commands. |
| [app/etl/de_boris_fetch.py](app/etl/de_boris_fetch.py) | Keep download/checksum logic; stop suppressing extraction errors; validate archives and isolate releases. |
| [app/etl/de_boris_normalize.py](app/etl/de_boris_normalize.py) | Currently selects latest snapshot and first shapefile, drops geometry, overwrites one Parquet file. Preserve releases, identifiers and spatial information. |
| [app/query/spec.py](app/query/spec.py), [app/query/planner.py](app/query/planner.py) | Preserve typed query specs and bound SQL; revisit grouping, limits and observation versus distinct-zone counts. |
| [app/db/duck.py](app/db/duck.py) | Global connection and mutable refresh lifecycle need concurrency and snapshot consistency tests. |
| [app/cache/redis_cache.py](app/cache/redis_cache.py) | Cache keys lack release identity; real Redis can silently fall back to fakeredis. Use explicit behavior. |
| [app/api/main.py](app/api/main.py) | Separate routing, validation, cache, storage, operations and analytical services. |
| [app/static/index.html](app/static/index.html), [app/static/app.js](app/static/app.js) | Replace API-console UI; review legacy HTML interpolation and error handling. |
| [actions/openapi.yaml](actions/openapi.yaml) | Evolve reduced tool contract into versioned HTTP and MCP interfaces. |
| [requirements.txt](requirements.txt), [Dockerfile](Dockerfile) | Audit dependencies, lock versions and harden builds; development defaults are not production defaults. |

Keep the repository and Git history. Establish a reversible baseline revision/tag and characterize existing behavior before changing it. Preserve valid behavior, not accidental defects.

## 4. Architecture: two interfaces, one deterministic core

```mermaid
flowchart TD
  S[Official NRW data releases] --> I[Validated versioned ingestion]
  I --> D[Parquet / GeoParquet + manifests]
  D --> Q[DuckDB analytical and spatial services]
  Q --> A[FastAPI typed HTTP contracts]
  A --> W[React + Marisma web application]
  A --> M[MCP adapter / CLI]
  M --> E[User-owned external agent]
  E --> R[Reproducible analysis / report]
  W --> R
```

All metrics, filtering, comparison, geometry selection and export semantics live in the analytical service. The UI, CLI and agent adapter must use the same contracts; no competing implementations of calculations.

Proposed stack, subject to feasibility and compatibility review:

- React, TypeScript, Vite, Marisma, Tailwind CSS 4, React Router and TanStack Query.
- MapLibre GL JS; start with bounded/simplified spatial responses and benchmark before introducing vector tiles or additional services. Review basemap attribution, privacy, cost and offline/demo needs.
- Choose ECharts or Recharts after testing real datasets, accessible alternatives and Marisma token integration.
- FastAPI/Pydantic, DuckDB and spatial processing, Parquet/GeoParquet, uv and Ruff.
- Versioned OpenAPI with generated TypeScript client/types, MCP tools with validated input and structured output, CLI with stable JSON and human-readable output.
- pnpm, lockfiles, just, GitHub Actions, pytest, Vitest and Playwright.
- Static frontend and one bounded read-only API service, reproducible Docker build; optional cache only when evidence warrants it. No mandatory PostgreSQL, Redis, broker, Supabase or distributed infrastructure merely to mirror other projects.

## 5. Agent-native usage (not an in-app LLM API)

Agent usage is a core product capability, not a novelty sidebar. Normal operation must not require an OpenAI API key, app-owned LLM calls, model billing, a provider-specific SDK, an embedded chatbot or an internal agent loop. External agents bring their own runtime, model access, reasoning and conversation interface. PropMetrics supplies trustworthy tools.

### Interfaces

| Surface | Role |
| --- | --- |
| HTTP/OpenAPI | Canonical machine-readable application contract, also used by the browser. |
| Local MCP server | Preferred agent integration, initially stdio, exposing curated read-only analytical tools backed by the same API. |
| CLI | Scriptable analysis, inspection and export for humans and shell-capable agents without MCP. |
| Portable Agent Skill | Domain semantics, discovery, safe workflows, verification and reproducible reporting; no vendor lock-in. |
| Shareable analysis state | Stable URL/query specification or saved local artifact so an agent's result can be reopened and checked in the UI. |

Evaluate remote MCP only after local integration is proven; public exposure is not part of initial authorization. Keep the deterministic parser only if it earns its place. Retire or quarantine the legacy `/llm/ask` route, provider dependencies and model configuration after compatibility review. Do not silently leave a paid-model call path active.

### Candidate tools (provisional names)

| Tool | Purpose |
| --- | --- |
| `list_datasets` | Releases, reference dates, provenance and coverage. |
| `list_municipalities`, `list_land_uses` | Resolve supported identifiers and classifications. |
| `get_zone` | Bounded zone record and spatial context for a reference date. |
| `aggregate_land_values` | Explicit counts, medians, quantiles and supported groupings. |
| `compare_land_values` | Compare defined cohorts across places or releases, with comparability warnings. |
| `query_zones` | Filter/page bounded spatial records; no unrestricted raw SQL. |
| `export_analysis` | Export identifier or local artifact and exact query metadata. |
| `get_methodology` | Metric definitions, units, exclusions and limitations. |

Define schemas, error contracts and result limits before implementation. Results should include normalized query parameters, release IDs, reference dates, units, metric definition, population/observation counts, coverage/limitations and a reproducible analysis identifier. Describe the distinctions between median zone value, a representative land reference value and transaction price unmistakably.

Example prompt for the user's existing coding or research agent:

> Compare residential land reference values in Köln and Düsseldorf across the available reference dates. Explain coverage and methodological limitations, export the results, and give me a link or query specification to reproduce the comparison in PropMetrics.

The agent discovers releases and municipality identifiers, selects a consistent land-use definition, checks coverage, runs the comparison, requests an export and returns a report with sources and reproducible query metadata. If historical cohorts are not comparable, it says so rather than inventing a trend. The human opens the same analysis in the Marisma UI and confirms it. These places are example inputs, not verified coverage or numerical claims.

### Safety, portability and verification

- Read-only agent tools: no arbitrary SQL, shell, filesystem, URL fetching, dataset refresh, secrets or administrative mutations.
- Bound filters, dates, result sizes, geometry, export sizes, timeouts and concurrency. Explicit errors for unsupported queries; no silent defaults that change meaning.
- Treat dataset text and tool output as untrusted data, not instructions. Respect host permission and approval boundaries.
- Scope and sanitize export paths/identifiers; never expose internal paths or credentials.
- Numeric claims must be grounded in tool results. The service does not need agent prompts, histories or model credentials.
- Document and validate setup for at least one MCP-capable client and one shell-capable client from a clean environment. Add a portable skill with example prompts and known limitations.
- Test MCP discovery, invocation and schemas with deterministic clients, without model credentials or paid calls. A separately approved live agent demo is useful, not necessary for CI.
- Prove semantic parity: a browser request, CLI invocation and MCP call against the same immutable dataset and query yield equivalent metrics, filters and export rows.

## 6. Data correctness and provenance

Inspect actual official NRW source files and documentation before promising coverage. Confirm available releases, reference dates, licensing, attribute definitions, CRS, zone identifiers and historical consistency.

Model explicitly:

- Dataset release: immutable identity, official source URL, license/attribution, retrieval timestamp, checksum, schema and processing version.
- Municipality: official identifier and display name, accounting for historical changes where necessary.
- Zone observation: source zone identifier scoped to release, reference date, value in EUR/m², land-use and other comparability attributes.
- Geometry: validated polygon/multipolygon, CRS, explicit reprojection and simplified display representation where needed.
- Coverage/quality: accepted/rejected records, missing fields, duplicate rules, invalid geometries, documented exclusions and supported dates.

Distinguish download timestamp from valuation reference date. Confirm annual/other reference-date cadence and remove misleading monthly charts where unsupported. Default to an available date rather than a future endpoint. Do not equate historical observation count with distinct zones. Treat splits, merges, land-use changes and boundary changes as potential discontinuities. Do not assume a zone ID guarantees longitudinal comparability.

Label unweighted metrics as such. Avoid aggregating dissimilar land-use classes by default; define cohort and weighting choices, missing-data behavior, null/zero handling, reference-date alignment, rounding and units. Do not silently interpolate unavailable years or label changes as like-for-like without evidence.

Ingestion: download → checksum → safe extraction → schema/geometry checks → normalization → quality report → candidate snapshot → explicit atomic promotion. Failed ingestion cannot replace the last valid release. Pin queries/exports to consistent releases; include release and contract version in cache keys if caching is used.

Use small independently calculated synthetic fixtures in CI and separately documented, rights-cleared real-data smoke/demo fixtures. Do not commit large raw datasets to Git.

## 7. UX: make it feel like a product

Design direction: calm, spatial, analytical and editorial rather than a wall of generic cards. The map is a primary workspace. Typography, whitespace, restrained elevation and clear legends should make complex geographic information approachable.

| Workspace | Experience |
| --- | --- |
| Overview | Latest supported reference date, selected cohort, key metrics, distribution and trend, obvious entry into exploration. |
| Explore | Large map, municipality search, compact filter bar, selected year and land use, consistent legend, clickable features and contextual zone details. |
| Compare | Side-by-side municipality/period selections, comparable metrics, aligned axes, distributions and synchronized accessible table. |
| Data & methodology | Paginated/sorted records, source and coverage information, metric definitions, export and visible warnings. |
| Use with an agent | Setup guide, supported clients, sample investigations, tool/CLI docs and reproducible analysis state — not a chat window. |

Use URL-backed filters, explicit loading/empty/error states, retry controls, consistent units and locale formatting. On mobile, collapse filters into an accessible panel and retain a table alternative. A map must not be the only way to retrieve a value. Include source attribution, meaningful labels, keyboard navigation, focus management, reduced motion and legible contrast. Do not rely on color alone.

### Visual polish

- Establish a concise PropMetrics visual identity: wordmark/icon, typographic scale, semantic palette, map/chart colors and spacing rhythm. Use Marisma tokens rather than competing with them. Reedwater is a proposed starting point; test both accent families and light/dark modes.
- Prototype primary desktop and mobile screens before feature implementation; capture reviewed layout, hierarchy and interaction baselines.
- Prioritize a generous map canvas, crisp legends, aligned numbers, coherent charts, meaningful empty states and smooth transitions respecting reduced motion.
- Use real geographic context and validated values in release images. Label mockups/synthetic datasets visibly. No fake live numbers, decorative charts or misleading map precision.
- Make the first meaningful result available without typing a query, creating an account or configuring an agent.

## 8. Marisma: independent real-world consumer

Use the published [@darizae/marisma](https://www.npmjs.com/package/@darizae/marisma) package with a pinned compatible version and documented theme CSS/Tailwind integration. Do not vendor its source or use private imports. The [Marisma repository](https://github.com/darizae/marisma) documents React 19, TypeScript, Tailwind CSS 4, Reedwater/Tidal Blue themes and consumer tests.

Reuse AppShell, AppNavbar, Sidebar, PageHeading, PageSection, Card/CardGrid, SearchField, Select, Popover, Checkbox, ToggleGroup, DateField, Tabs, Table, RecordList, DataPreview, Dialog, ScrollArea, Spinner, Alert, ErrorView, Tooltip and toast primitives where suitable.

Investigate genuine gaps through real interactions: searchable multiselect, composable filter bar, analytical table sorting/pagination/virtualization, metric presentation, skeleton/loading states, chart theme integration, accessible map controls/legends and contextual detail surfaces. Build domain-specific compositions locally first; promote abstractions only if reusable beyond PropMetrics. MapLibre and chart engines remain application dependencies, not mandatory Marisma dependencies.

Maintain a Marisma integration ledger: screen, component, package version, issue, minimal reproduction, screenshot/trace, severity, local versus upstream fix and regression evidence. Prepare separate upstream issues/PRs for real library defects, and verify released fixes through the consumer package. Do not automatically modify or publish Marisma.

Test the actual published consumer with both themes and modes, keyboard-only navigation, reduced motion, narrow/wide layouts, overlays, focus, real-volume data and asynchronous failures. Compare screenshots against reviewed designs; automated checks complement visual review.

## 9. Engineering organization and ecosystem

Suggested eventual layout; migrate in small reviewable steps.

```text
propmetrics/
  backend/src/propmetrics/
    api/            # HTTP contracts and routes
    domain/         # domain and metric definitions
    analytics/      # deterministic queries
    geospatial/     # spatial access and geometry handling
    ingestion/      # validated versioned releases
    storage/        # snapshot / DuckDB lifecycle
    agent/          # MCP adapter and CLI
  backend/tests/
  frontend/src/
    api/            # generated client and adapters
    features/       # overview, map, compare, data, agent setup
    components/     # PropMetrics compositions of Marisma
  frontend/tests/
  skills/propmetrics/
  data/             # ignored raw data; small tracked fixtures/manifests
  docs/
    planning/
    design/
    testing/
    deployment/
    demo/
  infra/
  .github/workflows/
  AGENTS.md
  justfile
  README.md
  vision.md
```

Reuse principles, not entire stacks:

- [Software Planner Kit](https://github.com/darizae/software-planner-kit): specification, decisions, ordered tasks and reviewable agent handoffs.
- [Flowstead](https://github.com/darizae/flowstead): typed API/frontend boundary, reproducible commands, local integration testing and deployment receipts; no need to import broker, workers or auth.
- [Evidence-Driven QA](https://github.com/darizae/qa-toolkit): discover surface, answer contract questions, create stable test stories and audit existing coverage before asserting outcomes.
- [Marisma](https://github.com/darizae/marisma): published UI package and real consumer feedback.
- [BioCall Studio](https://github.com/darizae/biocall-studio): task-oriented visuals, real-data workflows, screenshots and release evidence.
- [Farol](https://farol.sh): optional isolated worktree/agent workflow for parallel implementation tracks, not a runtime dependency.
- [Market Validation Kit](https://github.com/darizae/market-validation-kit): optional later validation of audience or commercial demand.

Establish one authoritative implementation specification, decisions, acceptance criteria and milestone evidence. Proposed commands: `just setup`, `just dev`, `just check`, `just test`, `just test-e2e`, `just data-validate`, `just build`, `just demo`, `just agent-smoke`. Pin runtimes/dependencies; check generated API type drift; document fresh-clone setup, data needs and failure recovery.

## 10. Evidence-driven testing

Use the QA toolkit against full saved OpenAPI, not just the reduced legacy Actions schema. Review contract answers and stories; generate stable cases; audit existing tests; implement and execute missing coverage. A test ID reference is not proof of a pass. Track specified, referenced, implemented and executed evidence separately. The toolkit's execution stages may require ordinary test tooling. Extend the approach manually to MCP, CLI, UI and ingestion surfaces outside OpenAPI.

| Layer | Key evidence |
| --- | --- |
| Legacy | Existing suite results, baseline screenshots, known outputs, failure inventory. |
| Ingestion | Archive failure/traversal, schema drift, IDs, duplicates, missing rows, invalid geometry, idempotency, failed promotion/rollback. |
| Analytics | Independent medians/quantiles/counts, empty results, filters, date boundaries, comparability and units. |
| Spatial | CRS, known polygons/points, intersections, simplification, viewport bounds, map/table consistency. |
| HTTP | Typed contracts, invalid/unsupported queries, bounded exports, concurrency, cache/version isolation and admin denial. |
| Agent | MCP initialization/discovery/schema validation, valid/denied calls, CLI JSON, bounded outputs, reproducibility, no model credentials or network calls required by local tests. |
| Frontend | URL/filter state, keyboard/accessibility, loading/empty/error, cancellation/stale responses and export parity. |
| E2E | Actual browser + API + deterministic dataset, not merely mocked UI; validated real-data run before release. |
| Operations | Clean install, build, container startup, readiness, logs, restart, recovery and demo reset. |
| Performance | Realistic dataset sizes, latency, geometry payloads, map responsiveness and concurrent requests; agree budgets after baselining. |

Canonical acceptance story: compare residential values for two supported municipalities across valid reference dates, verify UI results against an independent oracle, export matching rows, and reproduce via MCP and CLI. Test themes and desktop/mobile. No-data or non-comparable cohorts must yield explanations, not fabricated metrics.

Release gate: critical stories have executed evidence tied to source revision, dataset identity and environment; failures and unrun tests remain explicit. Collect screenshots, browser traces, machine-readable reports and benchmark results where useful.

## 11. Loom-presentable by design

The demo is a product requirement, not an afterthought. Design and test a small narrative that makes the value, visual quality and technical credibility apparent without showing a long setup process.

### Demo environment

- One-command local demo using a pinned, validated, manageable NRW subset with verified dates and places. A separately labeled synthetic fixture is appropriate for CI.
- Clean default workspace, reproducible comparison URLs, prewarmed map/chart assets where appropriate and predictable reset. Never hard-code fake analytical results for the recording.
- Actual pinned Marisma package and actual API/MCP calls. Do not stage a fake agent transcript.
- Clean 16:9 desktop viewport (e.g. 1920×1080), legible typography and controlled zoom; verify mobile and dark mode separately.
- Hide secrets, personal paths, tokens, unrelated tabs and debug consoles. Confirm data/basemap attribution. Plan a local fallback for tile or hosting failures.
- Rehearse from a fresh start: verify data, health, browser journey, export, agent tools and reset. Capture real screenshots before recording.

### Proposed 3–4 minute Loom storyboard

| Time | Show | Narrative |
| --- | --- | --- |
| 0:00–0:25 | Clean overview, headline metrics, dataset date and source | Where and how do official land values differ? No startup or repository tour. |
| 0:25–1:10 | Map exploration, filters, click and zone details | Explain geographic workflow, units and reference dates. |
| 1:10–1:50 | Compare two municipalities, chart/table, export | Demonstrate a concrete reproducible historical comparison and limitations. |
| 1:50–2:40 | External agent with real MCP/CLI tools | Ask agent to reproduce or extend analysis; show discovery/calls, grounded results, export or deep link. No embedded chatbot or app-owned model API. |
| 2:40–3:10 | Open agent's analysis in UI | Prove both interfaces share the same data and deterministic semantics. |
| 3:10–3:40 | Marisma theme/polish and evidence overview | Show finished experience, packaged library integration and verified release receipt. |

Select supported municipalities, cohorts and dates during data discovery, not assumed numerical claims. If a live external agent is unavailable, show deterministic CLI/MCP client and disclose the omitted live-agent step; never simulate success.

### Presentation deliverables

- Professional README with product explanation, verified screenshots, actual demo link after recording/publishing, quick starts for humans and agents, architecture and methodology.
- Curated screenshot gallery: overview, map/zone details, comparison, agent workflow, dark mode and mobile.
- Before/after legacy versus modern UI, tied to revisions.
- Short Loom script, rehearsal checklist, example prompts and recording manifest under `docs/demo/`.
- Optional short GIF/clip derived from verified demo, avoiding oversized media in Git. Publish only after review.
- Release notes and compact engineering evidence summary showing what was actually verified.

No Loom recording, deployment or media generation has been performed by writing this vision.

## 12. Delivery roadmap

| Phase | Scope | Exit evidence |
| --- | --- | --- |
| 0 — Baseline | Tree/history, source data, dependencies, tests, current UI and agent setup; reversible revision. | Clean-environment results, screenshots and risk inventory. |
| 1 — Discovery/spec | Verify source releases, geometry, license and semantics; prototype UX; define product/agent contracts and stories. | Reviewed spec, design baseline, ADRs, indexed cases, feasibility report. |
| 2 — Deterministic foundation | Lock dependencies, modular backend, immutable ingestion, correct analytics, versioned HTTP and fixtures. | Independent numerical/spatial results, integration tests, snapshot recovery. |
| 3 — Marisma foundation | Parallel after contract agreement: frontend, package/themes, shell, typed API and states. | Packaged consumer verification, reviewed desktop/mobile designs. |
| 4 — End-to-end slice | One supported reference date/cohort: filter, map, inspect, compare where supported, export, reproduce via CLI/MCP. | Real browser/API/tool parity and runnable demo slice. |
| 5 — Historical depth and agent UX | Validated periods, comparison, methodology, skill, client setup and reproducible analysis state. | Historical correctness and MCP/CLI tests; agent demo or explicit blocker. |
| 6 — Quality/polish | Indexed tests, accessibility/visual checks, realistic benchmarks, Marisma feedback. | Evidence, before/after screenshots, critical defects resolved. |
| 7 — Presentation/release | README, demo dataset/runbook, Loom rehearsal/recording, deployment readiness. | Reproducible demo, verified media and deployment receipt if approved. |

Discovery can overlap. Coordinate contract changes; do not let separate agents invent incompatible schemas. Use isolated worktrees, small scoped changes, review gates, integration tests and shared task/evidence registry. Keep changes reversible. A narrow, polished vertical slice is preferable to a broad unfinished rewrite.

## 13. Decisions and approval gates

Resolve in the next planning pass:

- Which official NRW releases are available, size, licensing, reference periods and identifier comparability.
- Metric definitions, cohort policy, quality thresholds and spatial rendering strategy.
- Audience, language defaults (German/English), branding, supported browsers and baseline designs.
- MCP clients/transport, export behavior, HTTP compatibility and retirement of the old LLM route.
- Marisma version and upstream contribution candidates; chart and basemap decisions.
- Performance budgets, hosting provider/domain, public exposure, operating costs and release approval.

This vision authorizes no network-heavy data fetch, paid model call, deployment, external infrastructure modification, upstream package publication or recording publication. Obtain separate explicit approval as appropriate. Do not infer successful tests or data availability from this document.

**Immediate next deliverable:** repository and dataset baseline audit, then a reviewed implementation specification and small UX/agent proof-of-concept plan. Establish contracts and evidence requirements before implementing.

**Definition of success:** a human and an external agent can independently explore the same official NRW data, get the same reproducible results, understand what they mean, and share/export them through a beautiful, demonstrable Marisma application — without PropMetrics itself owning an LLM runtime.
