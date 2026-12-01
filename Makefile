.ONESHELL:

install:
	python -m venv .venv
	. .venv/bin/activate; python -m pip install --upgrade pip; pip install -r requirements.txt

fetch:
	. .venv/bin/activate; python -m app.etl.de_boris_fetch current

normalize:
	. .venv/bin/activate; python -m app.etl.de_boris_normalize

serve:
	. .venv/bin/activate; uvicorn app.api.main:app --reload --port 8000

openapi:
	. .venv/bin/activate; python -m scripts.export_openapi

accept:
	. .venv/bin/activate; python -m scripts.acceptance --base-url $${BASE_URL:-http://127.0.0.1:8000}

test:
	. .venv/bin/activate; python -m pytest -q

llm_accept:
	. .venv/bin/activate; python -m scripts.llm_accept --base-url $${BASE_URL:-http://127.0.0.1:8000} --prompt "$${PROMPT:-Monthly since 2018}"

# Isolated PropMetrics 2.0 foundation. Legacy targets remain for characterization.
.PHONY: setup-v2 test-v2 check-v2 fixture-v2
setup-v2:
	set -e
	python3.13 -m venv .venv
	.venv/bin/python -m pip install -r requirements-v2.lock
	.venv/bin/python -m pip check

test-v2:
	.venv/bin/python -m pytest -q tests_v2

check-v2:
	set -e
	.venv/bin/ruff check propmetrics tests_v2
	.venv/bin/ruff format --check propmetrics tests_v2

fixture-v2:
	.venv/bin/python -m propmetrics.fixture

.PHONY: serve-v2 openapi-v2
serve-v2:
	.venv/bin/python -m uvicorn propmetrics.api:app --host 127.0.0.1 --port 8000 --no-proxy-headers

openapi-v2:
	.venv/bin/python -m propmetrics.openapi

.PHONY: smoke-v2
smoke-v2:
	.venv/bin/python -m scripts.smoke_v2

.PHONY: ui-install-v2 ui-build-v2 ui-check-v2 demo-v2 demo-official-v2 official-prepare-v2
ui-install-v2:
	cd frontend && npm ci

ui-build-v2:
	cd frontend && npm run build

ui-check-v2:
	set -e
	cd frontend
	npm run generate
	git diff --exit-code -- src/schema.ts
	npm run build

demo-v2: fixture-v2 ui-build-v2
	PROPMETRICS_DATA_ROOT=data/v2-fixture $(MAKE) serve-v2

demo-official-v2: ui-build-v2
	PROPMETRICS_DATA_ROOT=data/v2-official $(MAKE) serve-v2

official-prepare-v2:
	.venv/bin/python -m scripts.prepare_official_v2
