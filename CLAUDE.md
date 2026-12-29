# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Behavioral guidelines

Adapted from [andrej-karpathy-skills](https://github.com/multica-ai/andrej-karpathy-skills). These bias toward caution over speed; for trivial tasks, use judgment.

1. **Think before coding.** Don't assume, don't hide confusion, surface tradeoffs. State assumptions explicitly; if multiple interpretations exist, present them instead of picking silently; if a simpler approach exists, say so and push back when warranted; if something is unclear, stop, name what's confusing, and ask.
2. **Simplicity first.** Minimum code that solves the problem — no features beyond what was asked, no abstractions for single-use code, no speculative configurability, no error handling for scenarios that can't happen. If it could be a quarter of the size, rewrite it. Ask: "Would a senior engineer say this is overcomplicated?"
3. **Surgical changes.** Touch only what the request requires. Don't improve adjacent code, comments or formatting; don't refactor what isn't broken; match existing style. Remove imports/vars/functions your own change orphaned; if you notice unrelated dead code, mention it — don't delete it. Every changed line should trace to the request.
4. **Goal-driven execution.** Define success criteria and loop until verified: "add validation" → write tests for invalid inputs, then make them pass; "fix the bug" → write a test that reproduces it, then make it pass; "refactor X" → tests pass before and after. For multi-step tasks, state a brief plan with a check per step (`1. [step] → verify: [check]`). Weak criteria ("make it work") need constant clarification.

These are working if diffs have fewer unnecessary changes, fewer rewrites come from overcomplication, and clarifying questions come before implementation rather than after mistakes.

## Commands

```bash
uv sync                     # install deps (add --no-dev for prod-only)
cp .env.example .env        # local config; set OPENAI_API_KEY for live model calls

make format                 # ruff format src tests
make lint                   # ruff check src tests
make typecheck               # mypy --strict src
make test                   # unit + graph + security + evals (no external calls)
make test-integration        # requires OPENAI_API_KEY; live provider calls
make eval                   # agent quality regression checks (pytest -m eval)
make security                # bandit -r src
make build                  # uv build
make api                    # run FastAPI app (uvicorn) on 127.0.0.1:8000
make dev-auth >> .env       # development only: local JWT signing key + jwt settings
make dev-jwks               # development only: serve that key's JWKS on 127.0.0.1:8765
make dev-token              # development only: print a bearer token for the local API
make run                    # run via `langgraph dev` (LangGraph Studio-compatible)
```

Run a single test: `uv run pytest tests/unit/test_calculator.py::test_name -q`.
Test suites are split by directory (`tests/unit`, `tests/graph`, `tests/security`, `tests/integration`, `tests/evals`); `tests/integration` and `tests/evals` are marker-gated (`integration`, `eval` in `pyproject.toml`) and excluded from `make test`. Without `OPENAI_API_KEY`, dev/test environments fall back to a fake local chat model, so `make test` never makes live calls — only `make test-integration` and `make eval` need real credentials.

Run all gates before considering work done: `make format lint typecheck test security`.

## Architecture

Request flow is linear and single-directional: `FastAPI (api/) -> AgentService (services/) -> LangGraph StateGraph (graphs/) -> LangChain create_agent harness (agents/ + models/) -> model provider + tools`. The graph itself is intentionally trivial (`START -> agent -> END`, see `ARCHITECTURE.md`); LangGraph exists for explicit typed state and Agent Server deployment compatibility, while `create_agent` owns the actual model/tool loop.

Module boundaries (enforced, see `AGENTS.md`):
- `api/` — HTTP transport, health endpoints, HTTP error mapping only.
- `services/` — request normalization/orchestration, no HTTP or graph internals.
- `graphs/` — `StateGraph` construction and node routing (`MainGraphState` in `state/`).
- `agents/` — agent composition and approved-tool wiring (`agents/factory.py`).
- `models/` — the `create_agent`/provider boundary (`models/factory.py`).
- `tools/` — bounded, read-only tool implementations.
- `security/` — authentication and authorization, plus input, URL, and tool-allowlist policy (`security/input_policy.py`). `auth.py` owns JWT verification (`TokenVerifier`), the `Principal`, the owner-key HMAC and the single `/v1` route dependency `require_permission`; `authorization.py` owns permissions and the per-run `AuthorizationContext`; `agent_server.py` holds the Agent Server auth handlers. Routes never parse tokens themselves, and the principal reaches graphs and tools only through the runtime `context` (ADR 0006).
- `config/` — where environment variables are read (`config/settings.py`, `APP_*` prefixed, see `Settings`). The only exceptions are `observability/langsmith_governance.py` and `observability/telemetry.py` (`AGENTS.md`; `tests/unit/test_entrypoint.py` enforces it).
- `prompts/` — versioned prompt assets (`prompts/system/main.md`), loaded via `prompts/loader.py`.
- `observability/` — structlog JSON logging, audit events and OpenTelemetry setup (`telemetry.py`; names only in `semconv.py`).
- `schemas/` — public API contracts and the `AgentAnswer` structured-output schema.
- `knowledge/` — the Knowledge Engine (ADR 0014): storage, the ingestion worker (`neuron-worker`), retrieval, the knowledge tools and citation validation. Only `api/`, `services/` and `graphs/` import it, and `graphs/` imports only `citations.py`. It never imports `api/`, `services/`, `graphs/`, `agents/` or `models/`. Every query filters on the bases the caller may use (`allowed_kbs`: their own and those shared with their roles). Retrieved text is untrusted: it reaches the model framed and taints the run. The worker runs with its own database role. Full rules are in `AGENTS.md`, "Knowledge Engine Boundaries"; `tests/unit/test_knowledge_boundaries.py` enforces the imports.
- `data_gateway/` — the Data Gateway (ADR 0016, [`docs/decisions/0016-structured-data-gateway.md`](docs/decisions/0016-structured-data-gateway.md)), being built in DG-E01, off by default: a separate `neuron-data-gateway` process that validates SQL and runs it read-only under the caller's database role. It holds database credentials, so the agent process never imports it; only `tools/` may import `data_gateway/contract.py`, and only `services/data_sources.py` `data_gateway/source_contract.py`. It never imports `api/`, `services/`, `graphs/`, `agents/`, `models/` or `knowledge/`. Model-written SQL never reaches a connected database directly. Full rules are in `AGENTS.md`, "Data Gateway Boundaries"; `tests/unit/test_data_gateway_boundaries.py` enforces the imports.

Do not add retrieval, queues, custom persistence, subgraphs, or multi-agent orchestration without a concrete product requirement **and** a new or updated ADR in `docs/decisions/`. This is a deliberate constraint, not an oversight (see ADR 0001, 0002, 0005). ADR 0014 covers the Knowledge Engine's retrieval, ingestion queue and storage inside `knowledge/`, and nothing beyond them.

Thread persistence follows ADR 0005:
- `persistence/` selects a LangGraph checkpointer from `APP_CHECKPOINTER`: `auto`, `memory`, `postgres` or `none`.
- `AgentService` owns thread rules, run leases and streaming (`POST /v1/agent/stream`).
- The `langgraph.json` graph is compiled without a checkpointer, because Agent Server supplies its own.

## Security model

The model is never trusted as a security boundary — enforcement lives in code (`security/input_policy.py`), not the system prompt. Tools are currently read-only and explicitly allow-listed; high-impact/mutating tool names are deny-listed until an authorization + idempotency + audit-log story exists (ADR 0003, `SECURITY.md`). User input, tool output, and any external/retrieved content are all untrusted. Identity comes only from a verified bearer token in `APP_AUTH_MODE=jwt` (required in staging/production); it enters graph state only as an HMAC owner key, and request `user_id`/`X-User-Id` are ignored. No `eval`/shell-executing tools.

## Extending the codebase

Use the project skills instead of re-deriving the checklist: `add-tool` for a new tool under `src/neuron_agent/tools/`, `add-graph-node` for changes to the `StateGraph`/`MainGraphState`. Both sequence the requirements already defined in `DEVELOPMENT.md`, `AGENTS.md`, and `SECURITY.md` (input contract, authorization wiring, timeout/failure tests, doc/ADR updates) so steps don't get skipped.

For web UI work, the `modern-web-guidance` skill's helper runs as `npx -y modern-web-guidance@1.0.5`, never `@latest` (`web/README.md`).

To attack Neuron with garak, use the `nvidia-garak-attack` skill (`docs/security/garak/README.md`).

For a deep security audit of the source, use the `cloudflare-security-audit` skill (`docs/security/cloudflare-audit/README.md`).

Framework upgrades (LangChain/LangGraph major/minor bumps): re-check upstream docs, update `uv.lock`, run all quality gates, and add regression tests for graph state and structured-output behavior before merging (`AGENTS.md`).

## Project stage

The latest release is v1.5.0, "Company workspaces" (ADR 0023, tagged 2026-12-26, `docs/releases/v1.5.0-release-verification.md`), after v1.4.0, "Questions about tables" (2026-11-17), v1.3.0, "Web pages" (2026-11-16), v1.2.0, "Retrieval quality and sharing" (2026-11-13), v1.1.0, "Knowledge Engine" (2026-11-10), and v1.0.0 (2026-11-02). All shipped without a production environment: no hosted deployment has ever run, and the evidence is local (a Docker Compose reference stack, a fake model for load, the NVIDIA free tier for small real-model checks). Release history, ADR mapping and deferred work are in `docs/ROADMAP.md`, `CHANGELOG.md` and `docs/releases/`.

Release verification is recorded in `docs/releases/vX.Y.Z-release-verification.md`. Check `docs/ROADMAP.md` and open issues before assuming a not-yet-released feature already exists.

## RAG / Knowledge Engine work (released in v1.1.0 and v1.2.0; RAG-E10 onwards is later)

Research is in `docs/research/rag/`; the backlog is `docs/product/NEURON_RAG_PRODUCT_BACKLOG.md` (IDs `RAG-Enn` for epics, `RAG-nn.mm` for stories); progress is in `docs/product/RAG_IMPLEMENTATION_TRACKER.md`. Before working on any `RAG-` story, follow the tracker's "New session protocol": read both files, check the `rag` issues, linked PRs, recent commits and the code, verify acceptance criteria against tests, and summarise status and the next unblocked story before coding. A story is Done only when every acceptance criterion has a passing test or recorded evidence. Afterwards, update the issue checklist, the Project status and the tracker together.

## AI code verification

Every PR passes the gates in `docs/AI_CODE_VERIFICATION.md` (`ci`, `ai-code-verification`, `codeql`, advisory `ai-review` on NVIDIA's free API catalog). Before opening a PR: keep it under 400 changed lines, add tests that fail without the change, justify any new dependency (the `new-dependencies` job rejects packages missing from PyPI or under 90 days old), and fill in `.github/pull_request_template.md`. Run the `security-reviewer` agent for critical-tier paths. Never claim the work is verified unless `make format lint typecheck test security` passed.
