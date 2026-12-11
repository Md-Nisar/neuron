.PHONY: install dev run api db-setup prune-threads dev-auth dev-jwks dev-token dev-keycloak up down reference-up reference-down reference-digest reference-token load load-knowledge acme-load web-install web-dev web-format web-lint web-typecheck web-test web-e2e flows web-build web-hosted web-audit web format lint typecheck test test-unit test-graph test-security test-resilience test-e2e test-integration knowledge-mutations eval security build

install:
	uv sync --no-dev

dev:
	uv sync

run:
	uv run langgraph dev

api:
	uv run uvicorn neuron_agent.api.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers

db-setup:
	uv run python -m neuron_agent.persistence.cli setup

prune-threads:
	uv run python -m neuron_agent.persistence.cli prune

# The whole local stack (docker-compose.yml): Postgres, Keycloak, API, worker and web app.
# http://localhost:5173, alice / dev-only-alice. Development only.
up:
	docker compose up --build -d --wait

down:
	docker compose down

# The v0.9.0 reference stack (ADR 0012): two API replicas, Postgres and Keycloak, from an
# image passed in. `NEURON_IMAGE=neuron:ref make reference-up`; local use only.
reference-up:
	docker compose -f docker-compose.reference.yml up -d --wait

reference-down:
	docker compose -f docker-compose.reference.yml down -v

reference-digest:
	@sh scripts/reference_digest.sh

# Prints an access token for a reference-stack user (default alice) for the smoke test.
reference-token:
	@sh scripts/reference_token.sh $(USER_NAME)

# Load scenarios against the running reference stack (ADR 0012): LOAD_SCENARIO=mix|new_thread|
# follow_up|approval|knowledge|chat_search, LOAD_STEP_SECONDS, LOAD_STEP_USERS. Steps are written
# to LOAD_RESULTS_FILE. `load-knowledge` runs the knowledge scenarios and builds their baseline.
load:
	uv run python -m loadtest.provision
	uv run python -m locust -f loadtest/locustfile.py --headless --only-summary

load-knowledge:
	loadtest/run_knowledge.sh

# Acme's database for the Data Gateway (DG-01.01): needs ACME_ADMIN_DSN, a superuser DSN.
acme-load:
	uv run python scripts/acme_load.py

# Development only: a local signing key and JWKS instead of an identity provider.
dev-auth:
	@uv run python scripts/dev_token.py setup

dev-jwks:
	@uv run python scripts/dev_token.py serve

dev-token:
	@uv run python scripts/dev_token.py

# Development only: API settings for the compose `keycloak` profile (ADR 0010).
dev-keycloak:
	@uv run python scripts/dev_keycloak.py

format:
	uv run python -m ruff format src tests loadtest

lint:
	uv run python -m ruff check src tests loadtest

typecheck:
	uv run python -m mypy src loadtest scripts/dev_token.py scripts/smoke_test.py scripts/token_report.py scripts/validate_observability.py scripts/flow_report.py tests/conftest.py tests/graph tests/resilience tests/e2e tests/evals

test:
	uv run python -m pytest tests/unit tests/graph tests/security tests/resilience tests/e2e tests/evals

test-unit:
	uv run python -m pytest tests/unit

test-graph:
	uv run python -m pytest tests/graph

test-security:
	uv run python -m pytest tests/security

test-e2e:
	uv run python -m pytest tests/e2e

test-resilience:
	uv run python -m pytest tests/resilience

test-integration:
	uv run python -m pytest tests/integration -m integration

# RAG-08.02 AC2: break each knowledge security control in a copy of src and require a test to
# fail. Its Postgres cases need APP_TEST_POSTGRES_DSN (pgvector 0.7 or later); CI runs it.
knowledge-mutations:
	uv run python scripts/knowledge_mutations.py

eval:
	uv run python -m pytest tests/evals tests/integration/test_postgres_knowledge_retrieval.py -m eval

# Dependency audit ignores: each needs an entry, with a review date, in SECURITY.md
# (Dependency Vulnerabilities).
# Format: --ignore-vuln <ID> per entry.
AUDIT_IGNORES := --ignore-vuln PYSEC-2026-4403 --ignore-vuln PYSEC-2026-4404 \
	--ignore-vuln PYSEC-2026-4405 --ignore-vuln PYSEC-2026-4406

security:
	uv run python -m bandit -q -r src loadtest scripts/dev_token.py scripts/smoke_test.py scripts/deploy_tools.py scripts/token_report.py scripts/validate_observability.py
	@# Two steps, not a pipe: /bin/sh has no pipefail, so a failed export would audit nothing.
	@reqs=$$(mktemp) \
		&& uv export --frozen --format requirements-txt --no-emit-project --all-groups -q -o "$$reqs" \
		&& uv run pip-audit -r "$$reqs" --disable-pip --progress-spinner off $(AUDIT_IGNORES); \
		status=$$?; rm -f "$$reqs"; exit $$status

build:
	uv build

# The web application (ADR 0010). Install from the lockfile only; `make web` runs every gate.
web-install:
	npm --prefix web ci

web-dev:
	npm --prefix web run dev

web-format:
	npm --prefix web run format:check

web-lint:
	npm --prefix web run lint

web-typecheck:
	npm --prefix web run typecheck

web-test:
	npm --prefix web test

flows:
	uv run python scripts/flow_report.py

web-e2e:
	npm --prefix web run e2e

web-build:
	npm --prefix web run build

# A build for a static host that reads `_headers` (Netlify, Cloudflare Pages). The bundle and
# its headers come from the same VITE_API_URL and VITE_OIDC_ISSUER, so the content security
# policy always lists the origins the app really talks to (audit L-05). The origins are checked
# before the build starts; plain HTTP or a value that could change the policy fails it.
web-hosted:
	@set -eu; \
	headers=$$(mktemp); \
	trap 'rm -f "$$headers"' EXIT; \
	python3 scripts/web_headers.py --api-origin "$$VITE_API_URL" --issuer "$$VITE_OIDC_ISSUER" \
		--format headers > "$$headers"; \
	npm --prefix web run build; \
	chmod 644 "$$headers"; \
	mv "$$headers" web/dist/_headers; \
	echo "web/dist/_headers written for $$VITE_API_URL and $$VITE_OIDC_ISSUER"

web-audit:
	python3 scripts/npm_audit_gate.py web

web: web-format web-lint web-typecheck web-test web-build web-audit
