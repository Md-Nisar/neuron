# AI Code Verification

How changes to Neuron are verified when AI assistants (Claude Code, Copilot, others) write
some or all of the code. The policy is based on what well-run engineering organizations do
(Google, Meta, Microsoft, Uber, Atlassian, Cloudflare, the Linux kernel, Mozilla) and on the
evidence summarized in the research doc
[Verifying and Reviewing AI-Generated Code](https://claude.ai/code/artifact/d004ef16-157a-41e3-bd63-790b9173c615).

See also [ai-code-verification/research.md](ai-code-verification/research.md) (the research) and
[ai-code-verification/implementation.md](ai-code-verification/implementation.md) (what was built here).

## Principles

1. **Same bar for all code.** AI-written code is held to the same standard as human code
   (NIST SP 800-218A). Review depth follows risk, not authorship.
2. **A human owns every merge.** The PR author must be able to explain every changed line
   without the AI. AI tools may comment, suggest and fix; they never approve or merge.
3. **Machines first.** Nothing reaches a human reviewer until the deterministic gates pass.
4. **Tests must prove they catch bugs.** AI-written tests are checked for strength, not just
   for passing.
5. **Measure outcomes.** Revert rate and escaped defects matter more than review speed.

## The pipeline

| Layer | What runs | Where | Blocking |
| --- | --- | --- | --- |
| 1. Local | `make format lint typecheck test security`; Claude Code hooks format and lint every edit and block writes to `.env` and `uv.lock` | Developer machine, `.claude/settings.json` | Yes (by convention) |
| 2. Deterministic gates | ruff (incl. bandit `S` rules), mypy strict, unit/graph/security/resilience/eval tests on Linux and Windows, bandit, pip-audit | `ci.yml` | Yes |
| 2. Deterministic gates | Secret scanning (gitleaks), dependency review (vulnerabilities, licenses), new-package check against PyPI (hallucinated or brand-new packages), PR size limit, PR description check | `pr-scans.yml` (the scans, on new commits), `ai-code-verification.yml` (the rest, also on label and description edits) | Yes |
| 2. Deterministic gates | CodeQL `security-extended` for Python and workflows | `codeql.yml` | Yes |
| 2. Deterministic gates | The `-m postgres` tests against a Postgres 16 service container (image pinned by digest), no provider key; fails if no Postgres test ran; a pull request that changes only docs, `web/`, `keycloak-theme/` or top-level Markdown passes it without running the tests | `postgres-integration.yml` | Yes, once the owner adds `postgres-integration` to the required checks |
| 2. Deterministic gates | Builds the image without pushing on pull requests, scans it with `image-publish.yml`'s Trivy settings, runs the layout test and proves a stale `uv.lock` fails the build | `docker-build.yml` | Not in the required checks list below |
| 2. Deterministic gates | On pushes to `main` only: builds and pushes the image to GHCR, scans the pushed digest (Trivy, SHA-pinned; fails on fixable HIGH/CRITICAL; ignores in `.trivyignore.yaml`), then attests it. The only workflow with `id-token: write` or `attestations: write` | `image-publish.yml` | Fails the run after merge; not a PR check |
| 2. Deterministic gates | Weekly: rescans the image of the latest successful publish on `main` with the same Trivy version, settings and `.trivyignore.yaml`, so a vulnerability published after the push is caught. Read-only | `image-rescan.yml` | Fails the scheduled run; not a PR check |
| 2. Deterministic gates | Weekly and on demand: ZAP API scan of the reference stack started inside the runner | `dast.yml` | Fails the scheduled run; not a PR check |
| 3. Test strength | Mutation testing of `security/` and `tools/` (mutmut), weekly | `mutation-testing.yml` | Survivors are report only; a mutmut crash or zero mutants fails the job |
| 3. Test strength | Live agent evals with a pass^k = 100% security gate, nightly | `nightly-eval.yml` | Yes (nightly). A run with infrastructure errors and no failed gate is inconclusive: a warning, not a failure |
| 3. Test strength | A failed scheduled run of `nightly-eval`, `mutation-testing`, `dast` or `image-rescan` opens an issue labelled `scheduled-failure` (or comments on the open one); the next passing scheduled run closes it | `scheduled-alerts.yml` | No, it reports |
| 4. AI review | A frontier model from NVIDIA's free API catalog reviews the diff against `.claude/agents/*`, `AGENTS.md` and `SECURITY.md`; a second call verifies each finding; survivors are posted as one comment-only review | `ai-review.yml`, `scripts/ai_review.py` | No, advisory |
| 5. Human review | Code owner review for critical paths, one reviewer otherwise | `CODEOWNERS`, branch protection | Yes |

## The Postgres job

`postgres-integration.yml` runs on Linux with a `pgvector/pgvector:0.8.7-pg16` container (PostgreSQL 16 with the
pgvector extension available, ADR 0014) and sets
`APP_TEST_POSTGRES_DSN` (a throwaway password that exists only for the job). It maps no secrets, fails
if `OPENAI_API_KEY` is present, and runs `pytest -m postgres`, which replaces the default
`-m 'not integration'`. Live-model tests carry no `postgres` marker, so they cannot be selected. A skipped
test exits 0, so a second step reads the JUnit report and fails when zero tests were selected or any
was skipped (for example, because the DSN was unset). Mark new Postgres tests `postgres`.

The image is pinned to the digest of the multi-arch index for the `0.8.7-pg16` tag (the bare `pg16` tag now holds pgvector 1.0). To refresh it, request the
index manifest from Docker Hub and read the `docker-content-digest` header (for `pgvector/pgvector`, use
`repository:pgvector/pgvector:pull` and `/v2/pgvector/pgvector/manifests/0.8.7-pg16`):

```bash
T=$(curl -sS "https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/postgres:pull" \
  | python3 -c "import sys,json;print(json.load(sys.stdin)['token'])")
curl -sSI -H "Authorization: Bearer $T" \
  -H "Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json" \
  https://registry-1.docker.io/v2/library/postgres/manifests/16 | grep -i docker-content-digest
```

(`docker buildx imagetools inspect pgvector/pgvector:0.8.7-pg16` shows the same digest.) Run the tests locally with
`APP_TEST_POSTGRES_DSN=... uv run pytest -m postgres`. The owner adds `postgres-integration` to the
required checks.

## Risk tiers

| Tier | Paths | Required before merge |
| --- | --- | --- |
| Critical | `src/neuron_agent/security/`, `config/`, `tools/`, `prompts/`, `persistence/`, `api/`, `tests/security/`, `.github/`, `.claude/`, `Dockerfile`, `deploy/`, `pyproject.toml`, `uv.lock`, `SECURITY.md`, `AGENTS.md`, `docs/decisions/` | All gates, AI review findings resolved or answered, code owner approval. Tools and graph changes follow the `add-tool` / `add-graph-node` skills. |
| Standard | `services/`, `graphs/`, `agents/`, `models/`, `observability/`, `schemas/`, `state/` | All gates, one human approval |
| Low | Docs, tests only, comments | All gates, one human approval |

The PR template asks the author to pick the tier; reviewers correct it if it is wrong.

## Rules for AI-assisted changes

- Disclose AI assistance in the PR template. Keep the `Co-Authored-By:` trailer that Claude
  Code adds to commits; it is the provenance record.
- Work in small batches. PRs over 4,000 changed lines get a warning and over 5,000 fail
  unless a maintainer adds the `large-pr-approved` label. Generated files do not count.
- Write or review the tests first. A new behaviour needs a test that fails without the change.
- New dependencies: the `new-dependencies` job fails if a package does not exist on PyPI
  (a likely hallucination) or its first release is under 90 days old. A maintainer who has
  vetted a young package adds the `new-dependency-approved` label. Either way, a reviewer
  confirms the package is the intended project.
- Data Gateway context: the `context-drift` job fails when a source's schema changes
  (`deploy/acme/sql/`) but neither its Ossie model nor its verified queries do. If no context
  change is needed, the author adds `Context unchanged: <reason>` to the PR description
  (DG-04.01). It is a process guard, not a security control: the reason is the author's own.
- Never let an agent edit `.env`, `uv.lock` or the virtualenv directly (enforced by the
  Claude Code `PreToolUse` hook); run `uv lock` / `uv sync` instead.
- The forbidden patterns in `AGENTS.md` apply unchanged: no `eval` or shell tools, no
  prompt-only security controls, no live LLM calls in unit tests, no committed secrets.

## Reviewer checklist

- Does the change do what the PR says, and nothing else? AI tends to add unrequested code.
- Would the tests still pass if the change were reverted?
- Is untrusted input (user input, tool output, model output) validated in code?
- Are failure modes handled (timeouts, provider errors, empty results)?
- Is there duplicated logic that already exists elsewhere in the codebase?
- For each AI review finding: fixed, or answered with a reason.

Approving means you would have been comfortable writing this code yourself.

## One-time GitHub setup

1. Create the environment `ai-review` (Settings, Environments). Under "Deployment branches
   and tags" choose "Selected branches and tags" and add `main` only. Add `NVIDIA_API_KEY`
   as a secret of that environment (get a free key at build.nvidia.com), then delete any
   `NVIDIA_API_KEY` repository secret. A repository secret is readable by any workflow on
   any branch, including one added in a PR; an environment secret limited to `main` is
   readable only by `ai-review` (which runs from `main` through `pull_request_target`),
   `nightly-eval` and `hosted-database` (audit L-08). `hosted-database`, started by hand, also
   reads `HOSTED_DATABASE_URL` and `HOSTED_DATABASE_PASSWORD`. `ai-review` never checks out or runs the PR: it reads the
   PR's commits only through `git diff`, and reviews against the base branch's checklists. Optionally set the repository
   variable `AI_REVIEW_MODELS` to a comma-separated list of model ids to try in order;
   the default is `nvidia/nemotron-3-ultra-550b-a55b,nvidia/nemotron-3.5-super-vl-120b-a12b,deepseek-ai/deepseek-v4.1-flash,z-ai/glm-5.3`
   (`DEFAULT_MODELS` in `scripts/ai_review.py`; checked models are listed in `EVALUATION.md`).
   Free-tier models change often, so confirm the ids with
   `curl -s -H "Authorization: Bearer $NVIDIA_API_KEY" https://integrate.api.nvidia.com/v1/models`.
   The free tier is rate limited (about 40 requests a minute) and is not meant for
   production; each review uses two requests. Without the key the review skips itself.
   `nightly-eval` shares this key, so `ai-review` skips itself (advisory success, with a
   notice) between 03:00 and 06:30 UTC, which covers the 03:17 nightly start plus its
   jobs' 30 and 150 minute timeouts; a PR changed in that window is reviewed on the next push or
   job re-run. No second key is needed (ADR 0008, question 17). Both workflows stay
   within NVIDIA's API terms and rate limits (see "Automated runs and NVIDIA's terms"
   in `EVALUATION.md`).
2. Create the labels `large-pr-approved` and `new-dependency-approved`. An override counts
   only when its latest `labeled` event was by an admin or maintainer (the
   `override-labels` job); a label added by someone with triage rights is ignored, with a
   warning.
3. Enable the dependency graph and, for a private repository, GitHub Advanced Security
   (needed by `dependency-review` and CodeQL).
4. Protect `main`: run `scripts/setup_branch_protection.sh` (needs the `gh` CLI with admin
   rights) or set it by hand: require a PR, one approval, code owner review, dismissal of
   stale approvals, conversation resolution, and these status checks: `checks (ubuntu-latest)`,
   `checks (windows-latest)`, `secrets-scan`, `dependency-review`, `new-dependencies`,
   `pr-hygiene`, `analyze (python)`, `analyze (actions)`.
5. With a single maintainer, code owner review cannot be satisfied by the author; add a
   second maintainer or a team to `CODEOWNERS` before turning that setting on.

## Metrics

Review monthly, starting from a baseline taken before rollout.

| Metric | Source | Watch for |
| --- | --- | --- |
| Revert rate and hotfixes per release | git history, `CHANGELOG.md` | Any rise after more AI-written code |
| Escaped defects and security findings | issues, CodeQL, AI review | Findings per 1,000 changed lines |
| AI review comments acted on | PR comments | Below about 40% means it is noisy; tune the prompt |
| PR size and time to first review | GitHub insights | Large PRs reviewed in minutes suggest rubber-stamping |
| Surviving mutants in `security/` and `tools/` | `mutation-testing` summary | Survivors are missing tests |
| Live eval pass rates | `nightly-eval` reports | Regressions against the baseline |

## Rollout

1. **Now:** merge these files; add the secret and labels; turn on branch protection with the
   existing `ci` checks plus `secrets-scan`, `new-dependencies` and `pr-hygiene`.
2. **After two weeks:** add `dependency-review` and CodeQL as required checks once they run
   clean; review AI comment quality and tune the prompts in `scripts/ai_review.py` or switch models.
3. **After a month:** triage surviving mutants, add tests, and consider making mutation
   testing a blocking check for `security/` with a minimum score.
