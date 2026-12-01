# PropMetrics 2.0

Local, deterministic land-reference analytics for North Rhine-Westphalia (NRW). A published Marisma React workspace, read-only HTTP API, CLI and stdio MCP server use the same validated immutable snapshots and metric contract. Bodenrichtwerte are **land reference values (EUR/m²), not transaction or house prices**.

## Run locally

Prerequisites: Python 3.13, Node.js 22+ (npm), Make and a POSIX shell. No model account, API key, Redis, public hosting or paid service is required. All serving commands bind loopback. `make install` downloads pinned dependencies; runtime and synthetic tests need no external network.

```sh
make install
make serve
# Open http://127.0.0.1:8000
```

This is the explicitly fictional synthetic demo, never a claim about real NRW. For the verified 2023/2024 official releases:

```sh
make official-prepare-v2  # explicit download of ~436 MB of pinned official ZIPs, normalize, independently verify, promote
make demo-official-v2    # use existing local store; never downloads automatically
```

To rebuild/review already acquired official archives without network: `.venv/bin/python -m scripts.prepare_official_v2 --offline`. Changed upstream bytes fail closed rather than replacing a pinned release. Allow several GB of temporary/local storage. See [source review](docs/sources/nrw-source-review.md), [receipts](docs/sources/receipts), [independent review](docs/sources/nrw-review.json) and [manifests](docs/sources/manifests).

## Workspaces

- Overview: explicit date, municipality and land-use selectors; accepted observations, median, quartiles, min/max; reference dates remain separate.
- Explore: bounded offline vector map, exact intersection, stable paginated accessible table, zone detail and geometry status. MapLibre renders source geometries without external tiles or geocoders.
- Compare: two explicit cohorts, aligned histogram bins and exact metrics, visible comparability limitations. Deltas require confirmed evidence; official temporal equivalence has not been established.
- Data: catalogue, zone records, source manifests, quality/coverage and methodology.
- Agent: discover read-only MCP tools, CLI recipes, portable query artifacts and exact replay. CSV exports and their digests come from the server.

[Official browser screenshot gallery](docs/demo/gallery) · [Local demo script and runbook](docs/demo/runbook.md)

![Official overview, captured from the running local app](docs/demo/gallery/overview.png)

## CLI and MCP

With either local server running:

```sh
bin/propmetrics datasets list --json
bin/propmetrics methodology --json
bin/propmetrics municipalities list --snapshot-id SNAPSHOT_ID --reference-date 2023-01-01 --json
bin/propmetrics land-uses list --snapshot-id SNAPSHOT_ID --reference-date 2023-01-01 --json
bin/propmetrics aggregate --spec selection.json --json
bin/propmetrics export --operation aggregate --spec selection.json --output report.csv
```

Replace `SNAPSHOT_ID` with the discovered immutable ID and construct the JSON selection from the returned dictionaries. `--spec -` reads bounded JSON from stdin. Export creates `report.csv` and `report.analysis.json`; it will not overwrite without `--force`. The MCP server is `python -m propmetrics.mcp_server` in the locked venv, with `PROPMETRICS_API_URL=http://127.0.0.1:8000`. See the [portable agent skill](skills/propmetrics/SKILL.md) and [setup instructions](docs/agent-setup.txt).

## Verification

```sh
make check-v2 test-v2 smoke-v2
make openapi-v2 ui-check-v2
# With the synthetic or official service running:
cd frontend
npx playwright install chromium  # explicit browser setup
PM_BROWSER_URL=http://127.0.0.1:8000 npm test
# for official data set PM_OFFICIAL=1 as well
```

[Full generated OpenAPI](docs/api/openapi-v1.json), [wire contract](docs/planning/api-contract.md), [acceptance register](docs/planning/acceptance-evidence.md), and [executed worker evidence](docs/testing/evidence/worker4/receipt.md). Use `/health/live` and `/health/ready`; `/api/v1/datasets` lists retained snapshots. Readiness is false on missing or corrupt data. No public admin, SQL, arbitrary URL, file mutation, parser or LLM route exists in v2.

## Architecture and provenance

`propmetrics/` contains bounded acquisition, Shapefile/GeoParquet normalization, immutable local storage, DuckDB analytics, FastAPI transport and thin agent adapters. `frontend/` consumes generated v1 types using Marisma, TanStack Query, Recharts and MapLibre. `tests_v2/` exercises the real implementation with small independent fictional fixtures. The historical `app/`, `actions/`, `tests/`, `requirements.txt` and legacy Dockerfile remain for audit only; do not serve them as the revamp.

Source: © Der Obere Gutachterausschuss für Grundstückswerte im Land NRW / BORIS-NRW, [Datenlizenz Deutschland – Zero – Version 2.0](https://www.govdata.de/dl-de/zero-2-0). Exact BRW observations, not HBRW tax reference values. All reported metrics are unweighted across accepted zone observations. Ambiguous source municipality IDs and invalid geometries are quarantined; missing optional text is recorded. Exact land-use codes are not pooled into undocumented cohorts. Release-wide coverage is not selection coverage, and a shared source-zone identifier is not evidence of longitudinal comparability.

The local release is not a public deployment. Public hosting, remote MCP, publication, paid services and upstream changes are outside the current execution.
