# Coding Agent Instructions

## Architecture Rules

- Keep HTTP concerns in `api/`.
- Keep request orchestration in `services/`.
- Keep graph construction and node routing in `graphs/`.
- Keep provider and LangChain harness construction in `models/`.
- Keep prompts under `prompts/`.
- Do not scatter environment reads outside `config/`. There are two exceptions. `observability/langsmith_governance.py` overwrites LangSmith's own `LANGSMITH_*`/`LANGCHAIN_*` variables because the library reads them itself (ADR 0007, section 5). `observability/telemetry.py` sets `OTEL_SEMCONV_STABILITY_OPT_IN` for the same reason (ADR 0008, decision 3). `tests/unit/test_entrypoint.py` fails on any other `os.environ`/`os.getenv` use under `src/`.
- Keep the Knowledge Engine in `knowledge/` (ADR 0014), within the boundaries below.
- Do not add retrieval, queues, custom persistence, or subgraphs without a concrete requirement and ADR update. ADR 0014 covers the knowledge module's retrieval, ingestion queue and storage, and nothing beyond them.

## Knowledge Engine Boundaries

`knowledge/` holds storage, the ingestion worker, retrieval, the knowledge tools and citation validation (ADR 0014; `ARCHITECTURE.md`, "Knowledge storage"). `tests/unit/test_knowledge_boundaries.py` enforces the import rules.

- Only three layers import it: `api/` (the `/v1/knowledge` routes and their wiring), `services/` (`AgentService` adds the knowledge tools and erases a user's knowledge) and `graphs/`, which uses `knowledge/citations.py` only.
- It never imports `api/`, `services/`, `graphs/`, `agents/` or `models/`. It may use `config/`, `errors/`, `observability/`, `persistence/`, `schemas/`, `security/` and `tools/` (the registry, framing and `number_check.py`).
- Every query filters on the bases the caller may use (`allowed_kbs`: their HMAC owner key's bases and those shared with their verified roles, ADR 0014 amendment "sharing by role"), and `knowledge.chunks` and `knowledge.embeddings` also have row-level security. Never accept a base or document id without that check. With company workspaces on (ADR 0023), `enter_workspace` runs first in each of those transactions and `allowed_kbs` admits only that workspace's bases. The memory tools check membership again before each call.
- Retrieved text is untrusted. It reaches the model only inside the framed `<knowledge>` block (`tools/framing.py`), and a knowledge tool call taints the run, so gated tools then need approval. Citations are checked on the server: an answer keeps only the `cite_id`s its own run's tools issued.
- `neuron-worker` (`knowledge/worker.py`) is a separate process with its own database role (`APP_POSTGRES_WORKER_DSN`). Never give it the app or migration DSN, the identity key or the auth settings.
- docling-serve parses files on an internal network with no route out. The embedding provider is the only hosted step, and each base's processing setting governs it (`hosted` or `self_hosted`; `SECURITY.md`, "Knowledge Embedding Egress").
- Operating it: `OPERATIONS.md`, "Knowledge Engine" (runbooks) and "Runbook: knowledge queue".

## Data Gateway Boundaries

`data_gateway/` is the Data Gateway (ADR 0016, `docs/decisions/0016-structured-data-gateway.md`), built in DG-E01 and off by default. It runs as its own process, `neuron-data-gateway`, because it holds database credentials and drivers, which do not belong in the process that handles untrusted model output. `tests/unit/test_data_gateway_boundaries.py` enforces the import rules.

- It never imports `api/`, `services/`, `graphs/`, `agents/`, `models/` or `knowledge/`.
- Nothing outside it imports it, except `tools/`, which may import `data_gateway/contract.py` (request and envelope models only) for Neuron's data tools, and `services/data_sources.py`, which may import `data_gateway/source_contract.py` (the models for managing a workspace's own source, ADR 0024) and nothing else. Those tools reach the gateway over HTTP at `APP_DATA_GATEWAY_URL`, with a service credential and a short-lived identity assertion; the user's bearer token is never forwarded.
- SQL rule (decision 3): model-written SQL never reaches a connected database directly. Only the gateway executes, one validated `SELECT` in a read-only transaction, under the database role mapped from the caller's scopes (no default role), with a statement timeout set inside the transaction and a row cap. The agent gets no `run_sql` tool. The uploaded-tables sandbox (`query_table`) is unchanged.
- Database hardening (decision 5): forced row-level security keyed on the database role through an administrator-written mapping table, one login per data role. No policy reads a session setting.
- A customer's server (ADR 0024 decision 7) is reached only through `ContainedExecutor` (`contained.py`), never `connect` or `Executor` in the gateway's process.
- A workspace's own sources (ADR 0024) are read from the store at every call and again before every statement, always with the owner from the signed assertion (`workspaces.py`, `manage.py`). No answer, prompt, log or audit record holds their host, database user name or password. Only the settings shown to who manages the source hold the first two; nothing returns the password.
- Engines return a SQL proposal or a refusal code, never prose, and never get a database connection. Every answer carries `trust` (`certified` or `exploratory`).
- Egress (decisions 2 and 8): in staging and production the gateway's address is the only private address the API process may call; engines send the model only the schema and certified terms unless the source's policy allows more.
- Test data: Acme, a simulated organisation (`deploy/acme/README.md`), in its own database, never Neuron's.

## Commands

Run before delivery:

```bash
make format
make lint
make typecheck
make test
make security
```

## Forbidden Patterns

- No raw `eval` or shell execution tools.
- No committed secrets.
- No live LLM calls in unit tests.
- No mutating tools without authorization, idempotency, and tests.
- No prompt-only security controls.

## Framework Upgrades

Before changing LangChain or LangGraph versions, re-check official docs, update `uv.lock`, run all quality gates, and add regression tests for graph state and structured output behavior.

## Verifying AI-Generated Code

Follow `docs/AI_CODE_VERIFICATION.md`. In short: keep changes small (under 400 lines where possible), write tests that fail without the change, never add a dependency without stating why and confirming it is the intended PyPI project, fill in the PR template's AI assistance, risk tier and verification sections, and keep the `Co-Authored-By:` commit trailer. AI review comments are advisory; a human approves every merge.
