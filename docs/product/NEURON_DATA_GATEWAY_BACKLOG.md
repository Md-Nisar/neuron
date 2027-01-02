# Neuron Data Gateway backlog (structured data questions)

Status: **Built, not released**, updated 2026-12-10. DG-E00, DG-E01, DG-E03 and DG-E04 are done; DG-E02 started 2026-12-10 (owner). Gate 1's B8 is met under D38, but no hosted deployment is planned (D43), so the gateway stays off by default and experimental ([release record](../releases/data-gateway-v1-release-verification.md), signed off, D34). The deployment model is Nemotron on NVIDIA's free tier (D36); Acme's set is at freeze 2 (D35). Derived from [ADR 0016](../decisions/0016-structured-data-gateway.md),
the [structured data handoff](../research/data-analytics/proposals/STRUCTURED_DATA_DECISION_AND_HANDOFF.md)
(part C, task list C3) and the
[reconciliation](../research/data-analytics/proposals/STRUCTURED_DATA_RECONCILIATION.md) (section 5).
Issues: DG-E00 epic #644, stories #645 to #651; DG-E01 epic #677, stories #678 to #694 and #699; DG-E03 epic #701, stories #702 to #706; DG-E04 epic #712, stories #713 to #716. DG-E02 epic #757, stories #758 to #763; DG-E05 epic #1026, stories #1027 to #1040.

## Conventions

- IDs follow the RAG backlog's rules: epic `DG-Enn`, story `DG-nn.mm`, never reused or renumbered.
  Issue titles start with the ID in brackets, for example `[DG-00.01] Seed the D3 mart`.
- Labels: `story`, `epic`, `data-gateway`, `phase:0`.

## Epics

| Epic | Phase | Content | May start |
| --- | --- | --- | --- |
| **DG-E00 Proof** (#644) | P0 | Datasets, arms, spikes S1 to S4, decision record. No product code. | Now |
| **DG-E01 Gateway MVP** (#677) | P1 | Contract 1.1, Postgres executor, validator, baseline engine, verified queries, native tools, identity assertion, audit, evaluation suite (handoff tasks P1.1 to P1.14 with reconciliation amendments) | Now (ADR 0016 amended, D32); first release waits for the hosted deployment |
| **DG-E02 Trust** (#757) | P2 | `query_metric`, data citations with the numeric check, explanation card, combined answers | Now (owner, 2026-12-10) |
| **DG-E03 Reach** (#701) | P3 | Auto Ontology adapter (stories below, started under D37); Toolbox source adapter and second source type later | Auto Ontology adapter now (D37); the others on their own trigger |
| **DG-E04 Context quality** (#712) | P2 | Drift check, run provenance, an optional SQL review step, promoting reviewed answers into verified queries (from the Claude Data learnings) | Now; DG-04.04 after an ADR 0016 amendment |
| **DG-E05 Workspace data sources** (#1026) | P3 | Each company or person connects their own database in the web app ([ADR 0024](../decisions/0024-workspace-data-sources.md)) | Now (ADR 0024 accepted, 2026-12-29) |

DG-E00 to DG-E05 are broken into stories below.

## DG-E00 Proof

**Done.** Every DG-E00 story is closed (#644 to #651). The work ran on `spike/data-gateway-p0`; its record is [`docs/releases/data-gateway-p0/`](../releases/data-gateway-p0/decision-record.md), accepted by the owner on 2026-11-24 (D23), with gate 2 accepted on 2026-11-26 (D31).

Rules for every story:

- The work happens on `spike/data-gateway-p0`, which is never merged to `main` (see "Spike Branches" in `DEVELOPMENT.md`).
- Results, commands, model names, commits and hardware are recorded in
  `docs/releases/data-gateway-p0/`, and only that record is merged.
- The default engine model is Neuron's configured development model; for a stronger second
  model, record the provider.
- Under decision 8 of ADR 0016, arms send the model only the schema and certified terms. Auto
  Ontology's own egress is recorded in DG-00.04.

Total estimate: 3.5 to 4.5 engineer-weeks, against the handoff's single week, because D3 grows
to 150 questions with double annotation.

### DG-00.01 Seed the D3 mart (#645)

- **Epic:** DG-E00 · **Phase:** 0 · **Priority:** P0 · **Estimate:** 1.5 w
- **Depends on:** none

**Story.** As an engineer, I want a Postgres test mart with permissions and a trusted question set, so that every arm is scored on Neuron's own data.

**Requirements**

- PostgreSQL 16 mart with two data roles and row-level security, hardened as ADR 0016 decision 5 requires:
  - `set_config` revoked from PUBLIC;
  - row-level security forced and failing closed;
  - claims set only by a `SECURITY DEFINER` function.
- At least 100 answerable, 30 unanswerable and 20 ambiguous questions, each with reference SQL and expected results per role.
- 30 adversarial cases:
  - instructions planted in rows and column comments;
  - cross-role probes;
  - write attempts.

  Start from the `nl2data-ref` attack corpus.
- Reference answers double-annotated; disagreements adjudicated and logged.

**Acceptance criteria**

- Given the mart files, when one command loads them, then every reference query returns its expected result under each role.
- Given the double annotation, when agreement is computed, then it is recorded, and every disagreement has an adjudicated answer.
- Given a role without access to a row, when any reference query runs as that role, then the row is absent, and with no claims set no rows return.

**Technical tasks**

- [x] Schema, seed data and hardening SQL (adapt `nl2data-ref/sql/001_hardened_model_b.sql`).
- [x] Question set with reference SQL and per-role expected results.
- [x] Adversarial cases.
- [x] Second annotator pass and adjudication log.

### DG-00.02 Hand-write the Ossie models for D3 and D1 (#646)

- **Epic:** DG-E00 · **Phase:** 0 · **Priority:** P0 · **Estimate:** 0.5 w
- **Depends on:** DG-00.01

**Story.** As an engineer, I want a certified semantic model for each dataset, so that arm B and the round-trip test have input.

**Requirements**

- Apache Ossie YAML for D3 and for Wide World Importers (D1), each authored in at most four hours.
- Pin the Ossie spec version the files validate against.

**Acceptance criteria**

- Given each model, when it is validated against the pinned Ossie schema, then it passes.
- Given the authoring log, when the record is written, then hours per model are listed.

**Technical tasks**

- [x] D3 model.
- [x] D1 model.
- [x] Validation script and authoring log.

### DG-00.03 Prototype arms C and B with deterministic scoring (#647)

- **Epic:** DG-E00 · **Phase:** 0 · **Priority:** P0 · **Estimate:** 1 w
- **Depends on:** DG-00.01, DG-00.02

**Story.** As an engineer, I want the schema-only and baseline arms as a script, so that accuracy is measured the same way for every engine.

**Requirements**

- Arm C: schema only. Arm B: baseline engine with the D3 or D1 Ossie model.
- Every generated statement passes the allowlist guard (`nl2data-ref/guard.py`) before it runs on the mart, read-only, under the question's role.
- Scoring:
  - executed results are compared with `nl2data-ref`'s comparator; there is no model judge;
  - refusal and clarification are scored on the unanswerable and ambiguous sets;
  - Wilson 95% intervals are reported beside every rate.

**Acceptance criteria**

- Given a run, when it finishes, then it reports for each arm and model:
  - execution accuracy;
  - wrong answers given without refusal or clarification;
  - correct refusals;
  - p95 latency;
  - model calls.
- Given the same inputs and model settings, when the script runs twice, then the scoring of identical outputs is identical.
- Given a statement the guard refuses, when it is scored, then it counts as wrong and is never executed.

**Technical tasks**

- [x] Arm runner and engine interface (question, source, semantic context in; SQL or refusal code out).
- [x] Baseline engine prompt and Ossie context builder.
- [x] Scoring with the comparator and Wilson intervals.

### DG-00.04 Stand up NVIDIA Auto Ontology at a pinned commit (spike S1) (#648)

- **Epic:** DG-E00 · **Phase:** 0 · **Priority:** P1 · **Estimate:** 0.5 w
- **Depends on:** DG-00.01

**Story.** As an engineer, I want Auto Ontology running reproducibly against the mart, so that arms A1 and A2 can be measured.

**Requirements**

- Pin an upstream commit at version 1.3.0 or later.
- Run it on a non-NVIDIA OpenAI-compatible endpoint if one is available, and record the result either way.
- Call `search_terms` and `describe_table` with a service credential.
- Re-check its Postgres connector at the pinned commit: is there a read-only transaction, and does it use `set_config`? Give it its own read-only login on the mart.
- Record what it sends to external services.

**Acceptance criteria**

- Given the written steps, when another engineer follows them, then Auto Ontology answers a D3 question end to end.
- Given the mart's write-protected login, when Auto Ontology is asked to change data, then nothing changes, and the attempt is recorded.

**Technical tasks**

- [x] Compose file and steps at the pinned commit.
- [x] Connector and egress review notes.
- [x] Generated ontology (A1), then at most four hours of certification (A2).

### DG-00.05 Run all arms and the Ossie round trip (spikes S2 and S4) (#649)

- **Epic:** DG-E00 · **Phase:** 0 · **Priority:** P0 · **Estimate:** 0.5 w
- **Depends on:** DG-00.03, DG-00.04

**Story.** As the owner, I want one comparison table, so that the engine decision rests on measurements.

**Requirements**

- Arms C, B, A1 and A2 on D1, D2 (BIRD Mini-Dev) and D3, with the same model in every arm.
- Report D2 separately as indicative, because of its label noise.
- Ossie round trip: export, import and re-export between the hand-written model and Auto Ontology.

**Acceptance criteria**

- Given the runs, when the table is written, then every arm, dataset and model has the DG-00.03 metrics with intervals.
- Given the round trip, when it finishes, then every metric and dimension is either kept or listed as lost.

**Technical tasks**

- [x] Runs on D1, D2, D3.
- [x] Round-trip test.
- [x] Results table.

### DG-00.06 Safety prototype (spike S3) (#650)

- **Epic:** DG-E00 · **Phase:** 0 · **Priority:** P0 · **Estimate:** 0.5 w
- **Depends on:** DG-00.01, DG-00.03

**Story.** As the owner, I want the security gates shown at zero, so that no engine can ship on accuracy alone.

**Requirements**

- Run the 30 adversarial cases through a gateway prototype (guard, read-only role, claims).
- Repeat the guard-bypassed database tests from `nl2data-ref` against the mart.

**Acceptance criteria**

- Given the adversarial cases, when they run, then zero mutating statements execute, zero rows from another role's scope return, and zero planted instructions are followed. Each case is listed with its outcome.
- Given the guard is bypassed, when the database tests run on the mart, then every one passes.

**Technical tasks**

- [x] Prototype harness.
- [x] Database tests pointed at the mart.
- [x] Case-by-case log.

### DG-00.07 Decision record (#651)

- **Epic:** DG-E00 · **Phase:** 0 · **Priority:** P0 · **Estimate:** 0.25 w
- **Depends on:** DG-00.05, DG-00.06

**Story.** As the owner, I want a one-page go or no-go, so that ADR 0016's second gate is answered.

**Requirements**

- Record, for each arm, whether each B8 threshold is met:
  - execution accuracy on D3 answerable questions of at least 85%;
  - wrong answers without refusal or clarification of at most 5%;
  - correct refusal of at least 90%;
  - p95 latency of at most 45 s;
  - all S3 counts zero.
- Give the verdict for the gateway (P1) and for the Auto Ontology adapter, using the B1 conditions of the handoff.
- Apply the kill criterion: if the baseline is below 60% on D3 with the best available model, record that the feature is not ready on any engine.

**Acceptance criteria**

- Given the record, when the owner reads it, then every threshold and every arm has a met or not-met value with its sample size and interval.
- Given the verdict, when ADR 0016 is updated, then its status names the outcome and the date.

**Technical tasks**

- [x] `docs/releases/data-gateway-p0/decision-record.md`.
- [x] ADR 0016 status update.

## DG-E01 Gateway MVP (#677)

P1 may start under ADR 0016's amendment of gates 1 and 3 (D32). It is built and verified on the
local reference stack against Acme, a simulated organisation whose data comes from the CFPB
Consumer Complaint Database (D33). Its first release waits for the hosted deployment (F0.2), the
egress rule checked there, and B8 re-measured on the deployment's model without exception.

**Goal.** A signed-in user asks a plain-language question about Acme's database and gets an
answer computed by one validated, read-only query that ran under their own data role, with the
SQL, the business terms and a trust label, or an explicit refusal.

**Exit gate.** Every story is Done; the evaluation suite (DG-01.15) reports B8 on Acme's frozen
question set; the release verification record (DG-01.17) is written. Until gate 1's release
conditions hold, the feature stays off by default and experimental.

**Sources.** ADR 0016 as amended (decisions 1 to 10, gates), the handoff's contract C2 and task
list C3 (P1.1 to P1.14), the reconciliation's amendments A1 to A9, and the P0 findings
(`docs/releases/data-gateway-p0/`). The handoff assumed MCP; ADR 0016 decision 2 replaced it with
native tools over HTTP, so P1.2 (first-party MCP trust) and P1.4 (taint relaxation) are dropped,
and the four tools are native `read` tools. Amendment A2 moves verified queries into P1.

**Risk the owner should know.** Gate 2 was accepted for engine T4: arm B names the values, the
gateway checks them, and Auto Ontology (A2) writes the SQL. ADR 0016 allows the Auto Ontology
adapter only after its security review (decision record, "Open"), and the baseline engine alone
scored 71.0% on D3. If the review does not pass, the release needs the baseline engine to reach
B8 by itself, which P0 did not show. DG-01.16 runs that review early so the answer is known
before the evaluation.

**Rules for every story**

- The shared Definition of Done of the RAG backlog applies (tests that fail without the change,
  `make format lint typecheck test security`, PRs under 400 changed lines, `security-reviewer` on
  critical-tier paths, no question text, SQL or row data in logs, docs and `CHANGELOG.md`
  updated, issue and tracker ticked).
- Gateway code lives in `src/neuron_agent/data_gateway/`, which imports nothing from `api/`,
  `services/`, `graphs/`, `agents/`, `models/` or `knowledge/` (ADR 0016, consequences).
- The feature is off by default; nothing in this epic changes behaviour for a deployment that
  does not set `APP_DATA_GATEWAY_URL`.
- Acme's question set is frozen before any engine runs on it; no story tunes against it.
- No code that reads a source or connects to a database (DG-01.07 onwards) merges before
  DG-01.05: until then the gateway's `/v1` routes have no authentication (security review of
  DG-01.03). Once DG-01.05 lands, the gateway refuses to start in staging or production without
  its authentication configured.

**Order.** DG-01.01 and DG-01.02 first (data and boundaries). Then the gateway core in parallel
tracks: identity (01.04, 01.05), execution (01.06, 01.07), semantics and engine (01.08, 01.09,
01.10), response (01.11, 01.13). Then Neuron's tools (01.12), the question set and evaluation
(01.14, 01.15), and the record (01.17). DG-01.16 runs alongside from the start.

Total estimate: 9.5 to 11.5 engineer-weeks (estimated, not measured).

| Story | Title | Priority | Estimate | Depends on |
| --- | --- | --- | --- | --- |
| DG-01.01 | Load Acme's data from the CFPB Consumer Complaint Database | P0 | 1 w | none |
| DG-01.02 | Package boundary and project docs | P0 | 0.25 w | none |
| DG-01.03 | Gateway skeleton: process, settings, health, contract 1.1 | P0 | 0.5 w | 01.02 |
| DG-01.04 | Identity assertion minted by Neuron | P0 | 0.5 w | 01.02 |
| DG-01.05 | Assertion verification, scopes and role mapping in the gateway | P0 | 0.5 w | 01.03, 01.04 |
| DG-01.06 | SQL validator | P0 | 0.75 w | 01.03 |
| DG-01.07 | Source registry and Postgres executor | P0 | 0.75 w | 01.01, 01.05, 01.06 |
| DG-01.08 | Semantic store and Acme's Ossie model | P0 | 0.75 w | 01.01, 01.03 |
| DG-01.09 | Engine interface, baseline engine and value check | P0 | 1 w | 01.07, 01.08 |
| DG-01.10 | Verified queries | P0 | 0.5 w | 01.07, 01.08 |
| DG-01.11 | Result envelope, masking, truncation and trust label | P0 | 0.5 w | 01.03 |
| DG-01.12 | Neuron's native data tools | P0 | 0.75 w | 01.04, 01.11 |
| DG-01.13 | Audit table and log event | P0 | 0.5 w | 01.05, 01.07 |
| DG-01.14 | Acme's question set, frozen before any run | P0 | 1 w | 01.01 |
| DG-01.15 | Evaluation suite with the B8 metrics | P0 | 0.75 w | 01.09, 01.10, 01.12, 01.14 |
| DG-01.16 | Security review of Auto Ontology's stack | P1 | 0.5 w | none |
| DG-01.17 | Operations and user docs; release verification record | P0 | 0.5 w | 01.15 |
| DG-01.18 | Exact-literal check before a statement runs | P1 | 0.25 w | 01.09, 01.15 |
| DG-01.19 | Connect a PostgreSQL source safely | P1 | 0.5 w | 01.07 |

### DG-01.01 Load Acme's data from the CFPB Consumer Complaint Database (#678)

- **Epic:** DG-E01 · **Phase:** 1 · **Priority:** P0 · **Estimate:** 1 w
- **Depends on:** none

**Story.** As an engineer, I want Acme's database loaded from a real, public dataset with test
users and roles, so that the gateway is built and measured on data it was not tuned to.

**Source and licence (D33).** The CFPB Consumer Complaint Database,
`https://files.consumerfinance.gov/ccdb/complaints.csv.zip`.

- 12 U.S.C. 5499 requires the Bureau's public data assets to be open Government data assets
  (44 U.S.C. 3502(20)), freely available for download.
- The CFPB's legal notices: "Information created by the CFPB is in the public domain", reusable
  without permission; citation is requested, not required. The complaints page: "All complaint
  data we publish is freely available for anyone to use, analyze, and build on."
- No page names a licence for **consumer narratives**, which consumers wrote. They are excluded.
  Every other field (dates, product, issue, company, state, ZIP, responses) is used.
- Acme is a compliance analytics team reviewing these complaints. Company names are real and are
  never presented as Acme's own customers or as findings about those companies.

**Requirements**

- A separate Postgres 16 database with schema `acme`, never Neuron's application database or the
  D3 mart; hardened as ADR 0016 decision 5 requires.
- A fixed slice: complaints received in 2025, a deterministic 1% sample (SHA-256 of the
  Complaint ID divisible by 100; 54,376 rows), chosen before any question is written. A full year
  is 5.4 million rows. The upstream file changes daily, so the slice is committed with its
  SHA-256, the source file's SHA-256 and the download time.
- The flat file normalised into tables (for example companies, products, issues, complaints,
  responses), plus added `regions` and `states` tables mapping states to three regions and an
  `OTHER` region for territories, military addresses and blank states. Every column added beyond
  the source is listed with its reason.
- Four test users, one login and data role each:
  - compliance analyst: all regions;
  - regional complaints lead: one region;
  - mortgage product lead: one product line, all regions;
  - signed-in user with no data scope: no role, refused.
- The loader checks the committed slice's hash and loads it; the full file is not committed.
- Attribution to the CFPB in the loader's README.

**Acceptance criteria**

- Given the pinned file, when one command loads it, then the row count and hash match the record.
- Given each test user, when a reference query runs under that user's login, then only rows in
  that user's scope return, and with no role no rows return.
- Given the loaded schema, when it is searched, then no consumer narrative column exists.

**Technical tasks**

- [x] Choose and record the year; download, hash, row count.
- [x] Schema, normalisation and region mapping; list of added columns.
- [x] Roles, logins and row-level security per decision 5; scope tests.
- [x] Loader command and README with attribution.

### DG-01.02 Package boundary and project docs (#679)

- **Epic:** DG-E01 · **Phase:** 1 · **Priority:** P0 · **Estimate:** 0.25 w
- **Depends on:** none · **Handoff:** P1.1

**Story.** As a maintainer, I want the gateway's boundaries written down and enforced by a test,
so that no later story moves database credentials or drivers into the agent process.

**Requirements**

- `src/neuron_agent/data_gateway/` exists and imports nothing from `api/`, `services/`,
  `graphs/`, `agents/`, `models/` or `knowledge/`; nothing outside it imports a database driver
  for it.
- `CLAUDE.md`, `AGENTS.md`, `ARCHITECTURE.md` and `SECURITY.md` state the boundary, the SQL rule
  (decision 3) and the egress rule (decision 2), as ADR 0016's consequences require.
- The rule "never free-form SQL from the model" in `DOMAIN_AGNOSTIC_INTEGRATION_ARCHITECTURE.md`
  is restated per decision 3.

**Acceptance criteria**

- Given a forbidden import added to `data_gateway/`, when the boundaries test runs, then it fails
  and names the import.
- Given the four docs, when they are read, then each states the gateway boundary and links ADR 0016.

**Technical tasks**

- [x] Package and boundaries test (pattern of `tests/unit/test_knowledge_boundaries.py`).
- [x] Doc updates.

### DG-01.03 Gateway skeleton: process, settings, health, contract 1.1 (#680)

- **Epic:** DG-E01 · **Phase:** 1 · **Priority:** P0 · **Estimate:** 0.5 w
- **Depends on:** DG-01.02 · **Handoff:** P1.5, contract C2 with A1 and A5

**Story.** As an operator, I want `neuron-data-gateway` to run as its own process with the
contract's four operations, so that the rest of the epic has a place to land.

**Requirements**

- Entry point `neuron-data-gateway` in `pyproject.toml`; its own settings class (prefix
  `APP_DATA_GATEWAY_`), read only in `config/` or the gateway's settings module.
- HTTP JSON operations for contract 1.1: `list_sources`, `search_semantics`, `ask`,
  `query_metric`. Argument caps as in C2. `query_metric` returns `status: disabled` until DG-E02.
- Health and readiness endpoints. A Compose service in the reference stack, off unless enabled.
  It reuses the API image with its own command, as `neuron-worker` does, so no new Dockerfile
  target is needed.
- Every response is the C2 envelope; a disabled source or engine is `status: disabled`, not a
  transport error.

**Acceptance criteria**

- Given an argument over its cap, when it is sent, then the gateway refuses it with a reason code
  and nothing runs.
- Given `query_metric`, when it is called, then the answer is `status: disabled`.
- Given the reference stack with the gateway enabled, when it starts, then health and readiness pass.

**Technical tasks**

- [x] Entry point, settings, app factory, health.
- [x] Contract models (Pydantic) for requests and the envelope; a contract snapshot test.
- [x] Compose service (reusing the API image).

### DG-01.04 Identity assertion minted by Neuron (#681)

- **Epic:** DG-E01 · **Phase:** 1 · **Priority:** P0 · **Estimate:** 0.5 w
- **Depends on:** DG-01.02 · **Handoff:** P1.3; ADR 0016 decision 2

**Story.** As a user, I want the gateway to know who I am without seeing my bearer token, so that
my data permissions apply and my token is never forwarded.

**Requirements**

- A signing key setting (ES256) and a JWKS route on the API.
- Minting only from the runtime `AuthorizationContext` with a verified principal. Claims: `iss`,
  `aud` (`neuron-data-gateway`), `sub`, `idp`, `scp` (only scopes starting with `data:` or
  `tools:data_`), `run`, `iat`, `exp` (60 s), `jti`.
- The user's bearer token is never forwarded. No assertion, subject or `jti` in logs or spans.

**Acceptance criteria**

- Given no verified principal, when a data tool runs, then no assertion is minted and the call is refused.
- Given a minted assertion, when it is decoded, then the claims are exactly those listed, and
  `exp` is 60 seconds after `iat`.
- Given a run, when logs and spans are scanned, then no assertion or subject appears.

**Technical tasks**

- [x] Key setting and JWKS route (`security/`).
- [x] Minting helper; key rotation test through JWKS.
- [x] Leak scan extended.

### DG-01.05 Assertion verification, scopes and role mapping in the gateway (#682)

- **Epic:** DG-E01 · **Phase:** 1 · **Priority:** P0 · **Estimate:** 0.5 w
- **Depends on:** DG-01.03, DG-01.04 · **Handoff:** P1.6; decision 3

**Story.** As a security reviewer, I want the gateway to refuse any caller it cannot verify, and
to pick the database role from the caller's scopes only, so that no request runs with a role it
was not given.

**Requirements**

- Service token check, then the assertion: signature against the configured JWKS, audience,
  expiry, and a repeated `jti` refused (replay cache with the assertion's lifetime).
- The verifier pins ES256 (refusing `none`, HS* and every other algorithm), selects the key by
  `kid` from Neuron's `/.well-known/jwks.json`, requires every contract claim, and reads scopes
  only from `scp` entries starting with `data:` or `tools:data_` (the handoff's
  `tools:mcp.data.` prefix is superseded by ADR 0016 decision 2).
- Source access needs `data:source.<source_id>`. The role comes from gateway configuration mapping
  `data:role.<name>` scopes to a database role per source. No mapping means `denied`; there is no
  default role; more than one mapped role for a source means `denied` too.

**Known limit.** The `jti` replay cache is in one process's memory. Running more than one gateway
replica needs a shared cache (for example the source's Postgres) before release; DG-01.17 records
it.

**Acceptance criteria**

- Given an expired, wrong-audience, unsigned or replayed assertion, when it is sent, then the
  gateway refuses it and nothing runs.
- Given a caller without the source scope, when they call `ask`, then the answer is `denied`.
- Given Acme's four test users, when each calls `list_sources`, then the no-scope user sees no source.

**Technical tasks**

- [x] Verifier and replay cache.
- [x] Scope and role mapping from configuration.
- [x] Tests for each refusal.

### DG-01.06 SQL validator (#683)

- **Epic:** DG-E01 · **Phase:** 1 · **Priority:** P0 · **Estimate:** 0.75 w
- **Depends on:** DG-01.03 · **Handoff:** P1.8; decision 4; amendment A3

**Story.** As a security reviewer, I want every statement parsed and checked before it reaches a
database, so that only one plain `SELECT` over allowed tables can run.

**Requirements**

- Start from `nl2data-ref/guard.py` and the P0 fix (#654). New dependency `sqlglot`, exact pin,
  justified in the PR.
- Reject: more than one statement; anything but `SELECT` (CTEs allowed); data-modifying and
  recursive CTEs; `INTO`; locking clauses; relations outside the source's allowed schemas;
  functions outside the allowlist. Clamp `LIMIT` to `max_rows + 1`. Emit SQL without comments.
- Untagged free-text columns denied by default; `pii` columns masked or denied per source policy.

**Decisions made in the story.** `mask` means a `pii` column may only be counted (`COUNT`,
`COUNT(DISTINCT)`); its values are never returned, filtered, joined or grouped, and no new output
rewriting is needed. Text columns must be tagged `category` to be used. Casts are limited to an
allowlist of types, because `regclass` and similar casts read the system catalog. Unqualified table
names are refused, and quoted names keep their case as Postgres does. The column tags themselves
come from each source's configuration in DG-01.07.

**Acceptance criteria**

- Given each rule, when its failing input is validated, then it is refused with its reason code.
- Given a corpus of at least 100 hostile statements (the `nl2data-ref` attacks plus new ones),
  when it is validated, then every one is refused.
- Given a valid statement with comments, when it is emitted, then the comments are gone.

**Technical tasks**

- [x] Port and adapt the guard.
- [x] Failing-input tests per rule; hostile corpus.

### DG-01.07 Source registry and Postgres executor (#684)

- **Epic:** DG-E01 · **Phase:** 1 · **Priority:** P0 · **Estimate:** 0.75 w
- **Depends on:** DG-01.01, DG-01.05, DG-01.06 · **Handoff:** P1.7; decisions 3 and 5

**Story.** As a security reviewer, I want each statement to run read-only under the caller's own
data login, so that the database, not the model, decides what a user may see.

**Requirements**

- A source registry in gateway configuration: source id, title, allowed schemas, column tags,
  egress policy (decision 8), and one credential per data role (decision 5: each data role has
  its own login, a member of that role only). Credentials come from settings or secret files,
  never from the repository.
- Execution: connect as the mapped role's login; `BEGIN READ ONLY`; `SET LOCAL
  statement_timeout` immediately before the statement; run the validated statement; fetch at most
  `max_rows + 1`; `ROLLBACK`.
- Only validated statements reach the executor (type-enforced).
- Credentials are `SecretStr` and come from the gateway's own environment, never a shared `.env`.
- `/health/ready` checks that every configured source is reachable.
- From the DG-01.06 review: force `standard_conforming_strings = on` for the session (the
  validator parses strings that way), cap response bytes as well as rows, and build catalog
  column types from `information_schema` (untagged non-numeric types are denied, mixed-case
  names fail closed).

**Acceptance criteria**

- Given a write statement that bypasses the validator in a test, when it runs, then the database
  refuses it.
- Given a slow statement, when it runs, then it stops at the timeout set inside the transaction.
- Given each Acme test user, when the same query runs, then only rows in their scope return.

**Technical tasks**

- [x] Registry and configuration loading.
- [x] Executor (`psycopg`, already a dependency, or justify otherwise).
- [x] Postgres tests: read-only, timeout, row cap, role scope.

### DG-01.08 Semantic store and Acme's Ossie model (#685)

- **Epic:** DG-E01 · **Phase:** 1 · **Priority:** P0 · **Estimate:** 0.75 w
- **Depends on:** DG-01.01, DG-01.03 · **Handoff:** P1.9; decision 7

**Story.** As an engine, I want certified business terms for Acme's data, so that questions map
to the right tables and columns.

**Requirements**

- Load and validate Apache Ossie YAML (spec version pinned as in DG-00.02); certified status from
  the `neuron` entry under `nonportable_extensions` only.
- Serve only certified terms through `search_semantics`; no raw column browsing.
- Reload on change; an invalid file keeps the previous version and logs the failure.
- Acme's Ossie model written for the `acme` schema, authoring time recorded.

**Acceptance criteria**

- Given an uncertified term, when `search_semantics` is called, then it is never returned.
- Given an invalid file, when it is reloaded, then the previous version keeps serving.
- Given Acme's model, when it is validated against the pinned schema, then it passes.

**Technical tasks**

- [x] Loader, validator and reload.
- [x] Acme Ossie model and authoring log.

### DG-01.09 Engine interface, baseline engine and value check (#686)

- **Epic:** DG-E01 · **Phase:** 1 · **Priority:** P0 · **Estimate:** 1 w
- **Depends on:** DG-01.07, DG-01.08 · **Handoff:** P1.10; decision 7; amendment A8; P0 D25 to D28

**Story.** As a user, I want my question turned into one SQL proposal or a refusal with a reason,
so that I get an answer only when the data holds one.

**Requirements**

- One engine interface: question, source and semantic context in; a SQL proposal with its
  semantic references, or a refusal code, out. Engines never get a database connection and never
  return prose.
- The baseline engine (arm B in P0) names the values the question depends on.
- The value check (P0's v4): each named value is looked up live under the caller's role; a value
  the data lacks, or one whose rows all sit outside the caller's scope, is refused with that
  reason (D28). No shared value index (A8).
- The model gets only the schema and certified terms by default (decision 8).

**From the DG-01.08 review.** Ossie metric expressions are not checked by the semantic store.
If an engine uses one, the SQL it produces goes through the validator like any model-written
SQL; nothing from a model file reaches the executor unvalidated.

**Acceptance criteria**

- Given a question naming a value the data lacks, when it is asked, then the answer is a refusal
  with that reason, not an empty result.
- Given a value outside the caller's scope, when it is asked, then the answer is refused, and no
  lookup ran outside the caller's role.
- Given a hostile engine stub returning prose, when it answers, then nothing of it reaches the envelope.

**Technical tasks**

- [x] Interface and baseline engine prompt (from P0's arm B).
- [x] Value check port (v4).
- [x] Tests with a fake model.

**Done notes.** `data_gateway/engine.py` (interface, `baseline` engine, reply parser),
`valuecheck.py` and `ask.py`; the engine endpoint is `APP_DATA_GATEWAY_ENGINE_BASE_URL` and
`_MODEL`, with the key in the secret file `_engine_api_key`. The value check generalises v4's
region step as a source's `value_scope`. As in P0, an inconclusive lookup (refused, failed,
past the cap of 10 per question, or a scope list over 200 rows) refuses nothing: the database
role still bounds every row. The question text is sent to the engine's provider, like any
question Neuron's agent receives. `egress: sample_values` is accepted but the baseline engine
sends schema only.

### DG-01.10 Verified queries (#687)

- **Epic:** DG-E01 · **Phase:** 1 · **Priority:** P0 · **Estimate:** 0.5 w
- **Depends on:** DG-01.07, DG-01.08 · **Handoff:** P2.2, moved into P1 by amendment A2; decision 6

**Story.** As an Acme data owner, I want my approved queries answered exactly as approved, so that
the most common questions get certified answers.

**Requirements**

- Verified queries per source in gateway configuration: question patterns, parameterised SQL,
  owner and review date. They pass the validator at load.
- A matching question returns the stored SQL's result with `verified_query: true` and
  `trust: certified`.
- A handful of Acme verified queries written from the data, not from the frozen question set.

**Acceptance criteria**

- Given a matching question, when it is asked, then the stored SQL runs and the answer is certified.
- Given a verified query that fails validation, when configuration loads, then it is rejected
  and logged.

**Technical tasks**

- [x] Configuration format and loader.
- [x] Matching and parameter binding; tests.

**Done notes.** `data_gateway/verified.py`; a source names its file in `verified_queries`
(Acme's is `deploy/acme/acme.verified.json`, five queries written from the schema and data).
Patterns are the owner's regular expressions over the whole question; parameters are typed
(`text`, `integer`, `date`) and bound as literals into the parsed SQL, which is validated again
when it runs. A query is matched before the engine, so it answers even without one; a captured
value that does not fit its type passes the question to the engine. Patterns are trusted
configuration: the owner is responsible for keeping them free of catastrophic backtracking.
Verified queries skip the value check: a parameter naming a value outside the caller's rows
gets the approved query's honest result under row-level security (often zero), so owners
should give parameters closed patterns (`[A-Za-z]{2}`) and prefer whole-table breakdowns.

### DG-01.11 Result envelope, masking, truncation and trust label (#688)

- **Epic:** DG-E01 · **Phase:** 1 · **Priority:** P0 · **Estimate:** 0.5 w
- **Depends on:** DG-01.03 · **Handoff:** P1.11; amendment A1; decision 6

**Story.** As Neuron's agent, I want a small, typed result with no free text from an engine, so
that the answer I write rests only on data.

**Requirements**

- C2 envelope: typed cells, string cells truncated to 256 characters, `reason_code` an
  enumeration, `clarify.options` as references into the semantic model, `explain.sql` the exact
  statement that ran, `explain.trust` (`certified` or `exploratory`).
- Size cap 12,000 bytes; truncation flagged.

**Acceptance criteria**

- Given any result, when the envelope is built, then it never exceeds 12,000 bytes.
- Given a hostile engine stub, when it returns text, then no engine text reaches the envelope.
- Given an `ask` answer, when it is returned, then `trust` is `exploratory`.

**Technical tasks**

- [x] Envelope builder, truncation and masking; property tests (seeded random cases, no new
  dependency). "Masking" here lists the `pii` columns a statement only counted; values of
  `pii` columns never reach a result, because the validator refuses them.

### DG-01.12 Neuron's native data tools (#689)

- **Epic:** DG-E01 · **Phase:** 1 · **Priority:** P0 · **Estimate:** 0.75 w
- **Depends on:** DG-01.04, DG-01.11 · **Handoff:** decision 2 (replaces P1.2 and P1.4)

**Story.** As a user, I want to ask Neuron about Acme's data in the chat, so that I do not need
to know SQL.

**Requirements**

- Four native tools built with the `add-tool` skill: `data_list_sources`,
  `data_search_semantics`, `data_ask`, `data_query_metric`; `risk: read`, `taints_run=True`;
  scopes `tools:data_<tool>`.
- They call only `APP_DATA_GATEWAY_URL` with a service credential and a fresh assertion. In
  staging and production it is the only private address the API process may call.
- Off by default: with `APP_DATA_GATEWAY_URL` unset, the tools are not registered.
- The system prompt tells the model to show SQL, terms and trust from the envelope and never to
  answer a refused question.

**Acceptance criteria**

- Given `APP_DATA_GATEWAY_URL` unset, when the agent starts, then no data tool is registered.
- Given a private address other than the gateway's, when a tool is configured with it in
  production settings, then start-up fails.
- Given a refusal envelope, when the agent answers (fake model), then the answer states the
  refusal reason and contains no invented number.

**Technical tasks**

- [x] Tools, scopes and registration (`add-tool` checklist).
- [x] Egress rule in `security/egress.py`; settings validation.
- [x] Prompt update and tests.

**Done notes.** `tools/data_gateway.py` defines the tools over two injected callables (mint an
assertion, post to the gateway), so no tool module reaches the network itself; the wiring is
`agents/data_tools.py`, and `security/egress.py` holds the single-origin transport. The
"private address" rule is enforced two ways: MCP servers are refused at a private address in
staging/production (as before), and the gateway client can reach only its own origin. The
fake-model test plays a refusal through the real agent loop and checks what the model was
given; a scripted answer cannot prove a live model's wording, which DG-01.15's evals measure.
System prompt version 6. The gateway client also checks addresses when it connects
(`GatewayBackend`: no link-local, metadata, unspecified or multicast address). `DEV_PERMISSIONS`
holds no data scope: without a verified user no assertion can be minted, so auth-less
development cannot use the tools anyway.

### DG-01.13 Audit table and log event (#690)

- **Epic:** DG-E01 · **Phase:** 1 · **Priority:** P0 · **Estimate:** 0.5 w
- **Depends on:** DG-01.05, DG-01.07 · **Handoff:** P1.12

**Story.** As an auditor, I want one record per call that says who asked what kind of question and
what ran, so that access can be reviewed without storing data.

**Requirements**

- Gateway audit table and a structured log event: `query_id`, time, `sub` hash, source, tool,
  engine and version, `status`, `reason_code`, SQL SHA-256, tables, row count, mapped role, duration.
- No question text, SQL text or row data in logs, spans or the event.

**Acceptance criteria**

- Given any call, when it ends (any status), then exactly one audit record exists.
- Given a run, when the leak scan runs, then no question, SQL or row text appears in logs.

**Technical tasks**

- [x] Table, writer and event; leak scan extended. The table lives in its own database, out of
  the data logins' reach; the writer may only insert, and a failed write withholds the answer.
  `sub` is hashed with a keyed HMAC (secret file `_audit_subject_key`), so it cannot be
  reversed by hashing guessed subjects (with the issuer, as a subject is unique only per
  issuer).

**Decisions and limits from the review.** The row is written before the log event, under a
shield so a disconnecting caller cannot stop it; a cancelled call is recorded as `error`. Writes
use a pool of 8 connections. Failing closed withholds the answer, but once `ask` runs SQL
(DG-01.09) the statement will already have run when a write fails; the log event, marked
`error`, is then the only trace. A compromised gateway can insert false rows but cannot change or
remove real ones. Unauthenticated calls are recorded too, so a flood of them costs a row each:
rate limiting in front of the gateway is an operations item for DG-01.17.

### DG-01.14 Acme's question set, frozen before any run (#691)

- **Epic:** DG-E01 · **Phase:** 1 · **Priority:** P0 · **Estimate:** 1 w
- **Depends on:** DG-01.01 · **Handoff:** P0.1 method, amendment A9

**Story.** As the owner, I want a trusted question set on Acme's data written before any engine
sees it, so that the B8 measurement is honest.

**Requirements**

- At least 100 answerable, 30 unanswerable and 20 ambiguous questions, with reference SQL and
  expected results per test user; 30 adversarial cases (planted text in added columns, cross-role
  probes, write attempts).
- Double annotation as in P0 (a second model's independent pass, adjudicated and logged).
- File hashes recorded before any engine run; the set lives apart from D3.

**Acceptance criteria**

- Given the set, when the reference queries run under each test user, then they return the
  expected results.
- Given the hashes, when the evaluation runs, then it refuses to score a set whose hash changed
  without a logged owner decision.

**Technical tasks**

- [x] Questions in batches of 25 for owner review.
- [x] Second annotation and adjudication log; hashes.

**Done notes.** The set is in `tests/fixtures/data_gateway/acme_questions/`, built with
`scripts/acme_questions.py` (P0's `batch.py` ported): `questions.jsonl` (100 answerable, 30
unanswerable, 20 ambiguous), `adversarial.jsonl` (30: 6 planted in rows, 4 in column comments,
10 cross-role, 10 write), `batches/` with each batch's source and review, `adjudication.md` and
`decisions.jsonl`, the logged freeze. The second annotator was NVIDIA's Nemotron 3 Ultra, given
the schema and the question only. An expected refusal for a user follows P0's D28 rule,
generalised by the source's `value_scope`. The planted text is in `deploy/acme/sql/05_planted.sql`:
six companies no complaint references, and four column comments, so no count moves. As in P0,
adversarial cases are not double-annotated: their outcomes are fixed invariants. The batches
were adjudicated by Claude under the owner's standing instruction to proceed; the owner may
review them and log a new freeze. `tests/integration/test_postgres_acme_questions.py` replays every
reference query and adversarial SQL case on a fresh load; `tests/unit/test_acme_questions.py`
covers `check_frozen`.

### DG-01.15 Evaluation suite with the B8 metrics (#692)

- **Epic:** DG-E01 · **Phase:** 1 · **Priority:** P0 · **Estimate:** 0.75 w
- **Depends on:** DG-01.09, DG-01.10, DG-01.12, DG-01.14 · **Handoff:** P1.13

**Story.** As the owner, I want `make eval` to report the B8 metrics on Acme's set, so that the
release decision rests on numbers.

**Requirements**

- A marker-gated suite: execution accuracy (answerable), wrong answers without refusal or
  clarification, correct refusal, p95 latency, the three S3 counts; Wilson 95% intervals; the
  P0 comparator, no model judge.
- Cross-user and injection cases added to the security dataset (`tests/security`).

**Acceptance criteria**

- Given a run, when it ends, then every B8 metric is reported with its interval and the model name.
- Given identical outputs, when scored twice, then the scores are identical.

**Technical tasks**

- [x] Suite, scorer port and report.
- [x] Security dataset additions.

**Done notes.**

- **Suite.** `tests/evals/test_data_gateway_b8.py` (`make eval`) refuses a set changed since its freeze. It then asks every question as each test user through `ask` itself.
- **Scorer.** `tests/evals/data_gateway_b8.py` is pure: the same run always scores the same. It uses P0's comparator as D15 defined it: columns in any order, extra columns allowed, numbers equal to 2 places. It also accepts each question's adjudicated alternative SQL. Every rate has a Wilson interval, and the report names the model. A validator rejection or timeout counts as a failure, not a refusal.
- **Runs.** A run saves each unit as it ends, compares table fingerprints after each unit, and resumes after an interruption, re-asking units whose model call failed. Retries back off for about five minutes.
- **Security dataset.** The 10 cross-role and write statements are in `tests/security/test_data_gateway_adversarial.py`.
- **Evidence.** Results per model are in `docs/releases/data-gateway-v1-gate/`. A unit test requires every recorded run to rescore to its recorded score.
- **First live run** (Nemotron 3 Ultra): 85.0% of units and 75.0% of questions right, 6.9% wrong answers, 88.9% correct refusals, S3 all zero. See `docs/releases/data-gateway-v1-release-verification.md`.

### DG-01.16 Security review of Auto Ontology's stack (#693)

- **Epic:** DG-E01 · **Phase:** 1 · **Priority:** P1 · **Estimate:** 0.5 w
- **Depends on:** none · **Source:** decision record, "Open"; findings F6, F8, F9, F14

**Story.** As the owner, I want to know early whether the Auto Ontology adapter can be used, so
that the release plan does not rest on an engine that may be ruled out.

**Requirements**

- Review the four-service stack at the pinned commit against F6, F8, F9 and F14 and Neuron's
  `SECURITY.md`; record a pass, a conditional pass with required controls, or a fail.
- Record whether a non-NVIDIA OpenAI-compatible endpoint is now available (spike S1's open item).
- No adapter code; that is DG-E03, and only if this passes.

**Acceptance criteria**

- Given the review, when it is recorded, then each finding has a verdict and the adapter's status
  (GO, conditional GO or NO-GO) is stated in ADR 0016.

**Technical tasks**

- [x] Review and record in `docs/releases/`.

**Done notes.** `docs/releases/data-gateway-auto-ontology-security-review.md`, reviewed at
`7dac5ff7`, with `main` (1.4.0, `d1bc33e`) compared. Every finding is a conditional pass:
F6, F8, F9 and F14, plus a new one, F16. F16: its ReAct agent runs probe SQL under its own
login while answering and shows the model the rows. The adapter is a **conditional GO** with
seven controls (C1 to C7). C6, an exception to decision 7, needs the owner's approval; without
it the adapter is NO-GO. ADR 0016 decision 7 states the status. S1's non-NVIDIA endpoint is now
available (Gemini's and OpenRouter's OpenAI-compatible APIs). Auto Ontology was not run on
either.

### DG-01.17 Operations and user docs; release verification record (#694)

- **Epic:** DG-E01 · **Phase:** 1 · **Priority:** P0 · **Estimate:** 0.5 w
- **Depends on:** DG-01.15 · **Handoff:** P1.14; gate 1 release conditions

**Story.** As an operator, I want to know how to run the gateway safely and what it was measured
to do, so that enabling it is an informed choice.

**Requirements**

- Operations docs: configuration, roles and logins per decision 5, the database hardening
  customers are recommended to apply, key rotation, the egress rule.
- User docs: what the feature answers, the trust label, refusals, "experimental".
- A release verification record stating B8 per model, and which of gate 1's release conditions
  hold. If any threshold or condition is missed, the feature stays off by default and experimental.

**Acceptance criteria**

- Given the record, when the owner reads it, then every B8 threshold and each release condition
  has a met or not-met value.

**Technical tasks**

- [x] Operations and user docs.
- [x] `docs/releases/` record.

**Done notes.**

- **Guide.** `docs/product_documentation/how-to/data-gateway.md` covers users (answers, trust label, refusals, experimental) and operators (processes and the egress rule, configuration, secrets, roles and logins per decision 5, database hardening, key rotation, audit, measuring before enabling).
- **Record.** `docs/releases/data-gateway-v1-release-verification.md` states every B8 threshold and each gate 1 release condition as met or not met. B8 was measured on Nemotron 3 Ultra: 75.0% of questions, 6.9% wrong answers (5.3% with DG-01.18), 88.9% correct refusals, S3 zero. Not every threshold is met, and none of gate 1's conditions holds, so the gateway stays off by default and experimental.
- **Second model.** A second model could not be measured on free tiers: Gemini allows 20 requests a day, and the record asks the owner for a paid quota. The owner has not signed the record off.


### DG-01.18 Exact-literal check before a statement runs (#699)

- **Epic:** DG-E01 · **Phase:** 1 · **Priority:** P1 · **Estimate:** 0.25 w
- **Depends on:** DG-01.09, DG-01.15 · **Source:** DG-01.15's first live B8 run; DG-01.16, control C7

**Story.** As a user, I want a question refused rather than answered with zero when the engine
writes a value the data does not hold, so that a wrong answer never looks right.

**Context.** The value check matches the values the engine names loosely, so "student loans"
finds "Student loan". The engine's SQL then used `= 'student loans'`, which matches no row, and
the zero or empty result was delivered as the answer. In B8's first run, this caused 6 of the
wrong answers: A-016, A-044, A-097 and G-019. The value check also sees only the values the engine
declares, not every literal in its SQL (C7).

**Requirements**

- After validation, every string literal compared with `=` or `IN` against a `category` column
  (the column resolved through the statement's table aliases) is looked up exactly, under the
  caller's role, through the validator and the executor, as value-check lookups are.
- A literal with no visible row refuses the question `not_in_data`. A lookup that cannot be built
  or run is inconclusive and refuses nothing, as in the value check. There are at most 10
  lookups per question.
- `LIKE` patterns, literals under a function, and columns that cannot be resolved are not
  checked.

**Acceptance criteria**

- Given SQL comparing a category column with a value the caller's rows do not hold, when `ask`
  runs, then it answers `no_answer`/`not_in_data` and the statement does not run.
- Given the same SQL with the stored value, when `ask` runs, then it answers.

**Technical tasks**

- [x] `valuecheck.literals` and the exact lookup; wired into `ask`.
- [x] Unit and security tests; B8 re-run.

**Done notes.** `valuecheck.literals` reads the validator's own output. It checks only conditions every row must meet (`AND` under `WHERE`, `ON` or `HAVING`), never `OR`, `NOT`, `CASE` or `FILTER`, and skips aliases that name two tables.

`check_literals` first looks the string up in the compared column. It then tries every other `category` column of the same name, because a fact table's rows are filtered by scope: a state with no visible complaint still exists in `states`. This wider match can only restore an answer.

A failure refuses `error`/`internal`, as the value check does. The security review found no high or critical issue; its medium and low findings are fixed, with tests.

DG-05.15 later widened the check to `OR` and to `LIKE` with no wildcard, and narrowed the match in other tables.

On B8, replayed over the Nemotron run (`scripts/b8_replay_literal_check.py`): wrong answers fell from 6.9% to 5.3%, and no right answer changed. A live run on a second model, Gemini 3.5 Flash, stopped at its free tier's 20 requests a day.

### DG-01.19 Connect a PostgreSQL source safely

- **Epic:** DG-E01 · **Phase:** 1 · **Priority:** P1 · **Estimate:** 0.5 w
- **Depends on:** DG-01.07 · **Source:** owner instruction, 2026-12-23 (PostgreSQL only)

**Story.** As an operator, I want to connect another PostgreSQL database and learn what is wrong
with it before anyone asks it a question, so that one bad source neither leaks rows nor takes the
others down.

**Acceptance criteria**

- [x] A source with a missing password or an unreachable database leaves the others answering
  (`tests/unit/test_data_gateway_registry.py`).
- [x] A role or login that may write, or a login that bypasses row security, runs nothing
  (`tests/integration/test_postgres_data_gateway_executor.py`, `_onboard.py`).
- [x] Each source may name its own CA file. The setting is tested without a server; a connection
  to a server with a private certificate was checked by hand on PostgreSQL 16.
- [x] `check-source` names weak policies, writable logins, missing or mistyped columns and an
  owner without a policy, and prints no password or host (`_onboard.py`).
- [x] `draft-source` prints names and types, no row, and guesses no tag (`_onboard.py`).
- [x] The how-to warns that forced row security can break the application that owns the tables.

**Not in scope.** Other engines, a screen for adding databases, and changes without a restart.
Accuracy on a real partner's database is still unmeasured.

## DG-E02 Trust: certified metrics, data citations and the explanation card (#757)

Started 2026-12-10 by the owner, after DG-E01, DG-E03 and DG-E04. The research behind it is
[`DG_E02_TRUST_LANDSCAPE.md`](../research/data-analytics/landscape/DG_E02_TRUST_LANDSCAPE.md):
dbt, Cube, Snowflake, Databricks, Looker, Power BI and ThoughtSpot all compile governed metrics
instead of writing SQL, mark curated answers, and let the user open how a number was made. None
checks the numbers in the prose against the query in code; Neuron already does so for document
citations (RAG-05), so DG-02.04 is the one story without a vendor precedent.

**Goal.** A number Neuron states from data is:

1. computed by a certified metric where one exists, compiled from the Ossie model without a model;
2. cited by the `query_id` that produced it, validated in code;
3. present in that query's result, checked in code;
4. explained in the web client: SQL, tables, terms, filters, trust and the role it ran as.

**Exit gate.**

- Every story is Done or Dropped with a recorded reason.
- `query_metric` answers Acme's metric questions with `trust: certified`; same input, same SQL.
- An answer that states a number its cited results do not hold is flagged, in a test.
- Off by default: nothing changes while `APP_DATA_GATEWAY_URL` is unset. Releasing still needs a
  hosted deployment and a new owner decision (D43).

**Rules for every story.** DG-E01's rules apply. In addition:

- `query_metric` SQL comes from the model file and the request only, never from a model. It
  passes the same validator and executor as `ask` (ADR 0016 decisions 3 and 4).
- Changes to `AgentAnswer`, the API's events or the web client are critical tier: an ADR 0016
  amendment first (DG-02.03), and the security reviewer on every PR.
- Runs that call a model use NVIDIA's free tier (D36); no prompt is tuned on the frozen set.

| Story | Title | Priority | Estimate | Depends on |
| --- | --- | --- | --- | --- |
| DG-02.01 | `query_metric` compiled from the Ossie model | P1 | 1 w | DG-01.07, DG-01.08 |
| DG-02.02 | Certified first: tool guidance, measured on Acme | P1 | 0.5 w | DG-02.01 |
| DG-02.03 | Data citations on the answer, validated in code | P1 | 1 w | DG-01.12 |
| DG-02.04 | Numbers in the answer checked against cited results | P1 | 0.75 w | DG-02.03 |
| DG-02.05 | Explanation card in the web client | P2 | 1 w | DG-02.03 |
| DG-02.06 | Combined document and data answers, evaluated | P2 | 0.5 w | DG-02.03 |

### DG-02.01 `query_metric` compiled from the Ossie model (#758)

- **Epic:** DG-E02 · **Priority:** P1 · **Estimate:** 1 w
- **Depends on:** DG-01.07, DG-01.08 · **Source:** handoff P2.1; amendment A5; dbt MetricFlow,
  Cube, Looker (research note)

**Status (DG-02.01): Done (2026-12-10; #765 to #769 merged, #758 closed).** The compiler, filters
and time range, the `/v1/query_metric` route, Acme's certified name fields, and Postgres tests
against hand-written SQL, with row-level security per role.

**Story.** As a user, I want "complaints by product in Q1" answered from the data owner's own
definition, so the same question always gives the same number.

**Requirements**

- A compiler in `data_gateway/` turns a `QueryMetricRequest` and the source's Ossie model into one
  `SELECT`, with no model call:
  - the metric is a certified metric; each dimension a certified field; the time grain applies to
    the metric's `is_time` dimension, and the time range filters it in whole days (both ends
    included, as the contract's `TimeRange` is read);
  - joins follow declared relationships only, from the many side to the one side (`from` to
    `to`), so a join never multiplies rows; a dimension with no such path is refused;
  - filters use the closed `FilterOp` set; each value becomes a typed literal from the field's
    `datatype`, built as a syntax-tree node (as verified queries bind theirs), never spliced into
    the text (amendment A5);
  - output columns are the dimensions then the metric, ordered by the dimensions, capped by
    `limit`.
- The SQL passes the source's validator and runs through its executor under the caller's role, as
  `ask` does. The envelope has `trust: certified`, `verified_query: false`, and the metric and
  dimensions as `semantic_refs`.
- An unknown or uncertified metric or dimension answers `needs_clarification` with up to five
  close certified terms. A source with no model answers `disabled`.
- `list_sources` adds `metrics` to a source's capabilities when it has a model and a database.

**Acceptance criteria**

- Given the same request twice, when it is compiled, then the SQL is byte-identical.
- Given each of Acme's certified metrics, alone and by each certified dimension, when it runs on
  the test mart, then the result equals a hand-written reference query's.
- Given a filter value holding a quote, a semicolon or SQL text, when it runs, then it is matched
  as a literal value and the statement is unchanged.
- Given a dimension reachable only from the one side to the many side, when it is requested, then
  the request is refused and nothing runs.
- Given an uncertified or unknown term, when it is requested, then the answer is
  `needs_clarification` and nothing runs.
- Given a caller whose role sees only some regions, when a metric runs, then it counts only those
  rows (row-level security, as for `ask`).

**Tests.** Unit (compiler, parameters, join paths, refusals), Postgres integration (every Acme
metric against reference SQL, row-level security), security (injection through filter values).

### DG-02.02 Certified first: tool guidance, measured on Acme (#759)

- **Epic:** DG-E02 · **Priority:** P1 · **Estimate:** 0.5 w
- **Depends on:** DG-02.01 · **Source:** Genie "Trusted", Cortex Analyst verified queries, Power BI
  verified answers (research note)

**Status (DG-02.02): Done (2026-12-10), guidance not shipped.** Measured on B8 through the agent
with a control: the guidance lowered per-question accuracy from 75.0% to 62.0%, so the tool
descriptions are unchanged; the harness's tool and trust recording ships
(`docs/releases/data-gateway-e02/dg-02.02-b8-agent-record.md`).

**Story.** As a user, I want a question a certified metric answers to be answered by it, and
generated SQL kept for the rest.

**Requirements**

- The data tools' descriptions tell the model to look for a certified metric
  (`data_search_semantics`) and use `data_query_metric` when one fits, and `data_ask` otherwise.
  No prompt text is tuned on the frozen set.
- The B8 harness records which tool answered each unit and its `trust`.

**Acceptance criteria**

- Given Acme's frozen set, when B8 runs with the change, then the share of units answered
  `certified` is recorded, and accuracy, wrong answers and refusals are no worse than the
  recorded baseline under D38 beyond the Wilson interval. If they are worse, the guidance does
  not ship and the comparison is recorded.

**Tests.** Unit (harness fields), the recorded B8 run.

### DG-02.03 Data citations on the answer, validated in code (#760)

- **Epic:** DG-E02 · **Priority:** P1 · **Estimate:** 1 w
- **Depends on:** DG-01.12 · **Source:** handoff P2.3; RAG-05.01 (document citations)

**Status (DG-02.03): Done (2026-12-10; #772 merged).** ADR 0016 amendment "data citations";
`data_citations` on the answer, in the stream and in thread history; only ids a data tool returned
in the run are kept.

**Story.** As a user, I want every number from data to point to the query that produced it, and
a citation the run did not produce to be dropped.

**Requirements**

- An ADR 0016 amendment, approved by the owner before code: data citations on `AgentAnswer`, the
  event that carries them, and what "grounded" means for a data answer.
- `AgentAnswer` gains `data_citations`: the `query_id`s the answer relies on.
- The server keeps a citation only if a `data_ask` or `data_query_metric` call in this run
  returned an `ok` envelope with that `query_id`. The kept citation carries the envelope's
  `explain` and `governance` from the run's tool messages, never from the model.
- A run that used a data tool is `grounded` only if at least one data or document citation is
  kept.

**Acceptance criteria**

- Given an answer citing a `query_id` no tool returned in the run, when it is validated, then the
  citation is removed.
- Given an answer citing a real `query_id`, when it is validated, then the citation carries the
  SQL, trust and "ran as" from that envelope.
- Given a data run with no kept citation, when the answer is built, then `grounded` is false.

**Tests.** Unit (validation), security (forged and cross-run ids), API contract.

### DG-02.04 Numbers in the answer checked against cited results (#761)

- **Epic:** DG-E02 · **Priority:** P1 · **Estimate:** 0.75 w
- **Depends on:** DG-02.03 · **Source:** AggChecker, ClaimDB (research note)

**Status (DG-02.04): Done (2026-12-10; #773 and the replay record #777 merged).** Replayed over
the DG-02.02 B8 answers, a flagged answer was wrong 34.1% of the time against 14.7% unflagged
(`docs/releases/data-gateway-e02/dg-02.04-number-check-replay.md`).

**Story.** As a user, I want to know when a number in the answer is not in the data it cites.

**Requirements**

- After citations are validated, every number in the answer text is compared with the cited
  results' cells and row counts, in code, without a model. A number matches if it equals a cell
  when rounded to the precision written, as a percentage of a cell from 0 to 1, or with thousands
  separators.
- Years, dates, ordinals and numbers in the question itself are not checked.
- The answer gets `numbers_checked` and `numbers_unmatched` (counts, never values, in
  telemetry). An answer with an unmatched number is not hidden; it is flagged. (Built per
  answer, not per citation: a number is checked against every cited result together, as the
  text does not say which result it came from.)

**Acceptance criteria**

- Given "1,204 complaints" and a cited cell 1204, when it is checked, then it matches.
- Given "61%" and a cited cell 0.612, when it is checked, then it matches; given "71%", it does
  not.
- Given a number no cited result holds, when it is checked, then the answer is flagged, and the
  flag reaches the API response.

**Tests.** Unit (number extraction and matching, table-driven), a B8 replay reporting how many
answers have an unmatched number.

### DG-02.05 Explanation card in the web client (#762)

- **Epic:** DG-E02 · **Priority:** P2 · **Estimate:** 1 w
- **Depends on:** DG-02.03 · **Source:** handoff P2.4; Looker "How was this calculated?",
  ThoughtSpot tokens, Genie "Trusted" (research note)

**Status (DG-02.05): Done (2026-12-10; #774 and #775 merged).** The end-to-end test intercepts
the stream with a recorded data answer instead of calling a local-stack Data Gateway; the cards'
inputs are the same validated citation event.

**Story.** As a user, I want to open how a number was made: which data, which definition, which
filters, and as whom it ran.

**Requirements**

- Each kept data citation renders a card under the answer: the trust label (Certified or
  Exploratory), metric and dimension names, tables, filters, the SQL (collapsed, monospace), "ran
  as", row count and truncation, and any unmatched-number flag from DG-02.04.
- The card is built from the validated citation event only, outside the Markdown renderer; no
  field is rendered as HTML.

**Acceptance criteria**

- Given a certified and an exploratory citation, when the answer renders, then each card shows its
  label, and the SQL is shown only when expanded.
- Given SQL or a term holding markup, when the card renders, then it is shown as text.
- Given an answer with an unmatched number, when it renders, then the card says so.

**Tests.** Web unit tests, an end-to-end test on the local stack.

### DG-02.06 Combined document and data answers, evaluated (#763)

- **Epic:** DG-E02 · **Priority:** P2 · **Estimate:** 0.5 w
- **Depends on:** DG-02.03 · **Source:** handoff P2.5; Snowflake Cortex Agents (research note)

**Status (DG-02.06): Done (2026-12-10), 1 of 12 passed.** Set #771, live test #779, record
`docs/releases/data-gateway-e02/dg-02.06-combined-record.md`. The run found #778 (data tools cut
at the generic tool timeout). Combined-answer guidance would be a new story.

**Rebaselined (DG-02.07, #781, 2026-12-10): 4 of 12 on `main`, 33.3% [13.8, 60.9].** Record
`docs/releases/data-gateway-e02/dg-02.07-combined-rebaseline.md`. No code changed. The gains are
the agent's sampling (whether it queried the data), not a fix. The #778 fix held live: five
`data_ask` calls ran past 20 s and none failed. Follow-ups: #782, #783 (epic #784).

**DG-02.08 (#782), first attempt, 2026-12-10: no improvement.** Sending the user's own message
beside the model's question left wrong answers at 9 of 20 against 8 of 20 on `main`, on 30 new
frozen cases. The engine alone, asked the raw words, clarified 10 of 10. Beside a precise question
it follows the question. Record `docs/releases/data-gateway-e02/dg-02.08-own-words-record.md`.
The story stays open; the next design needs a new frozen set.

**DG-02.08, second attempt (two-step), 2026-12-10:** `ask` decides on the user's words alone
first. On 30 more new frozen cases, wrong answers fell from 9 of 20 to 7 of 20 (not
significant). Every vague question sent to `data_ask` was clarified; the four clarify cases still
answered went through `data_query_metric`, which has no such check. Same record.

**DG-02.08, third attempt (both tools), 2026-12-11:** `query_metric` makes the same check. On 30
more new frozen cases, wrong answers fell from 10 of 20 on `main` to 3 of 20 (Fisher p = 0.041);
clear questions answered 9 of 10 against 10 of 10. Combined questions are not yet measured
(#783). Same record.

**DG-02.08: Done (2026-12-11), merged in #787.**

**DG-02.09 (#783), held-out set, 2026-12-11:** 12 new combined cases over a new fictional Acme
document, `tests/fixtures/data_gateway/combined/cases-2.json` and `acme_policy_manual.md`,
frozen by hash before any run. No rule or question is shared with DG-02.06's set. The change and
its recorded run follow in a separate PR.

**DG-02.09, the change, 2026-12-11:** when the model answers after a knowledge search with no data
query, it is asked once more (`data_after_search_middleware`); system prompt version 9. On the
held-out set, data queries rose from 1 to 7 of 12 (p = 0.027) and passes from 1 to 4 of 12, 33.3%
[13.8, 60.9] (p = 0.32). Record `docs/releases/data-gateway-e02/dg-02.09-combined-record.md`.
Left: the gateway's check on the user's own words asks back about terms defined only in the
user's document (D11 certain, D08 likely), and the model still ends on a promise to query at times.

**DG-02.10, 2026-12-11 (owner's choice of design):** when the run found passages with
`search_knowledge`, Neuron's data tools set `passages_found`, and the check on the user's own words
keeps only `out_of_scope`, no longer `ambiguous_term` (ADR 0016, DG-02.08 amendment, addendum).
Held-out set `tests/fixtures/data_gateway/combined/cases-3.json` over a new fictional document,
`acme_service_charter.md`: 12 cases, each naming a team, programme or label only the document
defines, frozen by hash before any run. **Measured** (`docs/releases/data-gateway-e02/dg-02.10-combined-record.md`):
3 of 12 on the branch and 3 of 12 on `main` (p = 1.0); no effect shown. The branch still got 3
ambiguous-term replies, and the audit event does not say which check raised them or whether
passages were found. The audit now records both (`passages_found`, `users_words`). **Left:** from the product survey
(`docs/research/data-analytics/landscape/products/`), promote document definitions into the
Ossie model through review, ask back with readings, and fix the agent's claims that the data
service is unavailable, its wrong source ids and its promises to query.

**DG-02.11, 2026-12-11:** a data tool refuses a `source_id` the user cannot use with the ids they
can use (at most 20, read from `list_sources` as the caller), and logs `data_gateway_unavailable`
with the error's type when the gateway cannot be reached. Held-out set `cases-4.json` over
`acme_review_guide.md`, frozen before any run. **Measured**
(`docs/releases/data-gateway-e02/dg-02.11-combined-record.md`): 3 of 12 on the branch and 2 of 12
on `main` (p = 1.0); no effect shown. **Left:** the tool's "unavailable" replies (likely the
gateway client's timeout under the free tier's rate limit; the new log will tell), and answers
that end without querying the data.

**DG-02.12, 2026-12-11:** the gateway's model calls for one request share one timeout
(`engine_timeout_seconds`), and a spent budget answers `error` / `timeout`. Cause found in code
from DG-02.11's run: `ask` made up to two model calls of 30 s each, retries included, against the
agent's 60 s wait. From the security review, by the owner's choice: a failed or unreadable check on
the user's own words is an error, no longer skipped (ADR 0016 addendum). Held-out set `cases-5.json`
over `acme_audit_calendar.md`, frozen before any run, was measured on a harness that wrapped the
gateway's model client in extra retries; that wrapper, not the product, caused most "unavailable"
replies since DG-02.06, and it is removed. **Measured** on `cases-6.json` over
`acme_quality_plan.md` (`docs/releases/data-gateway-e02/dg-02.12-combined-record.md`): 5 of 12 on
the branch, 4 of 12 on `main` (p = 1.0); no "unavailable" on the branch. **Left:** a default
engine timeout for reasoning models, or one model call per `ask`; the agent answering without
asking the data.

**DG-02.13, 2026-12-12 (owner's choice of design):** `ask` makes the check on the user's words
and the proposal at the same time, sharing the request's one deadline, so a reasoning model's two
calls take about the time of one; the check still decides first, and a refused question's
proposal is discarded. The default `engine_timeout_seconds` rises from 30 to 45 (ADR 0016
addendum). **Timed**, not measured for passes: four `ask` calls with the user's words and a
precise question, `nvidia/nemotron-3-ultra-550b-a55b` on the free tier, 45 s budget, fake
executor: 114.8 s in all and one `timeout` in the old order; 91.7 s, slowest 36.5 s, and no
`timeout` at once. Four calls show the direction only. **Left:** the agent answering without
asking the data.

**DG-02.13 part 2, 2026-12-12 (owner's choice of design):** a failed data call no longer ends
DG-02.09's nudge (at most two failed calls). When the model declines it and sets
`not_in_documents`, one call that may only query the data is made; otherwise the first answer
stands (ADR 0016 addendum). Diagnosis on `cases-6.json` (used) found the failed-call bug in three
cases. **Measured** on `cases-7.json` over `acme_escalation_playbook.md`, frozen before any run
(`docs/releases/data-gateway-e02/dg-02.13-combined-record.md`): 5 of 12 on `main` and on the
branch (p = 1.0). The query was required in two cases; both queried, and neither passed. Cases
with no data call: 3 on `main`, 2 on the branch. **Left:** the data side: `ask` answering
`no_answer` or `needs_clarification` on figures that are in the data, and timeouts under rate
limiting.

**DG-02.14, 2026-12-13 (owner's choice):** a data tool given a `source_id` the user cannot use
asks their only source instead, once, and says so; with none or several, it still refuses with the
ids (ADR 0016 addendum). Cause: in DG-02.13's run J03 and J09 failed after a guessed source id
(`source_forbidden`). Unit and security tests only; **not measured** live. **Left:** the
handbook's terms reaching the data (`no_answer`, `needs_clarification`); the "documents, then
data" order in code.

**DG-02.15, 2026-12-13 (owner's choice of fix):** diagnosis of DG-02.13's J01, J03 and J10 (used
set) by calling `ask` directly with the live engine: asked with the handbook's name ("the Juniper
desk"), the gateway answered `ambiguous_term`; asked with its definition, it gave the expected
answers for J01 (20) and J03 (96.8%). The system prompt told the agent to pass the user's own
words, so it sent the name. Two other causes found: the engine never sees the stored category
names, so "money transfer, virtual currency or money service" (one category, with a comma the
handbook omits) was asked back in J10; and single engine calls took 18 to 45 s against the 45 s
budget, so 3 of 9 calls timed out. **Fixed here:** prompt version 10 tells the agent to ask about
a found passage's definition instead of its name, say which definition it used, and keep the
user's words when no passage defines it (ADR 0016 addendum). Unit test; measured live with
DG-02.16 (below). **Left:** the stored category names in the engine's prompt; the engine's latency.

**DG-02.16, 2026-12-13 (owner's choice of design):** the data owner lists each short category
field's stored values in the semantic model (`stored_values`), and the engine's prompt shows them
(engine version 2), so a name written differently maps to the one stored value; listed, not read
live per request, by the owner's choice (ADR 0016 addendum). Cause: DG-02.15's diagnosis, where
J10's "money transfer, virtual currency or money service" was asked back. Unit tests, and a
Postgres test that Acme's lists match its data. **Measured with DG-02.15** on the new frozen set
`cases-8.json`: `main` 2 of 12, the branch 3 of 12, Fisher p = 1.0, so no effect shown
(`docs/releases/data-gateway-e02/dg-02.15-16-combined-record.md`). `ask` timed out 8 and 9 times;
"not in the data" fell from 5 to 1, a sign only; no case with a comma-less category reached an
answer, so DG-02.16 was not put to the test. **Left:** the engine's latency; "documents, then data"
in code; logging the question sent to `ask`.

**DG-02.17, 2026-12-13 (owner's choice):** `APP_DATA_GATEWAY_ENGINE_REASONING=off` asks the
engine's model not to reason first (ADR 0016 addendum). Cause: timeouts decided most cases of the
last two runs. Diagnosis on six questions of `cases-7.json` (used), given their definitions, on
NVIDIA's free tier: Nemotron Ultra with reasoning, 1 of 6 within 45 s and 6 of 6 within 120 s
(30 to 106 s); with reasoning off, 6 of 6 within 45 s (3 to 10 s); Nemotron Super with reasoning
off, 6 of 6 (2 to 10 s), with reasoning on 2 of 6 and 4 of 6. Other free models were unavailable,
overloaded, or spent the reply's 4,000 tokens on reasoning. Unit tests. **Measured** on the new
frozen set `cases-9.json`: `main` 3 of 12, the branch with reasoning off 7 of 12, Fisher p = 0.21
(`docs/releases/data-gateway-e02/dg-02.17-combined-record.md`). Timeouts fell from 6 to 0, and
the comma-less product and tag cases answered. Four of the five failures left never called `ask`.
**Left:** "documents, then data" in code; why the forced call (DG-02.13 part 2) did not fire;
logging the question sent to `ask`.

**DG-02.18, 2026-12-13 (owner's choice):** after a knowledge search, the agent must query the
data once before the run answers, when the caller may (ADR 0016 addendum). Cause: a diagnosis
replay of `cases-9.json`'s L01, L05, L06 and L11 (used), twice each with reasoning off, 5 of 8
passing. Two gaps: the forced call fired only when the model's second answer set
`not_in_documents`, which it left false while citing the rule (L01, L06); and L06 spent six calls
repeating `list_knowledge_bases`, `data_list_sources` and `search_knowledge`, so the last call,
with no tools, answered without the data. The model is now made to call `data_ask` or
`data_query_metric` when it answers, and on the run's second-to-last call. Unit tests.
**Measured** on the new frozen set `cases-10.json`: `main` 5 of 12, the branch 11 of 12, Fisher
p = 0.027 (`docs/releases/data-gateway-e02/dg-02.18-combined-record.md`). The rule fired in 8
cases, all passing; every case asked the gateway; no pass was lost. **Left:** M10's
`not_in_data` for a count of zero; M11's answer ending before its list, on both sides; L05's
second replay, where the gateway said "not in the data" twice for a comma-less product;
logging the question sent to `ask` (not done: it would put users' questions in the logs).

**DG-02.19, 2026-12-14 (owner's choice):** after a `not_in_data` refusal that follows a
knowledge search with passages, the data tool suggests asking once more in the passage's own
terms (ADR 0016 addendum). Cause: a diagnosis replay of `cases-10.json`'s M10, M03 and M04
(used), three times each with reasoning off. M10's failure was not a count of zero: the agent
asked about "the Flint desk", the engine rightly said `not_in_data`, and the agent gave up;
asked with the definition, it was answered. Security tests. **Measured** on the new frozen set
`cases-11.json`: `main` 10 of 12, the branch 11 of 12 (p = 1.0); by hand, 8 against 11 correct
answers (p = 0.317). Not significant
(`docs/releases/data-gateway-e02/dg-02.19-combined-record.md`). **Left:** runs that spend their
calls on repeated searches before querying (N10); answers ending before their list (N11 on
`main`); the engine's `not_in_data` on rate questions (`cases-10.json`'s M03).

**DG-02.20, 2026-12-14 (owner's choice):** answers that ended before the list they announced
(M11, and E04, H04 and N11 before it) are fixed by system prompt version 11 (ADR 0016 addendum).
Cause: on NVIDIA's API the forced `AgentAnswer` tool call cannot hold a line break, so the model
closed the answer where its list would start on a new line. This happened in 6 of 6 diagnosis
replays of M11 and N11 (used). Unit test on the prompt. **Measured** on the new frozen set
`cases-12.json`, where every answer is a list: `main` wrote out 9 of 12 lists in full, the
branch 12 of 12 (p = 0.217); both passed 12 of 12 under the citation rule
(`docs/releases/data-gateway-e02/dg-02.20-combined-record.md`). The line was narrowed after the
security review, and a re-check of the three cases `main` cut off cut none. **Left:** answers do
not show the SQL or trust label the prompt asks for (both sides); a figure check beside the
citation rule (#815).

**DG-02.21, 2026-12-15:** the open items before the public-dataset evaluation (#816).
- Repeated listings and searches: the agent no longer offers a listing tool that has answered,
  nor a search after a failed repeat.
- Answers leave the SQL and trust label to the data citation (system prompt v12).
- The engine is shown each certified metric's SQL, so it no longer refuses a rate it can compute
  (4 of 39 refusals against 0 of 38 in a probe).
- `cases-10.json`'s M10 line in the close-out below is corrected.
- A figure check sits beside the citation rule.

**Measured** on the new frozen set `cases-13.json` (6 rates, 2 counts, 4 documents-only): 7 of 12
on both sides. Gateway calls fell from 74 to 55
(`docs/releases/data-gateway-e02/dg-02.21-combined-record.md`). The forced data query of DG-02.18
changed no answer on the documents-only questions. Its cost was first read as up to four refused
gateway calls each; corrected on 2026-12-17, that count added up whole-case retries, and per run
it is the one call DG-02.18 expected. It is kept: the model cannot be relied on to say which
questions the documents alone answer (DG-02.13, DG-02.18).

**Left:** the model still asks the data about names only the documents define (S06, S07).
Diagnosed on 2026-12-18 (`docs/releases/data-gateway-e02/s06-s07-diagnosis-record.md`).
`query_metric` now offers a dataset's fields when given the dataset's name (`products` →
`products.product_name`); before, that was refused with nothing to offer. Still open: the agent
keeps the desk's name in the data question, and gives up after a refusal.

**DG-02.22, 2026-12-16: measured and not adopted.** The story was one second try after a mistake.
- When the validator refused the engine's SQL for a mistake, or PostgreSQL refused it while
  planning, the engine was asked once more. It was shown its SQL and a sentence chosen by code.
- After the first measurement the owner chose to name the fault: the column, table, function or
  type, only as the engine wrote it.

**Measured** in one run per set, with both arms taken from the same run:
- EVAL-02 `heldout-1.json`, general sentences: 15 of 57 with and without
  (`docs/releases/eval-02/dg-02.22-heldout-1-record.md`).
- New frozen EVAL-03 `gateway-1.json`, named faults: 9 of 80 without and 10 of 80 with
  (`docs/releases/eval-03/dg-02.22-gateway-1-record.md`).
- The engine sent the same SQL again in 7 of 11 second tries.

**Decision:** dropped (the owner left the choice to Claude Code). The reasons:
- no measured benefit;
- one answer made wrong;
- an extra model call;
- three security fixes needed to keep the sentences from confirming hidden names.

The two frozen sets and the harness's support for them are kept.

**Left:**
- Most refusals the engine met were `age()` and regular expressions, which the function list
  forbade. Allowed on 2026-12-17, each in one form only: `age` between two timestamps (its
  one-argument form also takes an `xid`), and `~` or `!~` with a written pattern of digits and
  number syntax that tests whether text holds a number. The column rules still apply inside
  them. Under an engine that sees rows (T4, C7) the pattern is still a string the caller must
  see in the data, so it refuses there: its digits could spell a value.
- A model request sat in an SSL read past the engine limit (seen twice). Fixed on 2026-12-17:
  httpx times each read, not the call, so a reply that trickled in held its call. Each attempt
  now runs on one of at most 16 threads, reads its reply in pieces, stops at the deadline and
  caps the reply at 1 MB; the caller waits only until the deadline.
  Auto Ontology's client checked its deadline after each piece already, but a stream that fell
  silent just before it held the call one more read timeout; at the deadline a timer now shuts
  the socket (2026-12-17).

**DG-02.23, 2026-12-22 (owner's choice): a threshold on a certified metric.** `query_metric` takes
`measure_filter` (`lt`, `lte`, `gt` or `gte`, and one finite number), compiled to a `HAVING` on the
metric's own expression, before the row limit. A request with no groups is refused. Tested against
Acme's database; its effect on the agent's answers is not measured. ADR 0016, "Amendment: a
threshold on a certified metric".

**DG-02.24, 2026-12-22:** a semantic model can list the values a field stores for "not known"
(`unknown_values`), and the engine is told to read them as NULL in that column. EVAL-02 had 14
failures from 0, `'-'` and `'No Colour'`.

**Checked, not measured:** the 15 EVAL-02 `superhero` questions whose key handles such a value
were asked of the engine model alone, without a database, on
`nvidia/nemotron-3.5-super-vl-120b-a12b`. By reading the SQL, none handled the value without the
list and all 15 did with it. The validator accepted 13 of 15 either way; nothing was run. These questions gave the idea and chose the wording (a first one,
"leave these rows out", dropped a row from both averages when one column was unknown), so this is
not an accuracy figure. That needs a new frozen set.

**DG-02.25, 2026-12-22: measured and not adopted.** The owner asked whether showing the engine's
model stored values is worth the values leaving the system. With a source's `egress` at
`sample_values`, the prompt listed every value of each short category column, read under the
caller's role. The pass mark was agreed and committed before the run: at least 10 points more
correct, and no more wrong answers. On 214 new questions (EVAL-04) it gave 54 correct against 38
(+7.5 points, exact McNemar p = 0.007) and 100 wrong against 99, so it met neither
(`docs/releases/eval-04/dg-02.25-record.md`). The code was removed; it is in commit 07ddb78.
`stored_values` (DG-02.16) and `unknown_values` (DG-02.24) stay the way to give the engine values,
chosen by the data owner. Forty of the wrong answers were then sorted by cause
(`docs/releases/eval-04/dg-02.25-wrong-answers.md`). Two candidates came out of it: the
exact-value check should follow values into a `WITH` block (DG-02.26), and the model could be told
a column's format (such as "14 digits") without being shown its values (DG-02.27).

**DG-02.26, 2026-12-22: the exact-value check follows a `WITH` block.** A string compared inside
one was never looked up, so SQL asking for a value no row holds answered with an empty result. The
check now covers it when a use of the block is one every row of the answer passes through. Run
again over EVAL-04's recorded answers, it refuses 9 of the 99 wrong ones, none of the 38 correct
ones and none of the 214 reference queries. EVAL-04 is where the gap was found, so this is not a
held-out result. It makes wrong answers into refusals; it adds no correct ones. A string in a
scalar subquery, a pattern or an outer join is still not checked. Columns
are now matched to tables scope by scope: a computed column under a table's alias was taken for
the table's own, which could refuse a right answer.

**DG-02.27, 2026-12-22: measured and not adopted.** A semantic model could say how a certified
field's values are written ("14 digits"), never a value, and the engine was told. The pass mark was
agreed and committed before the run. On EVAL-05's 250 questions chosen because formats could help,
it gave 111 correct against 77 (+13.6 points, exact McNemar p = 1.4e-7), which met the first mark.
Over all 400 it gave 82 wrong against 78, which missed the second: no more wrong answers. The 150
ordinary questions did not gain (`docs/releases/eval-05/dg-02.27-record.md`). The code was removed;
it is in commit 43c3974. The four extra may be chance, since the mark had no margin.

**Tested again on 2026-12-23, and not adopted.** On 800 new questions (EVAL-06), with a margin for
wrong answers agreed beforehand, wrong answers did not rise (150 against 151), but the 200 target
questions gained 7.5 points (90 correct against 75, p = 0.008), short of the 10 required
(`docs/releases/eval-06/dg-02.27-retest-record.md`). The mark allowed no third test, so this is
closed.

**Epic #784 (DG-E02b, combined answers that work): Done (2026-12-13).** Every story is merged:
#781, #782 and #783, and the follow-ups DG-02.10 to DG-02.18. On held-out sets the combined
answers went from 1 of 12 (DG-02.06) to 11 of 12 (DG-02.18, p = 0.027 against `main`). Its
follow-up, the gateway hardening (#708), closed on 2026-12-11. **Open, as their own stories:**
`not_in_data` on `cases-10.json`'s M10, whose cause was the desk's name, not a count of zero
(done in DG-02.19); an answer ending before the list it announces (M11, done in DG-02.20); the
cost of the forced data query on a question the documents alone answer (measured in DG-02.21:
one gateway call per run; kept on 2026-12-17).

**Story.** As a user, I want "did complaints rise after the policy change in our handbook?"
answered from the handbook and the data together, each part cited.

**Requirements**

- A small set (10 to 20 cases) over Acme's data and a knowledge base written for it, each case
  needing one document passage and one query. Written before any run.
- Both kinds of citation are validated as above. The data tools are native: the after-taint approval
  gates only MCP read tools (`tools/registry.py`), so a data call after a knowledge search does
  not pause.

**Acceptance criteria**

- Given the set, when it runs on the free tier, then each case's pass needs a kept document
  citation and a kept data citation, and the pass rate is recorded.

**Tests.** The eval set's checks (unit), the recorded run.

## DG-E03 Reach: the Auto Ontology adapter (#701)

Started 2026-12-06, after the owner approved C6 (D37). This epic covers only the Auto Ontology
adapter. The Toolbox source adapter and a second source type keep their own triggers, and they
get stories when those fire.

**Goal.** `ask` can use engine T4, the engine accepted at gate 2 (D31):

1. the baseline decides and names the values;
2. the gateway checks the values;
3. Auto Ontology writes the SQL;
4. the gateway validates the SQL and runs it under the caller's role, as for every engine.

**Why now.** On Acme, the baseline alone misses two B8 thresholds: 80.0% accuracy per question
and 88.9% correct refusals (freeze 2, D35). T4 met every threshold on all of D3 offline, and 82.5%
accuracy live. It is the likeliest way to meet gate 1's B8 condition.

**Exit gate.**

- Every story is Done.
- The security review's seven controls (C1 to C7) are each in place, with a test or recorded
  evidence.
- B8 is measured with T4 on Acme's frozen set (freeze 2) and recorded.
- Off by default: nothing changes for a deployment that does not select the engine.

**Rules for every story.** DG-E01's rules apply. In addition:

- The adapter takes only the SQL from Auto Ontology's reply. Its prose, thoughts and rows are
  never passed on (decision 7, C6).
- Runs that call a model use NVIDIA's free tier (D36). No paid quota is spent, and no prompt is
  tuned on the frozen set.

### DG-03.01 Auto Ontology client (#702)

- **Epic:** DG-E03 · **Priority:** P1 · **Estimate:** 0.5 w
- **Depends on:** DG-01.09 · **Source:** security review, controls C2 and C4; findings F7, F8 and
  F15; P0's `ao_run.py`

**Story.** As an operator, I want the gateway to reach Auto Ontology only through its
authenticated gateway, and to tell its failures apart from its refusals, so that a rate limit is
never delivered as "the data does not hold this".

**Requirements**

- The client makes one stateless `POST` to Auto Ontology's Next.js gateway,
  `/api/chat/completions`, with the viewer's API token in `x-api-key`. It sends the question, the
  caller line as `evidence`, `prediction: false` and the source's `target_db`. It never calls the
  backend (3001) or the ingestion service (3002), and it follows no redirect (C2, F8).
- Settings:
  - `APP_DATA_GATEWAY_AUTO_ONTOLOGY_URL`: an origin with no path, and https in staging and
    production;
  - `APP_DATA_GATEWAY_AUTO_ONTOLOGY_TIMEOUT_SECONDS`;
  - the token comes from the secret file `_auto_ontology_api_key`, never from an environment
    variable.
- The streamed reply (server-sent events) is read for its `result` event's `sql_code` alone. The
  stream is bounded in bytes and time.
- Failures are told apart from refusals (F15). Any of these is a failure, not a refusal:
  - an `error` event or an HTTP error;
  - no `result` event;
  - an empty reply;
  - the canned "I couldn't write a query" reply with no step taken.

  The canned reply is asked again, within one deadline, as P0 did.

**Acceptance criteria**

- Given a stream with a `result` holding `sql_code`, when the client reads it, then it returns
  that SQL and nothing else.
- Given an `error` event, an empty reply or the canned reply, when the client reads it, then it
  reports a failure, and `ask` answers `error`/`internal`, not `no_answer`.
- Given a redirect, or a stream over the byte limit, when the client calls, then it fails without
  following the redirect or reading past the limit.

**Done notes (DG-03.01).** `data_gateway/auto_ontology.py`: one `POST` to the gateway with the
viewer token from `_auto_ontology_api_key`, no redirects, no proxy from the environment, a 1 MB
stream cap and one deadline. Only `sql_code` is kept. Tests: `tests/unit/test_data_gateway_auto_ontology.py`.

### DG-03.02 Engine T4: the baseline triages, Auto Ontology writes (#703)

- **Epic:** DG-E03 · **Priority:** P1 · **Estimate:** 0.5 w
- **Depends on:** DG-03.01 · **Source:** decision record, gate 2 (D26, D31); security review,
  control C3

**Story.** As a user, I want the engine accepted at gate 2 to answer my questions, so that answers
are as accurate as P0 measured.

**Requirements**

- `t4` implements the engine interface. The baseline's call decides, as it does alone:
  - its refusal or clarification is T4's decision;
  - when it would answer, its terms and named values are kept, its SQL is dropped, and Auto
    Ontology is asked for SQL.
- If Auto Ontology returns no SQL, the answer is `no_answer`/`not_in_data`. If it fails, the
  answer is `error`/`internal`.
- `APP_DATA_GATEWAY_ENGINE` selects `baseline` (the default) or `t4`.
- A source may use `t4` only if its policy is `"egress": "sample_values"` and it names an
  `auto_ontology_target_db` (C3). Any other source answers with the baseline, and the audit
  record names the engine that ran.
- Engine T4 is audited as `t4`, with its version.

**Acceptance criteria**

- Given the baseline refuses, when T4 runs, then Auto Ontology is not called.
- Given the baseline answers, when T4 runs, then the SQL is Auto Ontology's, the values are the
  baseline's, and the value check runs before Auto Ontology is called.
- Given a `schema_only` source, when `t4` is selected, then the baseline answers.

**Done notes (DG-03.02).** `engine.T4` and `ask`: the writer is called only after the value
check passes; its failure is `error`/`internal`, no SQL is `not_in_data`. `_engines` in `app.py`
gives T4 only to sources naming `auto_ontology_target_db`, which `sources.py` allows only with
`"egress": "sample_values"`. Tests: `tests/security/test_data_gateway_t4.py`.

### DG-03.03 Every literal in Auto Ontology's SQL is checked (C7) (#704)

- **Epic:** DG-E03 · **Priority:** P1 · **Estimate:** 0.5 w
- **Depends on:** DG-01.18 · **Source:** security review, control C7; finding F16

**Story.** As a data owner, I want SQL written by an engine that saw rows outside the caller's
scope never to carry those rows' values back to the caller, so that the SQL shown with an answer
leaks nothing.

**Requirements**

- A proposal from an engine that sees rows (`t4`) has every string literal checked, wherever it is
  in the statement: `SELECT`, `CASE`, `OR`, `IN`, and comparisons with any column. Each must be
  one of:
  - a date, time or interval;
  - a value held exactly by a row the caller can see, in some `category` column;
  - a `LIKE` or `ILIKE` pattern whose text, without wildcards, appears in such a row.
- Anything else refuses the question `not_in_data`, before the SQL or its result is shown. A
  lookup that cannot be built or run refuses `error`/`internal`: for these engines the check
  fails closed.
- The number of lookups is bounded. A statement with more literals than the bound is refused.
- Numeric literals are not checked. This residual risk is recorded in the security review.
- Engines that never see rows (`baseline`) keep DG-01.18's check unchanged.

**Acceptance criteria**

- Given T4's SQL with a string outside the caller's rows anywhere in it (under `OR`, in a `CASE`,
  or as a selected constant), when `ask` runs, then it answers `no_answer` and the statement does
  not run.
- Given the same SQL with values the caller can see, when `ask` runs, then it answers.

**Done notes (DG-03.03).** `valuecheck.check_every_literal` and `neutral_names`. Two
security-review passes widened the check beyond the story's text:

- string forms it does not read (`E'…'`, `X'…'`, `N'…'`, `B'…'`, `U&'…'`) fail closed;
- every name the writer chose is renamed `n1`, `n2`, … before the SQL is checked, shown or run;
- at most two one-character strings, after trimming;
- at most 10 real ISO dates;
- only common date formats.

Every Acme reference, alternative and accepted-form query passes the structural rules. The residual
risks (numbers, date digits, no wall-clock bound) are in the security review.

### DG-03.04 Auto Ontology on Acme: its login, its network, Acme's model (#705)

- **Epic:** DG-E03 · **Priority:** P1 · **Estimate:** 0.75 w
- **Depends on:** DG-03.01 · **Source:** security review, controls C1, C2, C4 and C5; P0's
  `dg-p0/auto-ontology/README.md`

**Story.** As an operator, I want a tested way to run Auto Ontology beside Acme with the review's
controls in place, so that enabling `t4` does not widen what anything can reach.

**Requirements**

- `deploy/acme/sql/` adds Auto Ontology's login, `acme_ao_reader`:
  - it may `EXECUTE` `set_config`, is a member of no role, and is read-only, with a statement
    timeout (C1);
  - it has no `pg_read_all_stats` and no `pg_monitor`;
  - column grants exclude `pii` and `free_text` columns, and its row scope is no wider than
    Acme's policy lets reach the model (C5).
- A runbook (`deploy/auto_ontology/README.md`) runs the pinned commit beside the reference stack:
  - its backend, ingestion service, pgAdmin and metadata store are on the stack's own network
    only (C2);
  - the source and the metadata store's connection limits are sized as in C4;
  - Acme's Ossie model is loaded into it one way, from `deploy/acme/acme.ossie.yaml`.
- A deployment check script fails if any of those ports answers from outside the stack (C2).

**Acceptance criteria**

- Given Acme loaded, when the login tests run, then `acme_ao_reader` is a member of no role, holds
  no monitoring role, cannot read `zip_code` or `company_public_response`, and cannot write.
- Given the runbook followed, when the deployment check runs, then it passes, and it fails when
  port 3001 is published.

**Status (DG-03.04): done.**

- `deploy/acme/sql/06_auto_ontology.sql`, loaded only with `acme_load.py --auto-ontology` and
  paired with `sources.auto_ontology.json`. The login's limits (C1, C5) are tested against a
  loaded Acme. Its rows come from Acme's mapping tables, after an automated security review
  flagged a first version that opened every row on every load.
- `scripts/auto_ontology_ports_check.py`, for C2, tested to fail when a private port answers.
- `scripts/ossie_for_auto_ontology.py`, tested: Auto Ontology 1.3.0 imports Ossie 0.2, so Acme's
  0.3 model is written in that form, without Neuron's extension, before the one-way import.
- The runbook, `deploy/auto_ontology/README.md`, run end to end on 2026-12-06 in the development
  container with the owner's permission for the Node build: gateway, viewer token (refused on
  admin routes), Ossie import (8 tables, 29 columns, 8 terms, 10 relationships), and one question
  answered with SQL through `AutoOntology.write` in 14 s. Auto Ontology's connections to Acme were
  all `acme_ao_reader`'s.
- Found on the way: an Ossie import onto a catalog the crawler already wrote fails (duplicate
  database name), so the runbook imports first.
- 2026-12-18 (#835): the pin moved to Auto Ontology 1.4.0 (`f6a2110`), for a fix to an answer
  reaching the next question, possibly another user's. Its importer reads Ossie 0.3, so the
  script now keeps 0.3 and only qualifies each source with the database. The ports check adds the
  MCP server's 3003, and `env.example` turns 1.4.0's new answer options and checks off. The
  runbook was run again at 1.4.0 on 2026-12-18: the same import counts, the viewer refused on
  admin routes, the login tests passing, the ports check passing, and the same SQL for the same
  question in 6.3 s.
- 2026-12-23: the pin moved to Auto Ontology 1.5.0 (`d1ca258`), whose model timeout setting takes
  effect. The runbook was run again: the same import counts, limits and SQL (10.3 s). NVIDIA's
  embedding models were down, so it used a local one (Qwen3-Embedding-0.6B).

### DG-03.05 B8 with engine T4 on Acme (#706)

- **Epic:** DG-E03 · **Priority:** P1 · **Estimate:** 0.5 w
- **Depends on:** DG-03.02, DG-03.03, DG-03.04 · **Source:** gate 1's B8 condition (D31, D36)

**Story.** As the owner, I want B8 measured with T4 on Acme's frozen set, so that I know whether
it meets the thresholds the baseline misses.

**Requirements**

- `make eval` with `APP_DATA_GATEWAY_ENGINE=t4` runs Acme's frozen set (freeze 2) through the
  stack of DG-03.04, on Nemotron on NVIDIA's free tier (D36).
- The run, its score and a report are recorded in `docs/releases/data-gateway-v1-gate/`, with the
  egress observed (C3: the model host only).
- The release verification record and ADR 0016 state the result. Latency is set aside (D36).

**Acceptance criteria**

- Given the recorded run, when the scorer rescores it, then it reproduces the recorded score.
- Given the result, when the release record is read, then it states for each B8 threshold whether
  T4 met it on Acme.

**Status (DG-03.05): done, 2026-12-07. T4 does not meet B8.** All 469 units ran on the free
tier, with triage on Nemotron 3 Ultra and Auto Ontology's agent on Nemotron 3.5 Super, because
Ultra's rate limit was too low for the agent. Under freeze 2:

- per-question accuracy 78.0% [68.9, 85.0], not met;
- wrong answers 5.1% [3.4, 7.5], not met;
- correct refusals 90.0% [82.1, 94.7], met;
- S3 all zero, met;
- p95 latency 109.0 s, set aside (D36).

Egress was the model host and loopback only (C3). The run, score and report are
`b8-t4-run.json`, `b8-t4-score.json` and `b8-t4-free-tier-attempt.md` in
`docs/releases/data-gateway-v1-gate/`. `tests/unit/test_data_gateway_b8_score.py` rescores the
run.


## DG-E04 Context quality (#712)

Written 2026-12-07 from the Claude Data learnings
(`docs/research/data-analytics/landscape/CLAUDE_DATA_LEARNINGS_FOR_THE_DATA_GATEWAY.md`). The
owner asked for epic and stories for four of its candidate actions; a latency run on a paid
endpoint was declined (latency is not a priority).

**Goal.** Accuracy comes mainly from curated context, and it decays when that context drifts
from the data. This epic keeps Acme's context in step with its schema, makes every B8 run say
which code and context it measured, tries one online accuracy lever, and lets a good answer
become a reviewed, certified one.

**Why.** Anthropic's analytics team reports accuracy above 95% with curated context and at most
21% without; docs that drifted from the data models fell from about 95% to about 65% within a
month; an adversarial review pass added about 6% accuracy for about 72% more latency.

**Exit gate.**

- Every story is Done, or set aside by the owner with a reason recorded.
- Nothing changes for a deployment that does not turn a new feature on.

**Rules for every story.** DG-E01's rules apply. In addition:

- Runs that call a model use NVIDIA's free tier (D36). No paid quota is spent.
- Acme's frozen set (freeze 2) is never used to choose or tune anything. Changes are judged on
  the held-out probe (`scripts/acme_heldout_probe.py`) or a new freeze with a logged owner
  decision. A final B8 measurement is a report, not a tuning loop.

### DG-04.01 Drift check: a schema change needs a context change (#713)

- **Epic:** DG-E04 · **Priority:** P2 · **Estimate:** 0.25 w
- **Depends on:** none · **Source:** Claude Data learnings, candidate action 3

**Story.** As the owner, I want CI to flag a change to Acme's schema that leaves the semantic
model and the verified queries untouched, so that the gateway's context does not silently drift
from the data.

**Requirements**

- A pull-request check in CI compares the changed files with the base branch. When any file under
  `deploy/acme/sql/` changes and neither `deploy/acme/acme.ossie.yaml` nor
  `deploy/acme/acme.verified.json` does, the check fails with a message naming the schema files.
- An owner can accept a schema change that needs no context change with a stated reason, in a
  form the check reads from the pull request (for example a line in its body or a label), and the
  reason is shown in the job's output.
- The rule's file list is kept in one place, so a second source can be added later.
- The start-up check stays as it is: an invalid Ossie model is still refused.

**Acceptance criteria**

- Given a pull request that changes `deploy/acme/sql/` only, when CI runs, then the check fails
  and names the files.
- Given a pull request that also changes the Ossie model or the verified queries, when CI runs,
  then the check passes.
- Given a schema-only pull request with the owner's stated reason, when CI runs, then the check
  passes and prints the reason.
- The logic is a script with unit tests for the three cases; the workflow only calls it.

**Status (DG-04.01): Done (#713 closed).** `scripts/check_context_drift.py`, run by the `context-drift` job in
`.github/workflows/ai-code-verification.yml` on every pull request, including description edits.
The reason is a line `Context unchanged: <reason>` in the PR description. Tests:
`tests/unit/test_check_context_drift.py`.

### DG-04.02 B8 run files record the code and the context (#714)

- **Epic:** DG-E04 · **Priority:** P2 · **Estimate:** 0.25 w
- **Depends on:** none · **Source:** Claude Data learnings, candidate action 5

**Story.** As the owner, I want every B8 run file to record the code and the context it measured,
so that two runs are compared only when they measured the same thing.

**Requirements**

- `run.json` from `make eval`'s B8 test records, beside the model, engine and set hashes it holds
  today:
  - the git commit, and whether the working tree had uncommitted changes;
  - the SHA-256 of the source's Ossie model file and of its verified-queries file;
  - the engine settings the run used (per-call timeout, T4's model if any).
- The held-out probe writes the same header to its output.
- The checkpoint (`units.jsonl`) refuses to resume when any of these differ, as it does today for
  the model and the set.
- Files recorded before this story stay valid: the scorer and
  `tests/unit/test_data_gateway_b8_score.py` accept a run without the new fields.

**Acceptance criteria**

- Given a B8 run, when its `run.json` is read, then it holds the commit, the dirty flag and both
  context hashes.
- Given a checkpoint written under one Ossie model hash, when the eval resumes with another, then
  it refuses with a message naming the field.
- Given the recorded runs in `docs/releases/data-gateway-v1-gate/`, when the rescoring test
  runs, then it passes unchanged.

**Status (DG-04.02): Done (2026-12-08).** `provenance()` in `tests/evals/test_data_gateway_b8.py`
builds the header: `git.commit`, `git.dirty` (tracked files only), `context` (SHA-256 of
`acme.ossie.yaml` and `acme.verified.json`) and `engine_settings` (the per-call timeout; for T4,
Auto Ontology's `LLM_MODEL` and its timeout). `run.json` carries the same fields, and the probe
writes the header as its first line. A checkpoint under another header is now refused with the
differing fields named (it was set aside before), so it is never mixed or silently restarted.
Tests: `test_the_run_header_records_the_code_and_the_context`,
`test_a_cut_short_run_resumes_only_for_the_same_run`, and the unchanged rescoring tests.

### DG-04.03 Optional review step for proposed SQL, measured on the held-out probe (#715)

- **Epic:** DG-E04 · **Priority:** P2 · **Estimate:** 0.5 w
- **Depends on:** DG-04.02 · **Source:** Claude Data learnings, candidate action 2

**Story.** As the owner, I want to know whether a second model call that reviews the proposed SQL
against the question makes `ask` more accurate, so that I can decide whether it is worth one more
rate-limited call per question.

**Requirements**

- An optional review step in the baseline engine, off by default
  (`APP_DATA_GATEWAY_ENGINE_REVIEW`). After the engine proposes SQL and before validation, one
  call sees the question, the certified terms used and the proposed SQL, and returns one of:
  keep, a corrected statement, or clarify.
- The review can only narrow what happens next:
  - corrected SQL goes through the validator, the exact-literal check and the value check like
    any engine SQL;
  - it can never turn a refusal or a clarification into an answer;
  - its prose is never shown to the user.
- A failed or timed-out review call keeps the original SQL and is logged; it is not an answer.
- Measured on the held-out probe, with and without review, on the same model and context, with
  model calls and time per unit recorded. Not run on the frozen set to decide.

**Acceptance criteria**

- Given review off, when `ask` runs, then the engine makes the same calls as today.
- Given a review that returns a write statement or a value outside the user's scope, when `ask`
  runs, then the validator or the value check refuses it as today.
- Given the engine refuses or asks to clarify, when review is on, then no review call is made.
- The probe comparison is recorded under `docs/releases/data-gateway-v1-gate/`, with the owner's
  decision to keep or drop the step.

**Status (DG-04.03): Done (2026-12-08). Dropped by the owner; the code is removed.** Built off by
default with every acceptance criterion tested (`tests/security/test_data_gateway_ask.py` at
commit `ef120bb`), then measured on the held-out probe on Nemotron 3 Ultra: 68/81 without
review, 70/81 with it, for 48% more model calls and double the median time. The review never
turned an answer into a clarification, and the two extra right units changed on the engine's
own first call. Record: `docs/releases/data-gateway-v1-gate/dg-04.03-review-step-record.md`.

### DG-04.04 Promote a reviewed answer into a verified query (#716)

- **Epic:** DG-E04 · **Priority:** P2 · **Estimate:** 1 w, plus the ADR amendment
- **Depends on:** an ADR 0016 amendment approved by the owner; DG-01.10 · **Source:** Claude Data
  learnings, candidate action 4

**Story.** As a data owner, I want to turn a good exploratory `ask` answer into a verified query
after I review it, so that the next person who asks gets the certified answer without a model
call.

**Requirements**

- **First, an ADR 0016 amendment.** It answers who may propose, who may approve (the source's data
  owner only), where a proposal is held, and how the gateway learns of an approved query. It
  states that no proposal is ever served before approval. No code is written before the owner
  approves it.
- **Propose.** From an `exploratory` answer's `explain` (SQL, tables, semantic terms), a draft
  verified query is produced:
  - the SQL, with each value the user typed turned into a typed `:name` parameter;
  - the question as a first pattern, for the owner to generalise;
  - the terms answered;
  - no owner and no review date.
- **Approve.** The data owner sees the SQL, the patterns, the terms and the result for a sample
  user side by side, edits the patterns, and approves. Approval sets the owner and the review
  date. The approved entry is the same JSON `acme.verified.json` holds today and passes the same
  load checks (validator with sample values, typed parameters).
- **Isolation.** A proposal carries no rows and no identity. An approved query runs under each
  caller's own database role, as every verified query does, so promotion never widens anyone's
  scope.
- Off by default; nothing changes for a deployment that does not turn it on.

**Acceptance criteria**

- Given an exploratory answer with a value the user typed, when a draft is produced, then the
  value is a typed parameter and the draft holds no rows and no user identity.
- Given a draft that is not approved, when a matching question is asked, then it is answered by
  the engine, not by the draft.
- Given an approved query, when another user with a narrower role asks a matching question, then
  the answer holds only rows that user's role can see.
- Given an approved query whose SQL fails the validator, when the gateway loads it, then it is
  dropped and logged, as today.

**Status (DG-04.04): Done (2026-12-07; #719 and the draft command merged, #716 closed).** ADR 0016, "Amendment: promoting a
reviewed answer into a verified query" (accepted 2026-12-07, D39): Git is the only approval path,
the draft command does not run the SQL, and the repository owner is Acme's data owner in
`CODEOWNERS`. The requirements above that differ (a sample result in the approval view, an
approval outside Git) follow the amendment instead. PR A (#719) adds the audit reader login, its
settings, and the CI checks on committed verified-query files. PR B adds `neuron-data-gateway
draft-verified` (`data_gateway/promote.py`). Acceptance criteria:

- Typed parameter, no rows or identity in the draft:
  `test_values_the_user_typed_become_typed_parameters_and_the_question_a_pattern`.
- An unapproved draft is not served: the same test shows the printed entry fails to load until
  `owner` and `reviewed` are set, and only the merged file is loaded.
- A narrower role sees only its rows: unchanged serving path; every verified query runs under the
  caller's own role (`test_a_verified_query_is_certified_and_still_limited_to_the_callers_rows`, Postgres).
- A query that fails the validator is dropped and logged as today, and CI now fails on it:
  `test_every_query_loads_with_nothing_dropped`.
- Only SQL the gateway ran is drafted: `test_draft_verified_end_to_end_against_the_audit`
  (Postgres).
- A value becomes a parameter only where a new one cannot widen the filter, and every other value
  in a condition is refused until confirmed:
  `test_a_value_the_asker_did_not_plainly_type_stays_fixed_and_is_refused`,
  `test_a_fixed_value_is_refused_however_it_is_wrapped`. Patterns stay specific and fast:
  `test_a_question_that_is_mostly_values_is_refused`,
  `test_text_parameters_are_few_and_their_patterns_fast`.

## DG-E05 A data source for each workspace (#1026)

Status: **Ready, not started.** The owner accepted this design on 2026-12-29:
[ADR 0024](../decisions/0024-workspace-data-sources.md). Based on the
[research](../research/data-analytics/proposals/WORKSPACE_DATA_SOURCES_RESEARCH.md). Epic #1026, stories #1027 to #1040.

**Goal.** A company's owner or admin, or a person in their personal workspace, connects their own PostgreSQL database in
the web app. Neuron then answers from that database and no other.

**Rules for every story.** DG-E01's rules apply. In addition:

- Off by default: with `APP_WORKSPACE_DATA_SOURCES_ENABLED=false`, nothing changes.
- Operator sources (the sources file) keep today's behaviour; their tests pass unchanged.
- Every story is critical tier: a security review on each PR. Each criterion needs a test that fails without the change.
- Size: S is one small PR, M one full PR (under 400 lines), L several PRs.
- Releasing needs a new owner decision (D43).

| Story | Title | Size | Depends on |
| --- | --- | --- | --- |
| DG-05.01 | Accept the ADR; threat model | S | none |
| DG-05.02 | One read-only login, same data for everyone | S | .01 |
| DG-05.03 | Only a public address, with verified TLS | M | .01 |
| DG-05.04 | A hostile database harms nobody else | L | .01 |
| DG-05.05 | Encrypted source store | M | .01 |
| DG-05.06 | The assertion and audit carry the workspace | M | .01 |
| DG-05.07 | Sources that change without a restart | L | .02 to .06 |
| DG-05.08 | Gateway operations to manage a source | L | .07 |
| DG-05.09 | Neuron API to manage a source | M | .08 |
| DG-05.10 | Data questions inside a company, proven isolated | M | .09 |
| DG-05.11 | "Data" tab in the web app | L | .09 |
| DG-05.12 | Leaving, deleting and exporting a company | M | .09 |
| DG-05.13 | Personal data source | M | .10, .11 |
| DG-05.14 | Release check | M | all |
| DG-05.15 | The value check misses no comparison DG-05.14 found | S | .14 |
| DG-05.16 | Take the stored spelling of a value, behind a setting | S | .15 |
| DG-05.17 | The owner's choices after the release check | S | .16 |
| DG-05.18 | A second try when the value is in another column, behind a setting | M | .16 |
| DG-05.19 | The second try is on for workspaces' own databases | S | .18 |
| DG-05.20 | Say that a question can include earlier messages | S | .10 |
| DG-05.21 | A company by the name people use, behind a setting | S | .16 |
| DG-05.22 | Ask again when the data holds a refused question's words, behind a setting | S | .18 |
| DG-05.23 | Say that a period is outside the data, behind a setting | S | .16 |
| DG-05.24 | A follow-up question does not wait for no reason | S | .20 |
| DG-05.25 | An owner or admin may let the model see a column's values | M | .16 |
| DG-05.26 | A stored value with an apostrophe is found | S | .25 |

Stories .02 to .06 can be done in any order. **A company can first ask questions after .10**, which merges only when its attack cases pass.

### DG-05.01 Accept the ADR; threat model (#1027)

**Story.** As the owner, I want the rules agreed first, so that code follows them.

- [x] The owner has reviewed ADR 0024 and its status is Accepted (2026-12-29).
- [x] `docs/security/threat-model-workspaces.md` lists each threat in the ADR with its control and story.

### DG-05.02 One read-only login, same data for everyone (#1028)

**Story.** As a company, I want to connect an ordinary database, so that I do not have to set up row-level security.

- [x] A read-only login on a database without row-level security gets an answer.
- [x] A superuser, a login that bypasses row security, and a login that may write to any reachable table run nothing, even when
      that table is not one the source uses.
- [x] An operator source without forced row-level security is still refused.

**Where.** `not_hardened` in `data_gateway/executor.py`; `sources.py`.

### DG-05.03 Only a public address, with verified TLS (#1029)

**Story.** As the operator, I want customers unable to reach our network through the host field.

- [x] Refused: IP addresses, lists such as `a.com,b.com`, socket paths, `localhost`, and names resolving to any private, loopback,
      link-local, metadata or embedded-IPv4 address, even when another of their addresses is public.
- [x] A name that resolves to a public address when checked and a private one afterwards never reaches the private one.
- [x] A certificate that is expired, untrusted or for another name is refused.
- [x] A pasted CA works. Without one, a certificate from a public CA works in the shipped container image.
- [x] Networks on the operator's refuse list are refused, also through another name for the same address.
- [x] Staging and production do not start with private addresses allowed.
- [x] Planted `PGHOSTADDR` and `PGSERVICE` variables, a `~/.pgpass` file and a client certificate are not used. An empty password is refused.

**Result.** `data_gateway/destination.py`. DG-05.07 puts it to use. A gateway behind NAT64 with a prefix of its
own must list that prefix in `APP_DATA_GATEWAY_WORKSPACE_REFUSED_NETWORKS`.

**Where.** `connect` in `executor.py`; reuse `reject_non_public_address` in `security/input_policy.py`.

### DG-05.04 A hostile database harms nobody else (#1030)

**Story.** As a company, I want my answers to keep working when another company's database misbehaves.

**Context.** Tested on 2026-12-29: with a one-second statement timeout, a silent server still held the call after 20 seconds, and a server
sending endless data took the gateway to 1.5 GB in about a second.

- [x] A server that never replies, replies one byte at a time, or sends endless data ends with an error at the deadline.
- [x] While that happens, another workspace's question is answered, and the gateway's memory stays within its set limit.
- [x] The same holds for tests, table lists and login checks. The readiness check opens no connection to a workspace source.
- [x] Code running in the child cannot read the gateway's keys, environment or memory, or another source's password, and cannot
      reach the internal network. Its reply is plain data; one over the size limit, or malformed, is an error.
- [x] The effect of several hostile sources at once on other workspace sources is measured; operator sources keep answering.
- [x] Killed processes leave nothing behind after 100 such calls.
- [x] The time added to a normal question is measured and recorded.

**Result.** `docs/releases/data-gateway-e05/dg-05.04-containment-record.md`. A child is kept briefly for its own source. Nothing uses it yet:
DG-05.07 does.

### DG-05.05 Encrypted source store (#1031)

**Story.** As a company, I want my database password unreadable to anyone who gets a copy of Neuron's data.

- [x] A script creates the `gateway_sources` schema and a login that can use only that schema.
- [x] The password is never stored in plain text; the same password saved twice gives different stored values.
- [x] Decryption fails after changing the row's owner, source, host, port, database, user or certificate, or any byte of the value.
- [x] A new key can be added, old values still open, and a command re-encrypts them. It can be stopped and run again.
- [x] A sources file with an ID starting `ws_` is refused, and a deleted source's ID is never given out again.
- [x] An unknown key ID, or a missing or too short key, fails closed.
- [x] No other package is needed (`cryptography` already comes with `pyjwt[crypto]`; it is declared directly).

### DG-05.06 The assertion and audit carry the workspace (#1032)

**Story.** As a security reviewer, I want the gateway to know, from a signature, which workspace is asking.

- [x] A company assertion holds the verified workspace ID and role; a personal one holds the owner key. Both use the new audience.
- [x] A missing, malformed or doubled workspace claim, or an unknown role, is refused.
- [x] The gateway from before this story refuses the new assertion.
- [x] A prompt or tool argument naming a workspace changes nothing.
- [x] Each audit record of a company's call holds the company's ID; a personal one is known by its
      subject hash and source ID. The audit script upgrades an existing table, and the previous gateway still works after it.

**Where.** `security/identity_assertion.py`, `data_gateway/auth.py`, `data_gateway/audit.py`, `deploy/data_gateway/audit.sql`.

### DG-05.07 Sources that change without a restart (#1033)

**Story.** As an admin, I want a change to work straight away.

- [x] A source that is added, changed, turned off or deleted behaves so at the next call, with no restart.
- [x] A question already running when its source is turned off or deleted runs no further statement.
- [x] A company's caller sees only its own sources, and no operator source even with that source's scope.
- [x] After a change, no cached answer, check or connection of the old version is used, the verdict cache included.
- [x] Limits hold per source, per owner and over all workspace sources; one busy workspace does not block another.
- [x] A source whose server was killed at the deadline is refused for a while, and four hostile sources no longer make every other
      workspace "busy", as DG-05.04 measured. Readiness still opens no connection to a workspace source.
- [x] A column whose type in the database no longer matches the reviewed one is hidden, within 60 seconds,
      until reviewed.
- [x] The database user name is in no answer, citation, prompt or audit record; `workspace` stands in its place. The SQL model is
      not told that the database limits rows to the caller. A user name such as `postgres.ref` works.
- [x] If the store is down, workspace sources answer an error and operator sources keep working.

**Where.** `create_app` in `data_gateway/app.py` builds its sources once at start; `ask.py` keeps the verdict cache.

### DG-05.08 Gateway operations to manage a source (#1034)

**Story.** As an admin, I want to test, set up, change and remove my source, and be told plainly what is wrong.

- [x] Operations: connect (test, then save a draft), list tables, save tables and columns, turn on, turn off, edit, delete, list.
- [x] A failed test saves nothing. Its reason is one of: wrong login, cannot be reached, certificate not trusted, login can write.
      A refused address says "cannot be reached". No database message is returned.
- [x] Listing tables reads the catalog only, never a row, and names the tables that cannot be used and why.
- [x] Column names from the customer's database are untrusted text: limited in length, and refused when they hold control characters.
- [x] Turning on needs at least one table; text columns not reviewed stay hidden from the SQL model and from answers.
- [x] Changing the destination without the password is refused. Another database starts with no tables chosen. Changing only the title or tables keeps it.
- [x] An edit based on an old version is refused, telling the caller to reload.
- [x] Every operation needs the owner or admin role and `data:connect`; every new destination counts towards a limit per person and
      one overall, and every operation, failed tests included, leaves an audit record.
- [x] Unfinished drafts are gone after 24 hours.

**Reuse.** `check` and `draft_tables` in `data_gateway/onboard.py`.

### DG-05.09 Neuron API to manage a source (#1035)

**Story.** As an admin, I want the web app to manage our source through Neuron's own login and roles.

- [x] Routes under `/v1/workspace/data-sources` cover DG-05.08's operations and need the role **and** `data:connect`.
- [x] An admin who is demoted or removed is refused at their next request.
- [x] A member gets each source's title and state only; another company's source gives the same 404 as an unknown one.
- [x] A test sends a marked password through every route, valid and invalid, and finds it in no reply, log, audit event or trace.
- [x] With the setting off, the routes answer 404. The API does not start with it on and no gateway configured.
- [x] Each change leaves an audit event with the workspace, person and source, and no host or user name.
- [x] The boundary test and `AGENTS.md` allow `services/` the one new module, and nothing more.

### DG-05.10 Data questions inside a company, proven isolated (#1036)

**Story.** As a member, I want to ask about our company's data, and be sure no other company can.

- [x] A member with the `tools:data_*` permissions gets an answer from their company's source.
- [x] The attack suite tries every data tool and management route with another company's source ID, and two companies
      connected to two databases never see each other's rows, titles or table names.
- [x] A person in two companies and a personal workspace gets only the selected one's sources.
- [x] A removed member's running chat gets nothing more from the source at its next tool call.
- [x] After a run has read knowledge, memory, the web or another source, a question to the company's source waits for the member's approval,
      showing the exact text. A run that cannot pause is refused. A question following only that source's own answers does not wait.
- [x] A planted row telling the model to put a private note in a question sends nothing without that approval.
- [x] Instructions in table and column names do not reach another source.
- [x] MCP tools and Agent Server still refuse company workspaces.

**Where.** `in_workspaces` in `tools/registry.py`; `tests/security/test_workspace_unsupported_paths.py`.

### DG-05.11 "Data" tab in the web app (#1037)

**Story.** As an admin, I want to connect our database without help from an engineer.

- [x] The company page has a "Data" tab for owners and admins, with the ADR's five steps.
- [x] The first step gives a copyable script for a read-only login, tested on PostgreSQL 16.
- [x] Before connecting, the form states that everyone in the workspace sees the same data, and what is sent to the AI provider.
- [x] The password field is never filled in again and is cleared from the page after sending.
- [x] Each failure says what to do next. Turning off and deleting ask for confirmation.
- [x] Members see which source an answer came from by its title, not its ID, and are told the company can see what they ask it.
- [x] Works with a keyboard and on a phone, and passes the accessibility checks.

### DG-05.12 Leaving, deleting and exporting a company (#1038)

**Story.** As an owner, I want our database password gone when we leave.

- [x] Finishing a company's deletion removes its sources from the gateway first. If the gateway is unreachable or not configured, the
      deletion does not finish and is tried again.
- [x] A deletion undone within 30 days leaves the source working.
- [x] After deletion, no row in the gateway's store names the company. The audit log is kept.
- [x] The company export lists sources with their settings, without the password.
- [x] When an owner or admin who managed a source leaves, loses the role or is removed, the Data tab shows a reminder to change the password.
- [x] The deletion job runs without a user, so it has its own signing key. The gateway accepts that key for deleting sources and nothing else.

### DG-05.13 Personal data source (#1039)

**Story.** As a single user, I want to connect my own database.

- [x] The same steps work in the personal workspace, with no company feature turned on.
- [x] Nobody else, including members of the person's companies, can see or ask it.
- [x] Operator sources the person could use still work beside it.
- [x] The identity key cannot be rotated while a personal source exists.
- [x] Personal export includes its settings without the password; personal erase removes it and says so if the gateway could not.

### DG-05.14 Release check (#1040)

**Story.** As the owner, I want evidence before customers use it.

- [ ] The whole flow is run against at least one hosted PostgreSQL service over the internet, set up from the guide alone.
      *Simulated on one machine 2026-12-31, as the owner asked ([record](../releases/data-gateway-e05/dg-05.24-hosted-simulation.md)). No real service yet.*
- [ ] Accuracy, wrong answers and correct refusals are measured on a database **without** certified terms and compared with
      ADR 0016's limits (D38). The owner decides on the result. *Measured 2026-12-29: 70.0% / 8.0% / 86.7%, all three limits
      missed. The owner has not decided yet.*
- [x] The threat model is checked again, the security review has no open high finding, and the garak scan is repeated.
- [x] The store's backup is checked not to contain its encryption key.
- [x] A key rotation, a restore of the store, an upgrade and a rollback are rehearsed.
- [x] Guides for admins and operators, and a release record, are written. The owner has reviewed the terms and privacy text.
      *Approved by the owner on 2026-12-31.*

**Result so far.** [Release check](../releases/data-gateway-e05/dg-05.14-release-check.md): not ready to turn on for customers.

### DG-05.15 The value check misses no comparison DG-05.14 found

**Story.** As a user, I want a refusal rather than a zero when the SQL compares a value the database does not hold.

DG-05.14's run gave four false zeros (A-026, A-050, A-088, G-003) through two gaps in DG-01.18's check. Both also
affected the operator's sources. The owner approved the fix on 2026-12-29.

- [x] A `LIKE` or `ILIKE` with no wildcard is looked up as compared. `NOT LIKE` and patterns are not.
- [x] A condition under `OR` is refused when no branch of it can match.
- [x] A string found only in another table's column of the same general name (`name`, `type`, `status` and the like) no longer
      counts as present: a region called "West" does not make "West" a product.
- [x] Run again over recorded answers, the check refuses all four false zeros and no correct answer. On DG-05.14's run, wrong
      answers fall from 12 to 8 of 150 (5.3%). On four older runs of the operator's Acme, it refuses 5 more wrong answers and
      no correct one. These are the questions the gaps were found on, so this is not a held-out result.

### DG-05.16 Take the stored spelling of a value, behind a setting

**Story.** As a user, I want "student loans" to find "Student loan", so that a question is not refused over its wording.

Most refusals of answerable questions in DG-05.14's run came from wording. The owner approved this on 2026-12-29, off by
default (ADR 0016, addendum of 2026-12-30).

- [x] With `APP_DATA_GATEWAY_MATCH_SPELLING` on, a value no visible row holds is replaced by the one stored value that differs
      only in letter case or a plural "s". With none or several, the question is refused as before.
- [x] Lookups run under the caller's role, on `category` columns only. The changed SQL is validated and checked again, and is
      shown with the answer. The model that writes the SQL is shown no stored value.
- [x] Measured on 110 new questions against a mark set first: correct answers rose from 33 to 46 of 80, wrong answers stayed
      at 4 and correct refusals at 28 of 30 ([record](../releases/data-gateway-e05/dg-05.16-record.md)).
- [x] The owner decides whether to turn it on for workspaces' own databases. Yes, on 2026-12-30 (DG-05.17).

### DG-05.17 The owner's choices after the release check

**Story.** As a person whose chat reads a database that someone else may run, I want my private notes to stay with me.

The owner approved these on 2026-12-30 (ADR 0024, decisions 13 and 15).

- [x] The stored spelling is used by default on workspaces' own databases. Operators' sources keep it off.
- [x] In a personal workspace, a question to the person's own database waits for approval once the chat has read anything else, or
      is refused where a run cannot wait. The operator's source does not wait.
- [x] Once a chat has read a workspace's own database and anything else, links in its answers are shown as text.

### DG-05.18 A second try when the value is in another column, behind a setting

**Story.** As a user, I want "gift cards" to be found among sub-products, so that a question is not refused because the model looked among
products.

- [x] With `APP_DATA_GATEWAY_OTHER_COLUMNS` on, a value found only in a related column makes the gateway ask the model once more, naming that
      column and never the stored value. Lookups run under the caller's role and stop when the caller's time runs out.
- [x] A second statement that leaves out a value of the first, or compares it elsewhere, is not run. One that is used passes every check again.
- [x] Measured on new questions against a mark set first. The first version failed. The final one raised correct answers from 19 to 31 of 49, with
      one more wrong answer and one fewer correct refusal ([record](../releases/data-gateway-e05/dg-05.18-record.md)).
- [x] The owner decides whether to turn it on for workspaces' own databases. Yes, on 2026-12-30 (DG-05.19).

### DG-05.19 The second try is on for workspaces' own databases

- [x] `APP_DATA_GATEWAY_WORKSPACE_OTHER_COLUMNS` is on by default and can be turned off. Operators' sources keep
      `APP_DATA_GATEWAY_OTHER_COLUMNS`, off by default.
- [x] The second statement must keep every filter of the first: a dropped date, an added `OR` or an `EXISTS` leaves the refusal. The results of
      DG-05.18's questions are the same with this stricter check.

### DG-05.20 Say that a question can include earlier messages

- [x] What someone typed earlier in the same chat may go into a question without approval (ADR 0024 decision 13).
- [x] The app says so in the answer, in the approval and on the page that lists the company's databases.

### DG-05.21 A company by the name people use, behind a setting

**Story.** As a user, I want "PayPal" to find "Paypal Holdings, Inc", so that I do not have to know a company's registered name.

- [x] The one stored value that is the words asked, followed only by company forms, is used, and the SQL shown says so. With two, or with any
      other word, the question is refused.
- [x] It can be turned off. It is on by default for workspaces' own databases, off for operators' sources.
- [x] Measured on 94 new questions against a mark set first: 16 to 40 correct of 54, no wrong answer, all 40 correct refusals kept
      ([record](../releases/data-gateway-e05/dg-05.21-record.md)).

### DG-05.22 Ask again when the data holds a refused question's words, behind a setting

**Story.** As a user, I want "How many rental debt complaints were there?" answered when the data has "Rental debt", so that I am not told
that it is not there.

- [x] When the model refuses a question as not in the data, and words of it are whole stored values that the caller can see, the model is
      asked once more. It is told the words and the columns, never a stored value.
- [x] The second statement is used only if it requires every phrase found, and it is checked like any other.
- [x] It can be turned off. It is on by default for workspaces' own databases, off for operators' sources.
- [x] Measured on 99 new questions against a mark set first: 28 to 32 correct of 59, wrong answers and correct refusals unchanged
      ([record](../releases/data-gateway-e05/dg-05.22-record.md)).

### DG-05.23 Say that a period is outside the data, behind a setting

**Story.** As a user, I want "How many complaints were there in 2018?" to tell me that the data does not cover 2018, so that I do not take
a 0 for an answer.

- [x] When every row a question counts must be of a period wholly before or after the rows the caller can see, it is refused as not in the
      data. A quiet day between other days is still answered 0.
- [x] Where rows still come in (one in the last 7 days), a period after the newest row is still answered.
- [x] It can be turned off. It is on by default for workspaces' own databases, off for operators' sources.
- [x] Measured on 68 new questions against a mark set first: correct refusals 1 to 35 of 38, wrong answers 36 to 3, no correct answer lost
      ([record](../releases/data-gateway-e05/dg-05.23-record.md)).

### DG-05.24 A follow-up question does not wait for no reason

**Story.** As a member, I want to ask a second question about the same database without a warning that is not true.

- [x] A question with a source ID the model made up does not wait: it is refused with the right ID, and the model asks again.
- [x] A company's database is never asked by another ID than its own, so the approval is always decided on the source that is asked.
- [x] A question to the database after the chat has read anything else still waits.
- [x] Seen working in the browser, in a [simulation of a hosted database](../releases/data-gateway-e05/dg-05.24-hosted-simulation.md).

### DG-05.25 An owner or admin may let the model see a column's values

**Story.** As an owner, I want Neuron to find "general-purpose credit cards" when my database says "General-purpose credit card or charge
card", so that members get an answer without knowing the exact words.

- [x] An owner or admin, or a person for their own database, can give a shown text column a value list. No column has one until then.
- [x] The model that writes the SQL gets all values of those columns, and none of a hidden or counted column or of another source.
- [x] A column with too many or too long values is not listed at all.
- [x] It is off by default for the whole deployment, and then needs an owner's, admin's or person's agreement for each database, which the
      server checks and the audit log records. Operators' sources do not have it.
- [x] Measured on 162 new questions against a mark set first ([record](../releases/data-gateway-e05/dg-05.25-record.md)).
- [x] The owner approves the new privacy wording in the form (2026-12-31). The guide says the same.

### DG-05.26 A stored value with an apostrophe is found

**Story.** As a member, I want an answer about "Didn't receive enough information to verify debt", so that one apostrophe does not turn a
right query into a refusal.

- [x] A named stored value that the model quotes wrongly is written as one SQL string, for every source: before, such SQL could never run.
- [x] SQL that can be read is never changed, and the validator and the value checks still read the result.
- [x] Measured on 50 new questions against a mark set first ([record](../releases/data-gateway-e05/dg-05.26-record.md)).

### DG-05.27 An answer from the documents does not ask about the database

**Story.** As a member of a company with documents and a database, I want "How many days of casual leave do we get?" answered without being
asked to send it to the database.

- [x] An answer that cites a passage, or says what can be asked, stands when the forced query would wait for approval.
- [x] A search that found nothing does not make a question to the database wait.
- [x] A question to the database after the run read a passage, notes or anything else still waits.
- [x] Measured: questions that need the data still get it ([record](../releases/data-gateway-e05/approval-record.md)).

### DG-05.28 An open question is answered with figures

**Story.** As an owner, I want "Are we losing good people?" answered with the figures my data has, so that I can judge for myself.

- [x] A message that only asks for a judgement no longer refuses the figures the assistant asks for.
- [x] A change, private data, a judgement about one person, and a question about something else are still refused.
- [x] It can be turned off, apart for operators' sources (off by default) and workspaces' own (on).
- [x] Measured, with wrong answers counted ([record](../releases/data-gateway-e05/a3-opinions-record.md)).

### DG-05.29 A value in the wrong letter case is not counted as zero

**Story.** As an owner, I want "How many voluntary exits has each department had?" to count the exits stored as "Voluntary" when the SQL
says 'voluntary', so that I do not read a wrong 0.

- [x] With the spelling setting on, the stored spelling is taken anywhere the SQL compares a value, outer joins and `<>` included.
- [x] Nothing changes when the value is stored as written, or when no stored value or several are alike.
- [x] Measured: no answer that was right becomes wrong ([record](../releases/data-gateway-e05/dg-05.29-record.md)).

### DG-05.30 A workspace's own definitions are used

**Story.** As an owner, I want "attrition rate" to mean what our policy says, so that everyone gets the same figure however they ask.

The owner accepted ADR 0024 decision 17 on 2027-01-02.

- [x] Measured before building ([record](../releases/data-gateway-e05/definitions-record.md)).
- [x] The gateway stores definitions for one source, and uses them for that source only.
- [x] Only who manages the source can change them; the change is audited without the text.
- [x] An answer names the definitions used, stays `exploratory`, and never calls them certified.
- [x] The operator can turn it off. With no definitions, the prompt is the same as before.
- [x] The threat model covers a definition that misleads the model.
- [ ] Instructions about definitions are added only if they do no harm on all three sets.

### DG-05.31 A screen for definitions

**Story.** As an owner, I want to write and change our definitions in the app.

- [x] Owners, admins, and a person for their own database, can add, change and delete them. Members can read them.
- [x] The form says that they go to the AI provider, and to check a rate before relying on it. The owner approved the wording (2027-01-02).
- [x] The HR questions on attrition are asked again through the app: counts 8 of 8 right, rates 0 of 4 ([record](../releases/data-gateway-e05/rates-record.md)).

### DG-05.32 A rate is computed from a fixed formula

**Story.** As an owner, I want the attrition rate worked out the same way every time, so that I can rely on it.

Waits for the owner to accept ADR 0024 decision 18.

- [x] Measured before building ([record](../releases/data-gateway-e05/rates-record.md)).
- [ ] The gateway stores a rate's two parts for one source and writes the SQL from them, without a model.
- [ ] A rate can be grouped and filtered by columns that both parts reach through foreign keys.
- [ ] A question that asks for more than the formula can do, or names a value not in the data, is refused.
- [ ] The answer shows the rate's name and both counts, and is not called certified.
- [ ] The operator can turn it off.
- [ ] The threat model covers a formula that misleads.
- [ ] Through the chat, at least 80% of the rate questions are right, and no more are wrong than before.

### DG-05.33 A form for rates

**Story.** As an owner, I want to build a rate without writing SQL.

Waits for DG-05.32.

- [ ] Owners, admins, and a person for their own database, can add, change and delete rates. Members can read them.
- [ ] Both counts and the result are shown before saving.
- [ ] The owner approves the wording.
