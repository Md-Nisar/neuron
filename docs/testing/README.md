# Manual test cases

`workspaces-manual-test-cases.csv` holds 437 cases for company workspaces (ADR 0023): who did what, in which workspace, the steps, the expected result, and the result of the last run.

## Last run

2026-12-25, from commit `80311cf6` (the code of `976792fe` on `main`): all 437 passed. The full stack was running: Keycloak for signing in, the API, the worker and the built web app, on Postgres.

- **Chat model:** `nvidia:nvidia/nemotron-3.5-lightning-30b-a3b`.
- **Embeddings:** Qwen3-Embedding-0.6B on a local llama.cpp server, as NVIDIA's embedding model was down.
- **How:** a script did every case in the way its "Done through" column says. "Browser" is Chromium through Playwright. "CLI" is the operator's command.
- **Dates:** cases about 24 hours or 30 days had their dates moved in the test database.

One case failed at first, `RESTORE-01`: the steps for restoring a backup left some people with an old role. They were corrected in #988, and the case passed.

## What was chosen

- **Every combination** where a mistake would open data to the wrong person: 27 role changes, 9 removals, 66 pairs of caller and company action, 90 pairs of caller and knowledge base action, and 86 attempts to use another workspace's IDs.
- **Representative cases** elsewhere, such as names, limits and screens.
- Expected results come from the documentation (`docs/product_documentation/reference/rest-api.md`, `OPERATIONS.md` and ADR 0023), not from the code.

## What it does not cover

- Browsers other than Chromium, and screen readers used by a person.
- Load, and a hosted deployment: everything ran on one computer.
- A login provider other than Keycloak.

## Automated from here

The most valuable journeys run in CI on every change, in `web/e2e/workspaces.spec.ts`: inviting and removing someone, separate workspaces, roles and the last owner, shared knowledge, and closing a company. Many of the other cases have an automated test too, most in `tests/integration/test_postgres_workspace*.py`.
