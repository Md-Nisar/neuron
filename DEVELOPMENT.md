# Development

## Setup

Unix (bash/zsh):

```bash
uv sync
cp .env.example .env
```

Windows (PowerShell):

```powershell
uv sync
Copy-Item .env.example .env
```

Use Python 3.13. The local machine may have newer Python versions, but CI and deployment metadata target 3.13 for framework compatibility.

`docker-compose.yml`, the reference stack and CI's Postgres job use `pgvector/pgvector:0.8.7-pg16`
(PostgreSQL 16 with pgvector, pinned by digest; ADR 0014). Neuron runs on plain `postgres:16`
while `APP_KNOWLEDGE_ENABLED` is off. With it on, a superuser creates the `vector` extension and
`knowledge` schema before `setup` runs: in `docker-compose.yml` and the reference stack,
`deploy/reference/init-knowledge.sql` does it on a new volume; in staging and production a
superuser creates them first (`OPERATIONS.md`, "Database roles"). Run the Postgres tests against
the same image: `docker run -d -p 5432:5432 -e POSTGRES_PASSWORD=... pgvector/pgvector:0.8.7-pg16`.

To run the whole stack in Docker with one command (`docker compose up --build`), see
[docs/operations/local-docker-web.md](docs/operations/local-docker-web.md).

## Commands

```bash
make format
make lint
make typecheck
make test
make test-integration
make eval
make security
make api
make run
```

| Command | Scope | Needs `OPENAI_API_KEY` |
| --- | --- | --- |
| `make test` | `tests/unit tests/graph tests/security tests/resilience tests/evals` — deterministic only | no |
| `make test-integration` | `tests/integration` — live provider calls | yes (skipped without it) |
| `make eval` | `tests/evals -m eval` — live agent-quality regression | yes (skipped without it) |
| `make security` | `bandit -r src`, then `pip-audit` of every package locked in `uv.lock` (queries PyPI advisories, see `SECURITY.md`) | no |

Run a single test directly, e.g. `uv run pytest tests/unit/test_calculator.py::test_name -q` (PowerShell: same command, no shell-specific syntax needed).

## Token Usage Report

Session transcripts exist only in the session container. Before a session ends, and again at release time, run the report and commit it (counts only, no prompt or response text):

```bash
uv run python scripts/token_report.py <transcript-dir> -o docs/releases/<version>-token-usage.md
```

It sums input, output, cache-read and cache-write tokens per agent, grouped by issue number (the most frequent `#<number>` in the agent prompt; otherwise "unattributed") and by role (implement, review, CI fix, other, from prompt keywords). It reports tokens, not money. Record each merged issue's tokens, review rounds and CI re-pushes in the tracker row (#161).

## Spike Branches

Throwaway experiments (proofs, prototypes, measurements) live on branches named `spike/<topic>`, for example `spike/data-gateway-p0`. A spike branch is never merged to `main`: it skips the PR gates, and its code is not product code. What a spike proves is recorded in `docs/releases/` and merged through an ordinary PR, with the spike branch and commit named in the record.

## Adding a Tool

1. Add the tool under `src/neuron_agent/tools/`.
2. Define a narrow input contract and bounded side effects.
3. Register it in `tools/registry.py` (`builtin_registry`) with a `ToolSpec`: its scope (`tools:<name>`, or none for a public read-only builtin) and risk class (`read` or `mutating`). Set `in_workspaces=True` only when the tool is safe for a company's data (ADR 0023); without it, company workspaces refuse the tool. The allow-list, scope checks, audit names and span names all derive from the spec; a tool without one is not offered or callable. A `mutating` tool needs human approval (ADR 0009 decision 6) and the agent refuses to build without it until that is wired. Names on `HIGH_RISK_TOOL_NAMES` in `security/input_policy.py` are always refused.
4. Add the scope to `DEV_PERMISSIONS` if development should grant it.
5. Add unit, failure, and security tests.
6. Update `SECURITY.md` and the relevant ADR if the tool mutates external state.

## Adding a Graph Node

1. Extend `MainGraphState` only with fields the graph owns.
2. Keep business logic in services or domain modules when practical.
3. Add explicit edges or conditional routing.
4. Add graph tests for happy path, failure path, and state transitions.
5. Update `ARCHITECTURE.md`.

## Changing Prompts

Prompts live under `src/neuron_agent/prompts/`. Prompt changes should include eval cases for the intended behavior and security regression cases for injection resistance. A system prompt or chat model change also needs a garak scan, as does a release ([docs/security](docs/security/README.md)).

## Debugging

Run `make api` for HTTP debugging or `make run` for LangGraph Studio-compatible local development. Do not add provider secrets to source control.

The default `APP_AUTH_MODE=none` needs no token. To exercise real JWT authentication locally, run `make dev-auth >> .env` once, keep `make dev-jwks` running, and send `Authorization: Bearer $(make -s dev-token)` (README "Authentication"). These tools refuse to run unless `APP_ENV=development`. Tests never use them: they mint tokens with the `make_token` fixture in `tests/conftest.py`.

For the web application (ADR 0010) there is a development Keycloak instead: `docker compose up --build keycloak` (its image builds the login theme, so no Node, Maven or JDK is needed on the host; `docker compose up --build` starts the whole stack), then `make dev-keycloak >> .env` (use this *or* `make dev-auth`, not both). It imports the realm `neuron` from `deploy/keycloak/neuron-realm.json`: a public PKCE client `neuron-web`, tokens with `aud=neuron-api` and a top-level `roles` claim, and two throwaway users, `alice` (`neuron-user`, every development permission) and `bob` (`neuron-reader`, `threads:read` only). It listens on `127.0.0.1:8180` only and is development-only: staging and production still refuse an HTTP `APP_AUTH_JWKS_URL`. `APP_AUTH_REQUIRE_TYP` is not set by `make dev-keycloak`. `tests/integration/test_keycloak.py` (marker `integration`) checks real tokens against a running instance.

The web application lives in `web/` (ADR 0010; see `web/README.md`). With the Node version in `web/.nvmrc`: `make web-install` installs from the lockfile, `make web-dev` serves `http://localhost:5173`, and `make web` runs every gate that CI runs (format check, lint, typecheck, Vitest, build, `npm audit`). `make web-e2e` runs the Playwright flows in `web/e2e/` in Chromium against the built app, a real API process on the fake model and a stand-in sign-in provider (`web/e2e/fake_idp.py`); it needs `uv sync` and `npx playwright install chromium` once, and needs no Docker or Keycloak. `make test-e2e` walks every API flow over HTTP against a real server process (`tests/e2e/`) and is part of `make test`. Each end-to-end test names the flows it covers (`@pytest.mark.flow("approval")` in Python, `{ tag: ["@approval"] }` in Playwright), and `make flows` prints which flows have API and browser tests; CI prints the same table at the end of the `web-e2e` job. It is a report, not a gate. A new flow goes in `FLOWS` in `scripts/flow_report.py`. The page signs in against the development Keycloak above (`web/README.md`, "Sign-in") and chats with the API at `http://127.0.0.1:8000` (`make api`; add `http://localhost:5173` to `APP_CORS_ALLOWED_ORIGINS`, or, against the reference stack, start it with `CORS_ALLOWED_ORIGINS='["http://localhost:5173"]'`). `python scripts/web_headers.py --development --api-origin http://127.0.0.1:8000 --issuer http://localhost:8180/realms/neuron` prints the headers for serving a build locally.

## Troubleshooting

See `README.md`'s Troubleshooting section for the common local issues (missing provider key, rate limiting during manual testing, fresh-clone lint/type failures). Additionally, when developing:

- A changed `MainGraphState` field must be supplied by every direct graph-state construction in tests (`tests/graph/test_main_graph.py`, `tests/integration/test_live_openai_smoke.py`) — `AgentService.invoke` always supplies the full state, but tests that call `build_graph`/`call_agent` directly do not get it for free.
- `uv.lock` conflicts after a dependency bump: resolve by re-running `uv sync` and committing the regenerated lockfile rather than hand-editing it.
