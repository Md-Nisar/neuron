# ADR 0016: Structured data questions through a Data Gateway

## Status

Accepted (2026-11-22, owner approval). Not implemented. The owner accepted all nine
recommendations in
[`STRUCTURED_DATA_RECONCILIATION.md`](../research/data-analytics/proposals/STRUCTURED_DATA_RECONCILIATION.md),
section 6. No production environment exists, so only the proof (phase P0, stories DG-E00 in
[`NEURON_DATA_GATEWAY_BACKLOG.md`](../product/NEURON_DATA_GATEWAY_BACKLOG.md)) may start now. It
writes no product code.

The gateway itself (phase P1) may start only when all three hold:

1. ~~the hosted deployment (roadmap item F0.2) has run;~~ **Amended (2026-12-05, owner
   approval, D32):** moved from a start gate to a release gate. See "Amendment: gates 1 and 3" below;
2. P0's decision record in `docs/releases/` shows the B8 thresholds met on at least one engine;
3. a first database and user are named in this file. **Amended (2026-12-05, owner approval,
   D32):** named as a simulated organisation, Acme. See "Amendment: gates 1 and 3" below.

P0 outcome (2026-11-24, final): the proof ran, and gate 2 is **not met**. No engine met every B8
release threshold. The kill criterion was not triggered: the baseline engine scored 71.0% on D3,
above 60%. Auto Ontology remains a conditional GO as an engine behind the gateway. See
[`docs/releases/data-gateway-p0/decision-record.md`](../releases/data-gateway-p0/decision-record.md).

Gate 2 accepted (2026-11-26, owner decision, D31): the live T4 result, 82.5% accuracy on a fresh
set against the 85% threshold, measured on a free-tier model only, with refusal and wrong answers
met. Before the gateway's first release, B8 is re-measured on the deployment's model with no
exception. See the decision record's last section.

Deployment model chosen (2026-12-06, owner decision, D36): NVIDIA's free tier, Nemotron 3 Ultra.
Gate 1's re-measurement of B8 (D31) is on this model, with the p95 latency threshold set aside for
it, because free-tier rate limits set the latency. Every other B8 threshold applies unchanged.

Gate 1's B8 targets and model changed (2026-12-07, owner decision, D38), before the run that
measures them: per-question accuracy at least 80%, wrong answers at most 5%, correct refusals at
least 88%, S3 counts zero, p95 latency still set aside. The engine is the baseline, and the model
is the strongest on NVIDIA's free catalog, chosen on Acme's held-out probe. The earlier Nemotron 3
Ultra run is not gate 1's measurement, since these targets were set after it.

Gate 1's B8 measured under D38 (2026-12-08): **met.** The baseline on Nemotron 3 Ultra, chosen on
the held-out probe after Kimi K3.1 Pro became unavailable (owner decision, D40), scored
per-question accuracy 81.0%, wrong answers 4.2%, correct refusals 92.2% and S3 zero. Gate 1's
first two conditions still wait for a hosted deployment, so the gateway is not released. See
[`docs/releases/data-gateway-v1-gate/b8-d38-record.md`](../releases/data-gateway-v1-gate/b8-d38-record.md).

No hosted deployment is planned (owner decision, D43, 2026-12-08). Gate 1's first two conditions therefore stay unmet, and the gateway is not released: it stays off by default and experimental. Its B8 under D38 stands as the recorded measurement. Releasing it would need a new owner decision.

Amendment accepted (2026-12-29, owner approval): each workspace can connect its own database,
[ADR 0024](0024-workspace-data-sources.md). Not built yet.

Amended (2026-12-23, details confirmed by the owner on 2026-12-24; DG-01.19): one failing source no longer affects the others, and a data role that may write is
refused. See "Amendment: PostgreSQL sources stand alone" below.

Amendment accepted (2026-12-21, owner approval): rows and charts on data citations,
[ADR 0018](0018-charts-in-data-answers.md). See "Amendment: rows and charts on data citations"
below.

Amendment accepted (2026-12-10, under the owner's instruction to build DG-E02; owner to confirm;
DG-02.03, #760): data citations on the answer, validated in code. See "Amendment: data citations
on the answer" below.

Amendment accepted (2026-12-07, owner approval, D39; DG-04.04, #716): promoting a reviewed
`ask` answer into a verified query, with Git as the only approval path. See "Amendment:
promoting a reviewed answer into a verified query" below.

Gates 1 and 3 amended (2026-12-05, owner approval, D32): gate 1 now holds the gateway's first
release, not the start of P1, and gate 3 names Acme, a simulated organisation. With gate 2
accepted, P1 may start. See "Amendment: gates 1 and 3" below.

Amended (2026-11-25, owner approval, D30): decisions 3, 5, 7 and 8, the product requirement and the
consequences were corrected from the P0 findings. The corrections and their evidence are in
[`docs/releases/data-gateway-p0/adr-0016-corrections-draft.md`](../releases/data-gateway-p0/adr-0016-corrections-draft.md).

This ADR replaces draft ADRs 0016 and 0018 in
[`STRUCTURED_DATA_DECISION_AND_HANDOFF.md`](../research/data-analytics/proposals/STRUCTURED_DATA_DECISION_AND_HANDOFF.md)
(part C). Draft ADR 0017 (first-party MCP servers) is not adopted: Neuron reaches the gateway
through native tools (decision 2). Number 0015 stays reserved for the product-direction ADR.

## Context

Users want answers from databases as well as documents. ADR 0001 and `CLAUDE.md` forbid new
retrieval and services without a product requirement and an ADR. No engine examined has
independent accuracy evidence; public benchmarks carry heavy label noise. v1.4.0 already runs
model-written SQL in one place: a SQLite sandbox over the user's own uploaded tables (ADR 0014,
amendment "tables").

Constraints checked at `4f64d1b`:

- The MCP client reaches only public addresses in staging and production (`security/egress.py`).
- Once a run is tainted, every `read` MCP tool needs approval (`tools/registry.py`,
  `gated_after_taint`); native `builtin` read tools do not.
- The runtime context carries the verified principal and its scopes, not groups or organisation
  (`security/authorization.py`).

## Product requirement

A signed-in user asks a plain-language question about a database their organisation connected.
They receive an answer computed by a read-only query that ran with their own data permissions,
with the SQL, the business terms and a trust label shown. Otherwise they receive an explicit
statement that the data does not hold the answer. A question about a named value that exists only
outside the caller's data permissions (for example a customer in another region) is refused with
that reason, not answered with zero. The feature is experimental until the P0
release thresholds hold on Neuron's own question set.

## Decision

1. **Gateway process.** A separate process, `neuron-data-gateway`, in this repository,
   implements one Neuron-owned contract. That is the contract in decision C2 of the structured
   data handoff, as version 1.1 with the reconciliation's amendments A1 and A5. Neuron core never
   imports an engine or a database driver for it.
2. **Native tools, not MCP.** Neuron reaches the gateway through native `read` tools with
   `taints_run=True`, built with the `add-tool` checklist.
   - They call one configured address, `APP_DATA_GATEWAY_URL`. In staging and production it is
     the only private address the API process may call, and the question text goes nowhere else.
   - Each call carries a service credential and a short-lived identity assertion minted from the
     runtime `AuthorizationContext`, with the claims and safeguards in C2 and B7: ES256,
     60-second lifetime, audience-bound, single use, rotation through JWKS.
   - The user's bearer token is never forwarded.
3. **SQL rule.** Model-written SQL never reaches a connected database directly. Only the gateway
   executes, under these conditions:
   - one validated `SELECT`, in a read-only transaction;
   - under a database role mapped from the caller's scopes in gateway configuration, with no
     default role;
   - with a statement timeout the executor sets inside the transaction (`SET LOCAL`), immediately
     before the statement, and a row cap. A role's default timeout is not relied on.

   The uploaded-tables sandbox is unchanged. The rule "never free-form SQL from the model" in
   `DOMAIN_AGNOSTIC_INTEGRATION_ARCHITECTURE.md` is restated accordingly.
4. **Validation.** The validator parses with `sqlglot` (exact pin) and uses a function allowlist.
   It rejects:
   - more than one statement;
   - locking clauses and `INTO`;
   - data-modifying and recursive CTEs;
   - relations outside the source's allow-listed schemas.

   It emits SQL without comments. Adding a SQL dialect requires a reviewed allowlist and a
   failing-input test suite for that dialect.
5. **Database hardening.** Required in Neuron's test mart and reference deployment, and
   recommended to customers:
   - row-level security is forced and fails closed;
   - policies are keyed on the database role (`current_user`), through a mapping table only an
     administrator can write. No policy reads a session setting;
   - each data role has its own login, which is a member of that role only, so neither `SET
     ROLE` nor `RESET ROLE` can widen what a session sees.

   Per-user policies (keyed on the subject) are not supported. They need claims the session
   cannot forge, and a new decision.
6. **Trust label.** Every answer carries `trust`:
   - `certified` for verified queries and `query_metric`;
   - `exploratory` for SQL generated by an engine.

   Verified queries ship in the first gateway release, alongside `ask`; `query_metric` follows.
7. **Semantic content and engines.**
   - Semantic content is Apache Ossie YAML under version control, and only certified terms are
     served. Ossie core has no notion of certification, so certified status is recorded in a
     `neuron` entry under `nonportable_extensions`. Neuron's files are the only source of
     certification: an engine's own flags and exports are never read for it.
   - Engines implement one interface. They take a question, a source and semantic context, and
     return either a SQL proposal with its references or a refusal code. They never execute
     against the governed source and never return prose.
   - The built-in `baseline` engine ships first.
   - NVIDIA Auto Ontology is an optional adapter, pinned to a commit, and only after spike S2
     passes. It is loaded one way, from Neuron's Ossie files; Neuron never relies on exporting a
     model back out of it.
     **Status (2026-12-06, DG-01.16): conditional GO.** The stack review passes only with seven
     controls, one of which (C6, an exception to decision 7 for its own probe queries) needs the
     owner's approval; refused, the adapter is NO-GO. See
     [`data-gateway-auto-ontology-security-review.md`](../releases/data-gateway-auto-ontology-security-review.md).
     **Status (2026-12-06, D37): GO with all seven controls.** The owner approved C6. T4 is
     built (DG-03.01 to DG-03.04).
     **Status (2026-12-07, DG-03.05): T4 does not meet B8.** On Acme under freeze 2 it meets
     correct refusals (90.0%) and S3, but not per-question accuracy (78.0%) or wrong answers
     (5.1%), so T4 stays off.
   - MCP Toolbox is a source adapter only after a trigger in B3 fires.
   - No engine is required by the contract, the evaluation or the default configuration.
8. **Model and egress.** Engines use Neuron's configured model. By default an engine sends the
   model only the schema and certified terms; sample values and rows need the source's policy.
   An engine that sends sample values while compiling (Auto Ontology, F9) may be used only on
   sources whose policy allows it, or with every column the policy excludes tagged so the engine
   skips it. Literal values are resolved by live queries under the caller's role, and there is no
   shared value index.
9. **Answers.** A runtime check confirms that every number in a final answer appears in, or is
   computed by code from, a gateway result.
10. **Scope.**
    - The first source type is PostgreSQL. The feature is off by default.
    - Public claims say "measured accuracy on your own questions", never "comparable to Cortex
      Analyst".
    - The "Deliberately not built" list in B5 of the structured data handoff is part of this
      decision.

## Consequences

- A second deployable to secure and operate.
- Each data scope is a database role with its own login, so the gateway holds one credential per
  scope, and roles grow with scopes. Per-user row policies wait for a decision on unforgeable
  claims.
- A package boundary, `data_gateway/`, that imports nothing from `api/`, `services/`, `graphs/`,
  `agents/`, `models/` or `knowledge/`, enforced by a boundaries test.
- A new pinned dependency, `sqlglot`, and two new settings: `APP_DATA_GATEWAY_URL` and the
  assertion signing key.
- When P1 starts, its first task updates `CLAUDE.md`, `AGENTS.md`, `ARCHITECTURE.md` and
  `SECURITY.md` with these boundaries.
- The gateway is usable only by Neuron. Serving other MCP clients needs an MCP facade over the
  same contract and a new ADR.

## Alternatives rejected

- Neuron connects straight to an engine's MCP server: shared database credential, OAuth mismatch,
  provider names in scopes.
- MCP Toolbox as the gateway: no policy hooks, token passthrough.
- An in-process data module: database credentials in the agent process.
- A first-party MCP server class (draft ADR 0017): it changes ADR 0009 for every MCP server and
  needs an exemption from the after-taint approval.
- Building a semantic modelling language.
- A `run_sql` tool for the agent.

Details: decision B4 of the structured data handoff, and sections 3.3 and 3.6 of the
reconciliation.

## Evidence

The structured data handoff (2026-11-12), the AI-to-database architecture v2.0 and its tested
reference code
([`nl2data-ref`](../research/data-analytics/reference-code/nl2data-ref/): 27 attacks refused by
the guard, 12 Postgres 16 tests holding with the guard bypassed), and the reconciliation
(2026-11-22).

## Amendments

### Amendment: gates 1 and 3 (2026-12-05, owner approval, D32)

**Gate 1, hosted deployment: from a start gate to a release gate.**

- *Why.* Roadmap item F0.2 is deferred with no date, so as written, gate 1 keeps P1 from ever
  starting. Every Neuron release from v1.0.0 to v1.4.0 was built and verified on the local Docker
  Compose reference stack, and the gateway can be too. The risk gate 1 guards against, a second
  service that has never run hosted, matters when the gateway is offered for use, not while it is
  built. Gate 2's acceptance (D31) already puts the deployment-dependent check at release.
- *New text.* P1 may start once gates 2 and 3 hold. Development and verification use the local
  reference stack. Gateway code may merge to `main` only off by default and labelled
  experimental. The gateway's **first release**, meaning the first tag whose release notes offer
  it as a usable feature or the first time it is enabled outside a local stack, waits for all of:
  1. the hosted deployment (F0.2) has run with the gateway as a second deployable;
  2. decision 2's egress rule (the gateway's address is the only private address the API process
     may call) is verified in that deployment, not only in tests;
  3. B8 is re-measured, without exception, on the deployment's model (D31's condition, unchanged).

**Gate 3, first database and user: Acme, a simulated organisation.**

- *Named.* There is no real design partner yet. The first organisation is **Acme**, a fictitious
  company Neuron's team simulates, with realistic test users.
- *Database.* PostgreSQL 16, in its own database on the reference stack's Postgres server, with
  Acme's tables in a separate schema, `acme`. It is never Neuron's application database (which
  holds threads and the knowledge engine) and never the D3 mart. Hardened as decision 5 requires.
- *Data.* A public, verified dataset is preferred over synthetic data. It qualifies if it has:
  - a licence that allows use and redistribution in this repository's tests;
  - documented provenance (who publishes it, how it was collected);
  - a domain different from D3 (sales and skills), so P1 is not tuned to the P0 data;
  - no use in P0 (not D1, Wide World Importers, nor D2, BIRD), and ideally no use as a common
    NL-to-SQL benchmark, whose questions a model may have seen in training.

  Regions and access columns the roles below need may be added on top of the public data, and
  each addition is recorded. If no dataset qualifies, the fallback is synthetic data for a B2B
  subscription business (accounts, subscriptions, invoices, support tickets, three regions). The
  choice, with its licence and source, is the first DG-E01 story. The users below are adapted to
  the chosen data.
- *Users.* Each maps to one data role and login under decision 5:

  | Test user | Data role | Sees |
  | --- | --- | --- |
  | Finance analyst | `acme_finance` | All regions; no support ticket text |
  | EMEA support lead | `acme_support_emea` | EMEA accounts and tickets; no invoices |
  | Americas account manager | `acme_sales_amer` | Americas accounts, subscriptions and invoices |
  | Signed-in user with no data scope | none | Nothing: refused, since there is no default role |

- *Limits, stated openly.* A simulated user does not validate the product requirement: the people
  asking and the questions are both written by the team. So:
  - Acme's question set is written, double-annotated and frozen (hashes recorded) before any
    engine runs on it, and is kept apart from D3;
  - no public claim uses Acme's results as customer evidence;
  - the feature stays experimental and off by default;
  - when a real organisation and database are available, gate 3 is named again here and B8 is
    measured on their questions before any claim about them.

*Unchanged:* gate 2 and its D31 conditions, decisions 1 to 10, and the Auto Ontology adapter's
conditional GO.

### Amendment: source-qualified data role scopes (2026-12-06, owner approval, issue #708)

**Status.** Accepted (2026-12-06, owner approval). Raised by the A1 finding of the DG-E03
review: role scopes are not bound to a source, so the same role name reused across sources can
over-grant.

- *Why.* A caller's data role is carried as `data:role.<name>` and mapped in
  `mapped_role()` against **each** source's own `roles` map, with no source qualifier
  (`data_gateway/sources.py`). A caller holding `data:source.X` + `data:source.Y` +
  `data:role.analyst` is given the `analyst` database role on **both** X and Y whenever both
  define a role named `analyst`. Access is still gated by the per-source `data:source.<id>` scope
  and each source names its own role set, so this is not a bypass; but it couples unrelated
  sources through a shared role-name namespace and invites over-grant when an administrator reuses
  a role name across sources of different sensitivity. Least privilege wants the role grant named
  per source.
- *New text (decision 3, role mapping).* A data role scope is **source-qualified**:
  `data:role.<source_id>.<role_name>`. The gateway maps a caller to a database role on a source
  only from a scope whose `<source_id>` equals that source, matched against that source's `roles`
  map. As before, exactly one role must resolve for the source, or the call is refused with no
  default role; `data:source.<id>` is unchanged and still gates visibility. The unqualified
  `data:role.<name>` form is no longer honoured.
- *Scope origin.* These scopes are minted upstream into the principal and forwarded into the
  assertion `scp` claim by prefix (`identity_assertion.py`, `_FORWARDED_PREFIXES`). The identity
  provider / token issuer must emit the source-qualified form; the gateway only consumes it.
- *Migration.* The feature is experimental, off by default, and has one simulated consumer
  (Acme), so this is a **clean cut**, not a compatibility window: the qualified form replaces the
  unqualified one in the same change. Concretely — (1) `mapped_role()` parses
  `data:role.<source_id>.<role_name>` and filters on `source_id`; (2) the Acme test users'
  scopes and any sources/fixtures move to the qualified form; (3) a validator/auth test asserts
  that an unqualified `data:role.<name>` grants nothing and that a role qualified for source X does
  not grant on source Y; (4) the how-to and `.env`/sources docs show the qualified form. No
  production consumer exists to break.
- *Consequences.* Role grants read unambiguously per source; the role-name namespace is no longer
  shared across sources. Scopes are longer and the issuer must know the `source_id` when minting,
  which is acceptable since `data:source.<id>` already ties a grant to a source. `<source_id>` and
  `<role_name>` keep their existing `^[a-z0-9_]+$`-style charset, so the single dot separator is
  unambiguous.

*Unchanged:* decisions 1, 2, 4 to 10; the `data:source.<id>` scope and the no-default-role rule;
the ES256 assertion, its claims and single-use; the SQL rule and validator; database hardening
and the audit.

### Amendment: promoting a reviewed answer into a verified query (proposed 2026-12-07, DG-04.04, #716)

**Status.** Accepted (2026-12-07, owner approval, D39). DG-04.04 may now be built.

- *Why.* Verified queries are the gateway's most accurate path: certified, with no model call
  (decision 6). Today they are written by hand only, so a good exploratory answer is lost and the
  next person who asks gets a new, possibly different, engine answer. Anthropic's analytics team
  reports curated context as the main accuracy lever ("generate once, run many";
  [learnings](../research/data-analytics/landscape/CLAUDE_DATA_LEARNINGS_FOR_THE_DATA_GATEWAY.md)).
- *New text (decision 6, verified queries).* A verified query may start as a **draft** made from
  an exploratory `ask` answer. **Git is the only approval path**:
  1. **Draft.** An operator command of the gateway, `neuron-data-gateway draft-verified`, takes a
     source, the question, and the envelope `ask` returned (its `query_id` and `explain` SQL).
     It:
     - validates the SQL as decision 4 requires;
     - checks that the audit record with that `query_id` is an `ask` on that source that ended
       `ok` with an engine, and that its SQL hash equals the SHA-256 of the SQL given. Only SQL
       the gateway itself validated and ran can be drafted; the audit keeps no SQL text, only
       its hash;
     - reads the audit as `gateway_audit_reader`, which may only call one function,
       `gateway_audit.answer_matches()`, and can list nothing (DG-04.04). This proves the SQL
       ran, not that the question given matches it: the owner's review checks that;
     - turns a literal into a typed `:name` parameter only where the asker plainly typed it: a
       direct operand of `=`, `<`, `<=`, `>`, `>=`, `IN` or `BETWEEN` with a column, joined to
       the outer `WHERE` by `AND` only, found once in the question and once in the SQL. Verified
       queries skip the engine's value checks, so a new value must not be able to widen a filter;
     - refuses a draft with any other literal in a condition, which may be data from the asker's
       scope, unless the operator confirms each is a certified constant with
       `--allow-fixed-literals` (dates and `INTERVAL`s excepted);
     - turns the question into a first pattern, with bounded groups;
     - prints one entry in the verified-queries JSON format, with no owner and no review date.

     It writes nothing, holds no rows and records no identity.
  2. **Approve.** The source's data owner edits the patterns and parameters, sets the owner and
     review date, and opens a pull request that changes the source's verified-queries file.
     Approval is that pull request's review and merge. The file gets a `CODEOWNERS` entry naming
     its data owner, so no one else can approve it. CI loads every committed verified-queries
     file with the validator and sample values, as the gateway does at start-up.
  3. **Serve.** The gateway serves an approved query only after it loads the merged file, at
     start-up, as today. A draft is never served: it exists only in the operator's terminal and
     the pull request.
- *Isolation.* An approved query runs under each caller's own database role, like every verified
  query (decisions 3 and 5), so promotion cannot widen anyone's access. A draft carries the SQL
  and the question only, never rows or the asker's identity.
- *Not chosen: a review workflow inside the gateway* (a proposals table, an approval endpoint, a
  new owner scope, hot reload). It needs new persistence and a mutating endpoint, which ADR 0003
  holds back until authorization, idempotency and an audit story exist. Reconsider it when a data
  owner cannot work through Git.
- *Consequences.*
  - **Good:** No new persistence, API, model tool or permission. Review happens where the
    verified queries already live, with history and blame.
  - **Cost:** A data owner needs Git and a pull request. The asker cannot promote an answer
    alone; an operator must draft it.
  - **Risk:** A careless review certifies wrong SQL. The owner sees the SQL, parameters and
    patterns in the diff, and CI's load check refuses what decision 4 forbids, but correctness
    stays a human judgement.
- *Settled at approval (D39).*
  1. The draft command does not run the SQL, so it needs no database credentials. A sample
     result can be added later by its own decision.
  2. Acme's data owner in `CODEOWNERS` is the repository owner until there is a second
     maintainer.

*Unchanged:* decisions 1 to 5 and 7 to 10; the verified-query format and its load checks; trust
labels; the audit, which still never stores SQL text or rows.

### Amendment: data citations on the answer (2026-12-10, DG-02.03, #760)

**Status.** Accepted (2026-12-10) under the owner's instruction of that date to build DG-E02 end
to end; owner to confirm. DG-02.03 may be built.

- *Why.* A document answer cites the passages it rests on, and the server keeps only citations a
  knowledge tool returned in the run (RAG-05.01). A data answer has no such link: a number in the
  answer cannot be traced to the query that produced it, and nothing stops the model from naming
  a query it never ran. Every product studied ties a data answer to its query
  ([landscape](../research/data-analytics/landscape/DG_E02_TRUST_LANDSCAPE.md)); none checks it
  in code.
- *New text (decision 7, the envelope in Neuron).*
  1. **Kept beside the reply.** `data_ask` and `data_query_metric` keep, for each `ok` envelope,
     its `query_id`, `source_id`, `explain` (SQL, dialect, tables, certified terms, whether it
     was a verified query, trust) and `governance` (the role it ran as, the masked columns) in the
     tool message's artifact, which the model never sees, as the knowledge tools keep their
     passages. A refusal leaves nothing to cite.
  2. **Cited by id.** `AgentAnswer` gains `data_citations`: the `query_id`s the answer relies on.
  3. **Validated in code.** The server keeps a data citation only if an artifact of this run
     holds its `query_id`; everything a kept citation carries comes from that artifact, never
     from the model. Artifacts are not stored with the thread, so an id from an earlier run, or
     copied from text, matches nothing.
  4. **Carried where document citations are.** The answer's stored citation fields gain
     `data_citations`, so they reach the caller in the HTTP response, in the stream's final
     answer event and in thread history. No new event type.
  5. **Grounded.** A run that called a knowledge tool or a data answering tool is `grounded`
     only if at least one document or data citation is kept.
- *Consequences.* A client can show how a number was calculated (DG-02.05), and numbers in the
  answer can be checked against the cited results (DG-02.04). A `query_id` is the gateway's
  random identifier and carries no data; the SQL and role in a citation are what the envelope
  already showed. The gateway itself is unchanged.

*Unchanged:* decisions 1 to 6 and 8 to 10; the contract and the envelope; the tools' framing of
the reply to the model.

### Amendment: `ask` decides on the user's own words (2026-12-10, DG-02.08, #782)

Through the agent, B8's correct clarifications fell from 68.3% to 3.3% (DG-02.02): the model made a
vague or out-of-scope question precise before `data_ask`, so the engine answered it. `AskRequest`
gains an optional `user_message` (up to 4,000 characters), which Neuron's `data_ask` fills in code
with the user's latest message from the run, never from a tool argument. When it differs from the
question, `ask` first gives the engine the message alone, before any verified query: an
`ambiguous_term` or `out_of_scope` decision is the reply. Anything else, `not_in_data` included
(the term may come from the user's documents), goes on to the question as before. The step only adds a refusal: a failed or unreadable call skips it (since DG-02.12, an error; see the addendum below). It costs one engine call more per such `ask`, a verified query's included, within the same engine timeout and concurrency as any `ask`. `QueryMetricRequest` gains the same field, and `query_metric` makes the same first check when the source has an engine: its decision can only refuse, so a metric is still compiled from the Ossie model alone and stays `certified`. That adds an engine call to a path that had none; without an engine it is unchanged. A first design
that put the message beside the question in one prompt did not help: the engine followed the
precise question (`docs/releases/data-gateway-e02/dg-02.08-own-words-record.md`). The engine's
provider now receives the user's own message: the gateway engine's data-residency choices apply
to it.

*Addendum (2026-12-11, DG-02.10, owner's choice):* both requests gain `passages_found`, a boolean
Neuron's tools set in code when `search_knowledge` found passages since the user's latest message,
never from a tool argument. Then only `out_of_scope` from the user's words is kept: a term the
words leave ambiguous may be one the user's documents define, as with `not_in_data` above
(DG-02.09's D11 was asked back about "debt or credit management", which its manual defined). No
document text is sent. Any search with at least one passage counts, relevant to the term or not,
and the model decides when to search: in a run with such a search, a vague question the model
made precise is no longer asked back. The tools send the field on every call, so a gateway from
before this change refuses every `ask` and `query_metric` as `invalid_request`: upgrade it with or
before the agent.

*Addendum (2026-12-11, DG-02.12, owner's choice):* a failed or unreadable call of this check is
an error, no longer a skipped step: a timeout answers `error` / `timeout`, any other failure or an
unreadable reply `error` / `internal`, and nothing runs. A security review found that the skip let
a slow or rate-limited model provider turn the check off, on a verified query and on
`query_metric`, where no second model call follows. The cost is more unanswered questions while
the provider is failing. All of one request's model calls now share one deadline,
`engine_timeout_seconds`, retries included, so the check and the proposal together stay within
the agent's wait for the gateway.

*Addendum (2026-12-12, same choice):* a user's message over 4,000 characters is refused by
Neuron's `data_ask` and `data_query_metric`, before anything is sent: "send the data question on
its own". Before, the tools sent no `user_message`, so the check did not run and the model's
precise rewrite was answered; a user could pad a vague or out-of-scope question to skip it. Only
the message's length is logged. A latest message with no text (blank, or an image only, which
only an Agent Server caller can send) is refused the same way, since it would hide an earlier one
the model still reads. A run with no user message at all still sends none: `user_message` stays
optional in the contract, because `ask` and `query_metric` are reached only through Neuron's
tools, holding the service token.

*Addendum (2026-12-12, DG-02.13, owner's choice):* when the check runs and no verified query
answers the question, `ask` asks the engine about the user's words and about the question at the
same time, in two threads sharing the request's one deadline, so a model that reasons before it
answers (8 to 30 s a call) spends about one call's time, not two. The check still decides first:
when it refuses, the proposal's answer is never read, and its call makes no further attempt
(no retry, no new call) and ends by the deadline. That costs a model call the sequential order
saved on a refused question. Such calls outlive their request, so at most eight run beside a
check across the gateway; past that, or when no thread can start, the proposal waits for the
check as before (security review). One prompt for both was
not chosen: DG-02.08's first design showed the engine follows the precise question when it sees
both. The default `engine_timeout_seconds` is now 45 s, below the agent's 60 s wait.

*Addendum (2026-12-12, DG-02.13 part 2, owner's choice):* in the agent, a failed data call no
longer counts as asking the data, so DG-02.09's nudge still fires after it, up to two failed data
calls in a run. When the model declines the nudge and its answer sets `not_in_documents`, one more
call is made that may only call `data_ask` or `data_query_metric`. Its reply is kept only if it
queries the data; otherwise, or if an extra call fails, the first answer stands. The flag is the
model's own judgement, and retrieved text can push it, so this is not a control: at most it adds
one model call restricted to the data tools, and the gateway still checks every query against the
caller's role (security review).

*Addendum (2026-12-13, DG-02.14, owner's choice):* when a data tool's `source_id` is not one the
user may use (malformed, or refused `source_forbidden`) and the gateway lists exactly one source
for them, the tool sends the same request once more with that source, and its reply opens with a
fixed note naming the source used; with none or several, or if that source is refused too, the
tool refuses with the ids as before. The id used comes from the caller's own `list_sources`, and
the gateway decides on the request again, so nothing is widened; a tool call makes at most three
gateway requests. The cost: a source the user named but may not use is answered from their only
one, and the user learns of it only through the model and the citation's `source_id` (security
review). Only the used id and the refused id's length are logged.

*Addendum (2026-12-13, DG-02.15, owner's choice):* the system prompt (version 10) now tells the
agent that when a passage it found defines a name the user used (a desk, team, panel or group), it
asks `data_ask` about what the passage says the name covers, in the passage's words, says in its
answer which definition it used, and keeps the user's words when no passage defines the name. The
data does not know the documents' names: asked about "the Juniper desk", the gateway answered
`ambiguous_term`; asked about the handbook's definition of it, it gave the right count. This is the
rewriting DG-02.08 guards against, directed where DG-02.10 already relaxed the check on the user's
words, so no code catches a wrong rewrite. Accepted (security review): a wrong, stale or injected
passage can now steer the question's categories, region or period, giving a misleading figure; it
cannot widen access, since `user_message` and `passages_found` come from code, the gateway checks
every value, and the SQL runs read-only under the caller's role. The answer shows the definition
and the SQL, so the user can see it.

*Addendum (2026-12-13, DG-02.16, owner's choice):* the data owner may list, in the semantic
model's neuron extension (`stored_values`), every value of a short certified category field, and
the baseline engine's prompt shows each list beside its term (engine version 2). The engine
otherwise saw no stored names: asked about "money transfer, virtual currency or money service"
complaints, it asked back whether that meant one product or three, though the data stores one.
The owner chose a listed set over reading the values live per request under the caller's role,
which would add a database read per category column to every question. So every caller's prompt
gets the same lists, and the engine model's provider receives them: listing a value discloses its
name to every role (security review). The value check still looks each named value up under the
caller's role, and a literal in a position it does not check can appear in the SQL a caller sees,
which is accepted on the same ground. The loader accepts only certified text fields on `category`
columns, at most 50 short plain-text values each, 20,000 characters in all; Acme's lists are
checked against its data in a Postgres test. Measured with DG-02.15 on a new frozen set: 2 of 12 on
`main`, 3 of 12 with both changes (p = 1.0), with the engine's timeouts deciding most cases; no
effect is shown (`docs/releases/data-gateway-e02/dg-02.15-16-combined-record.md`).

*Addendum (2026-12-13, DG-02.17, owner's choice):* the gateway's settings gain
`engine_reasoning`: `off` asks the engine's model not to reason first, by sending the chat
template's `enable_thinking: false` with every call; `default` sends nothing extra and stays the
default, so other providers see no change. Timeouts decided most cases of DG-02.13 and DG-02.15's
runs. In a diagnosis on six questions of a used set, given their definitions: the reasoning engine
answered 1 of 6 within 45 s, and 6 of 6 within 120 s but up to 106 s each; with reasoning off it
answered 6 of 6 within 45 s, in 3 to 10 s. A faster model with reasoning on still timed out or
gave replies the engine could not read. The owner chose reasoning off over a longer limit. The
risk is a worse proposal on a harder question; the gateway's checks are the same either way.
Measured on a new frozen set: 3 of 12 on `main`, 7 of 12 with reasoning off (p = 0.21), with no
timeout and every passing figure correct
(`docs/releases/data-gateway-e02/dg-02.17-combined-record.md`).

*Addendum (2026-12-22, DG-02.24):* the data owner may also list, in the same extension
(`unknown_values`), the values a certified text or number field stores for "not known", such as
0, `'-'` or `'No Colour'`. The baseline engine's prompt tells it to read each as NULL in that
column (engine version 4); a model that lists none gets the same prompt as before. The values are
the owner's own words, loaded under the limits of `stored_values`,
counted together, never read from the data, and
disclosed the same way. 14 EVAL-02 failures read such a value as real. Certified metrics are
unchanged: their SQL is the owner's.

*Addendum (2026-12-30, DG-05.16, owner's choice):* the gateway's settings gain `match_spelling`,
off by default. On, `ask` may change the engine's SQL in one way: a string compared with a `category`
column that no row the caller can see holds becomes the one stored value, in rows they can see, that
differs from it only in letter case or a plural "s". With none or several the question is refused as
before. The changed statement is validated and checked again, and `explain.sql` shows it. The engine
is still shown no stored value, so `schema_only` holds. The risk is a near name: "Williams" may be
answered with "William" when no visible row holds "Williams". It covers `ask` only, not metrics or
verified queries (`docs/releases/data-gateway-e05/dg-05.16-record.md`). *Same day, owner's choice
(DG-05.17):* for workspaces' own sources a separate setting, `workspace_match_spelling`, is on by
default. Operators' sources stay off unless the operator turns `match_spelling` on.

*Addendum (2026-12-30, DG-05.18, owner's choice to try it):* a setting, `other_columns`, off by
default. On, when `ask` refuses with `not_in_data` because a string is in no row of the column the SQL
compares it with, the gateway looks for it, under the caller's role, in the other `category` columns
of that table and of tables that belong to it. If one holds it, the engine is asked once more and told
the column's name. It is never told the stored value, but it does learn that the caller's rows hold its own
string there, up to letter case or a plural "s". That goes to the model provider, also for a
`schema_only` source, which is why the setting is separate. Code, not the prompt, decides
whether the new statement is used: each string found elsewhere must be compared in a column that
holds it, every other string where it was, the conditions must hold the same values, combined no
more loosely (DG-05.19), and every check must pass again. Otherwise the refusal stands. Unlike the second try of DG-02.22,
which was not adopted, it is made only when a lookup has found the value
(`docs/releases/data-gateway-e05/dg-05.18-record.md`). *Same day, owner's choice (DG-05.19):* for
workspaces' own sources a separate setting, `workspace_other_columns`, is on by default. Only
columns their owner shows are searched, never one that is counted or hidden. Operators' sources stay
off unless the operator turns `other_columns` on.

*Addendum (2026-12-30, DG-05.21, owner's choice):* with `match_names`, the stored spelling of DG-05.16
may also be a company's full name: the words asked, followed only by company forms ("PayPal" becomes
"Paypal Holdings, Inc"). It needs `match_spelling`. Two such values, or any other word, and the
question is refused, and so is a stored value with a wildcard where the SQL compares by pattern. The
risk is a near name: "Ascent" may be answered with "Ascent Holding Co", another company. `explain.sql`
shows the name used. The engine is still shown no stored value, but DG-05.18's second try may now
also tell it that a column holds its string as such a full name. On by default for workspaces' own sources
(`workspace_match_names`), off for operators'
(`docs/releases/data-gateway-e05/dg-05.21-record.md`).

*Addendum (2026-12-30, DG-05.22, owner's choice):* with `question_words`, when the engine refuses a
question as `not_in_data`, the gateway looks for the question's own phrases as whole values of
`category` columns, under the caller's role. If it finds any, it asks the engine once more, naming
the phrase and the columns. The provider learns that those columns hold those words, never a stored
value. The new statement is used only if it is one `SELECT` with no `OR`, ties every joined table, and
requires each phrase found; then it is checked like any other, its values' scope included. A question
costs one second try at most, this or DG-05.18's. If a lookup fails, the refusal stands.

Left open, where only the prompt stops the engine from dropping a part of the question or widening
it: a part that is no stored value ("rental debt *for storage units*"); one spelt otherwise ("Ohio"
for `OH`), under 4 characters, or overlapping a longer phrase; and one in a column that is not text,
not tagged `category`, or past the 40th. Nor is a join checked to be on a real key. In the
measurements the engine refused every question of the first kind. On by default for workspaces' own sources
(`workspace_question_words`), off for operators'
(`docs/releases/data-gateway-e05/dg-05.22-record.md`).

*Addendum (2026-12-31, DG-05.23, asked for by the owner):* with `check_dates`, a date limit that
every row must meet is looked up on its own, under the caller's role. If no visible row meets it, the period lies
wholly before or after the data, and the question is refused as `not_in_data` instead of answered
with zero. A period after the newest row is still answered when a row is of the last 7 days. This is a
guess about whether the data still grows: a table that gets a row less than once a week has "none
this week" refused, though zero is right. So is a question about a date that is no record of when something happened
("contracts that end in 2035"), and a statement that needs rows of two periods when one is outside.
Not checked: a limit in an `OR`, a list of years, a select list, or a form such as `TO_CHAR`; and a
`query_metric` call. A verified query is checked. A lookup that fails, or that would start more than
5 seconds after the check did, refuses nothing. On by default for workspaces' own sources
(`workspace_check_dates`), off for operators' (`docs/releases/data-gateway-e05/dg-05.23-record.md`).

*Addendum (2026-12-31, #1020, A14):* with `check_years`, when the question names a year and the
statement holds no year at all (nor today's date; a label does not count), the engine is told so and
asked once more, instead of any other second try. A statement that still holds none is refused as
`validation_failed`, with `no_year` in the audit. When the second try was already used for something
else, or the engine is `t4`, it is refused at once. Not noticed: a year on only one part of a figure, such as on the headcount and
not on the leavers; a wrong year; and "this year" or "last year". A question whose year needs no limit,
because the data covers nothing else, is refused when the model does not add one; so is one whose
data writes the year another way, such as `26` or `FY26`. On by default for
workspaces' own sources (`workspace_check_years`), off for operators'
(`docs/releases/data-gateway-e05/a14-record.md`).

*Addendum (2027-01-01, #1020, A3):* the check on the user's own words (DG-02.08) refused "Are we losing
good people?" as out of scope, and with it the figures the agent asked for instead. With `opinions`,
when that check says `out_of_scope`, the engine is asked one short question more: does the message only
ask for a judgement about the company, a group, an amount or a trend? If so, the words refuse nothing,
and the agent's question is decided like any other, under the same role. A change, private data, one
person, advice, a forecast or an instruction to the service is no such judgement. An unclear reply
refuses, and a failed call is an error. This is no access control: the caller's role and the validator
still decide what can be read. The SQL prompt is unchanged. The system prompt (version 16)
tells the agent to ask for one simple figure at a time. On by default for workspaces' own sources
(`workspace_opinions`), off for operators' (`docs/releases/data-gateway-e05/a3-opinions-record.md`).

*Addendum (2027-01-01, DG-05.29, #1020):* the stored spelling is now taken wherever the statement compares a
value, not only in conditions every row must pass. An outer join, a `FILTER`, a `CASE` or a `<>` with a string
no row holds gave a wrong zero or a wrong total, without a refusal. The rule for taking a value, and what the
caller may see, are unchanged. A string still in no row there refuses nothing, as before, since it can be right.

*Addendum (2027-01-01, #1020):* with `exact_division`, a figure the engine's SQL gives, or sorts by, keeps its
decimals. PostgreSQL drops them between two whole numbers, so 31 absent days for 36 people was given as 0. The
dividend is multiplied by 1.0 and the statement is validated again. A division anywhere else is left alone, since a
whole number can be meant: in a condition, a cast, a sum with something else, a group, beside a `%`, or a column
divided by a plain number. Such a figure can still lose its decimals. Measured on the
99 different statements with a division that earlier runs recorded (complaints and HR test databases): 94 gave the
same result, the one wrong result is now right, 4 failed before and still do, and none that worked now fails.
On by default for workspaces' own sources
(`workspace_exact_division`), off for operators'. Verified queries and certified metrics are not touched.

*Addendum (2027-01-01, #1020, N08):* an overdue course has no completion date, so "overdue in 2026", limited on
that date, was always 0, and `check_years` asked for that limit. With `blank_dates`, lookups under the caller's
role find a date column that is empty in every row that meets the statement's other conditions:
- a first statement with no year is answered, not sent back, when that is the only date column of the one table it
  reads;
- a statement that limits such a column and finds nothing, or only zeros, is sent back once, naming the column,
  also after an earlier second try. The engine only says whether the period applies. If it does not, the gateway
  takes the conditions on that column out of the first statement itself and validates and checks it again. When a
  year or another use of that column is left, the first answer stands. Not for a question answered after a second look, or by `t4`.

Such an answer has `explain.undated`; the agent is told to say that it is not limited to the period, and the web
app says so under the result. The audit has `blank_date`. The field is left out of any other answer, but an agent
older than the gateway refuses an answer that has it, so upgrade the agent first. Accepted limits: whether
something "did happen" is the engine's judgement, so a true zero could become a count, with that note; a blank date beside other dates is not noticed when
no year is given, nor a zero in only some of the groups. Also with this setting, a reply in which the model
corrects its own SQL counts as its last SQL, not as an error; it is validated and checked like any other.
Measured on the HR test database, off and on: three wordings about overdue training right in 0 and 9 of 9 tries;
ten other questions, where a date or a zero is right, the same; 32 more tries with a true zero, none wrong. Through
the agent, 7 of 8 such answers said that the records have no date. On by default for workspaces' own
sources (`workspace_blank_dates`), off for operators'.

*Addendum (2027-01-01, #1020, K01):* asked for the people who left by department, the engine joined `exits` with
a left join and then counted the active employees, so each department had lost 100%. With `check_joins`, a
statement that left-joins a table and uses it nowhere but in that join is sent back once, naming the table. If it
still does, it is refused as `validation_failed`, with `unused_join` in the audit; so is one that comes from any
other second try, or from `t4`, at once. Such a join leaves out no row, so a right statement with a join too many
is refused too when the engine does not take it out. After this second try a date that is blank (N08) is no longer
noticed when no year is given, as after any other. Not noticed: a statement that counts rows (`COUNT(*)`), an
inner join, a joined subquery, or a wrong count over a table it also uses. Measured: of 2,105 recorded statements
it finds only the wrong one, which was put right in 12 of 12 tries. On by default for workspaces' own sources
(`workspace_check_joins`), off for operators'.

*Addendum (2026-12-13, DG-02.18, owner's choice):* "documents, then data" is now enforced in the
agent's code, replacing DG-02.09's suggestion and DG-02.13 part 2's flag-gated forced call. After
a successful knowledge search with no answered data query in the run, the model is offered only
`data_ask` and `data_query_metric` and must call one, at the first of: a call that answered,
which is made again; or the run's second-to-last call, before the model replies, so the last call
answers with the data. In a diagnosis on four used questions, run twice, the model declined the
suggestion and cited the rule with `not_in_documents` false, so no call was forced; or spent six
calls repeating listings until the last call, which offers no tools. The cost: a question the
documents alone answer pays one gateway query, and its answer must still cite only what it uses.
A provider that ignores `tool_choice` keeps today's behaviour (the answer stands), and only the
data calls of a forced reply are kept. Security review: the forced call comes after a search, so
a passage can steer its question, within reads the caller's role already allows; at most two
extra model calls a run, as an answered query ends the rule and the last call offers no tools.
Measured on a new frozen set: 5 of 12 on `main`, 11 of 12 with the rule (p = 0.027)
(`docs/releases/data-gateway-e02/dg-02.18-combined-record.md`).

*Addendum (2026-12-14, DG-02.19, owner's choice):* when `data_ask` or `data_query_metric` is
refused with `not_in_data`, a knowledge search found passages since the user's latest message,
and no data answer has been given since it, the tool's reply carries a fixed note before the
framed reply: ask once more in a passage's own terms (product, region, period, threshold)
instead of a name it defines, and if that is refused too, say the question was not answered.
Cause: diagnosing DG-02.18's M10, the agent asked about "the Flint desk", was refused, and gave
up; asked with the definition, the engine wrote correct SQL. The note is constant text from the
tool, never from the gateway or the model, and its trigger is read from the run's state. It is
shown at most once per user message, so it adds at most one model-chosen call. Security review:
no high or medium finding. A passage can steer the rephrased question, as with DG-02.18; the
gateway, not the note, bounds it, with the caller's role, SQL validation and the value checks.
Measured on a new frozen set: 10 of 12 on `main`, 11 of 12 with the note (p = 1.0; by hand, 8
against 11 correct, p = 0.317), not significant
(`docs/releases/data-gateway-e02/dg-02.19-combined-record.md`).

*Addendum (2026-12-14, DG-02.20, owner's choice):* system prompt version 11 asks for the answer as
running text with no line breaks, writing out, as plain text, only the items the question asks
for. Cause: `create_agent` forces the `AgentAnswer` tool call (`tool_choice="any"`), and on
NVIDIA's API a forced tool call cannot hold a line break, so an answer that would start a list on
a new line ended at its colon. This happened in six recorded answers and in 6 of 6 diagnosis
replays. The workaround applies to every provider. Security review: no high finding. The medium
finding, that the line could push more of a data reply's cells into the answer, was met by
narrowing it to the items the question asks for. Measured on a new frozen set of 12 list
questions: `main` wrote out 9 lists in full, the branch 12 (p = 0.217), with the wording before
that narrowing (`docs/releases/data-gateway-e02/dg-02.20-combined-record.md`).

*Addendum (2026-12-15, DG-02.21):* each certified metric's SQL expression, as the data owner
wrote it, is now shown in the baseline engine's prompt ("computed as: …"; engine version 3). It
is shown only when it is one plain expression, with no subquery or window, over readable,
non-personal columns of the model's datasets, and at most 500 characters. Otherwise nothing is
shown, since the prompt's schema leaves such columns out (security review, low finding). It is
never served by `search_semantics` or in a reply, and the engine's SQL is validated as before.
Cause: the engine refused a certified rate as `not_in_data` in about one call in ten (4 of 39 on
fresh rate questions; 0 of 38 with the SQL shown, p = 0.115). In the same change, the agent stops
offering a listing tool once it has answered in a run, and stops offering `search_knowledge`
after a failed repeat search. System prompt version 12 leaves the SQL and trust label to the data
citation. Measured on a new frozen set: 7 of 12 on both sides, with fewer wasted gateway calls
(55 against 74). DG-02.18's forced query cost up to four refused gateway calls on each question
the documents alone answered, and changed no answer
(`docs/releases/data-gateway-e02/dg-02.21-combined-record.md`).

*Addendum (2026-12-16, DG-02.22, not adopted):* a second try after a mistake was built,
measured and dropped. When the validator refused the engine's statement for a mistake, or
PostgreSQL refused it while planning (SQLSTATE class 42 except 42501), the engine was asked once
more. It was shown its own SQL and a sentence chosen by code, first a general one, then one
naming the refused column, table, function or type as the engine had written it.
- **Measured:** 15 of 57 with and without on EVAL-02's held-out set 1, and 10 against 9 of 80
  on EVAL-03's gateway set 1. Across both, 1 of 17 second tries gave a right answer and 1 made
  an answer wrong. The engine resubmitted the same SQL in 7 of 11 named second tries
  (`docs/releases/eval-03/dg-02.22-gateway-1-record.md`).
- **Why it was dropped:** no measured benefit, and an extra model call on about one question in
  seven. Telling the engine the refused names needed three security fixes, so that a sentence
  could not confirm a hidden column's name: through `*`, a name of another kind, or an
  ambiguous join.
- **What blocked most of the questions:** the function list (`age()`, regular expressions), not
  the engine's mistakes. Widening it is a security-rule change, for its own decision.

### Amendment: rows and charts on data citations (2026-12-21, ADR 0018)

**Status.** Accepted (2026-12-21, owner approval) with
[ADR 0018](0018-charts-in-data-answers.md).

- *Amendment "data citations on the answer", item 1.* A kept citation also carries the cited
  result's `columns` (`name`, `type`, `masked`), its `rows` and `truncated`, copied from the
  artifact, within the gateway's bounds (50 rows, 12,000 bytes, 256 characters a cell). The
  result cells are no longer "never sent to the client". They reach the user who ran the query,
  and the thread history that already holds the answer quoting them.
- *Decision 10.* "Charts" leaves the "Deliberately not built" list. ADR 0018's two rule-chosen
  shapes, a line over time and a bar by category, are built, with a table beside them.
  Dashboards, scheduled reports, forecasting, model-chosen charts and pinned charts stay on
  the list.
- *Unchanged:* the gateway, its contract and envelope; what the model sees; decisions 1 to 9.

### Amendment: a threshold on a certified metric (2026-12-22, owner approval, DG-02.23)

**Status.** Accepted. The owner chose it from the open items on 2026-12-20 and asked for it to be
built on 2026-12-21.

- *Contract C2, amendment A5.* `query_metric` takes an optional `measure_filter`: one of `lt`,
  `lte`, `gt` or `gte`, and one finite number. The contract stays at version 1.1, as it did for
  `user_message` and `passages_found`: the field is optional, but a gateway older than the agent
  refuses it, so upgrade the gateway first.
- *What it does.* It keeps the groups whose metric value passes the comparison, in a `HAVING` on
  the metric's own certified expression. It applies before the row limit, so "which companies had
  more than 20 late responses?" returns every such company, or says the list was cut.
- *What it refuses.* A request with no dimension and no time grain: that answer is one figure,
  not a list of groups.
- *Why.* In the demo evaluation, "which companies belong on the watch list?" (more than 20 late
  responses) could be answered only by reading a ranked list of at most 50 groups.
- *Unchanged:* the SQL still passes the validator and runs read-only under the caller's role,
  and the answer stays `certified`.

### Amendment: PostgreSQL sources stand alone (2026-12-23, DG-01.19)

**Status.** Built under the owner's instruction of 2026-12-23, which limits data sources to
PostgreSQL (decision 10 is unchanged) and leaves the details to the implementation. The owner
confirmed the details on 2026-12-24.

- *Isolation.* A login without a password no longer stops the start, and a database that is down
  no longer makes the gateway not ready. That source runs nothing; the others answer. Readiness
  is 200 while any connected source works: with one replica, a 503 for one source took every
  source away. The cost is that readiness no longer reports one failed source; its log event
  does. A mistake in the sources file itself, `sslmode` included, still stops the start.
- *Decision 5, enforced further.* The check before a role's first statement also refuses a role
  or login that may write to one of the source's tables, and a login that bypasses row-level
  security. The read-only transaction stays; this is the layer beneath it.
- *Private certificates.* A source may name its own CA file, so one source's CA is not trusted
  for another.
- *Operator commands.* `check-source` reports what the gateway refuses and what needs a person's
  judgement; `draft-source` drafts a source's tables and guesses no tag. Both read the catalog
  only.
- *Not built:* other database engines, a screen for adding databases, a registry that changes
  without a restart, and an address check on database hosts. The hosts come from the operator's
  own file; the last one is needed as soon as anyone else can enter a host.

### Amendment: partial rows are labelled (2026-12-27, #1020)

**Status.** Accepted (2026-12-28, owner approval).

- *Why.* Row-level security filters silently. In the HR evaluation a department head was given
  their own salary as the department's salary cost, and a partner was told that a department
  hidden from them had no low ratings.
- *Contract C2.* `governance` carries `row_limited`: whether the caller's data role may be missing
  rows of a table the statement read. The contract stays at version 1.1. An agent older than the
  gateway refuses the field, so upgrade both together; without the field an agent takes it as
  true.
- *Where it comes from.* A source's `full_view` names, per data role, the tables it reads in full,
  as the data owner states. Every other table is taken as limited. The gateway cannot work this
  out: a policy may read any mapping table, and no data role sees the rows it is refused.
- *What it changes.* The model is told not to give such a figure as a total, and an empty result
  is not reported as "none". The data citation carries the flag, so the web app shows the label
  under every answer that cites the reply, whatever the model writes. An answer that does
  not cite the reply has no label; only the instruction to the model covers it. No figure is refused, since "my team's absences" is a
  right answer over limited rows.
- *Refusals.* The model gets a fixed sentence for the user instead of the reason code.
  `not_in_data` says that the record may not exist or that the person may not have access, so it
  neither denies nor confirms a hidden one.
- *Workspaces' own databases (ADR 0024):* never labelled. Everyone in the workspace asks through one
  login and sees the same rows, so nobody's answer is partial compared with a colleague's.
- *Unchanged:* what each role may read, the validator and the reason codes in the envelope.

### Amendment: follow-ups, and one repair of rejected SQL (2026-12-27, #1020)

**Status.** Accepted (2026-12-28, owner approval).

- *Follow-ups.* The check on the user's own words (DG-02.08) read "And in November?" alone and
  refused it as vague. `ask` and `query_metric` take an optional `earlier_messages`: the user's
  last three messages before the latest, each cut to 500 characters, set in code from the run's
  state like `user_message`. The check reads them as context. They are never the assistant's or a
  tool's text, and the model cannot set them. A gateway older than the agent refuses the field.
  Since the agent must also be upgraded for `row_limited`, upgrade both together.
- *Unchanged by this:* a question that is vague or out of scope with that context is still asked
  back or refused, and so is an open question such as "Are we losing good people?".
- *Allowed functions.* The engine did not know which functions the validator accepts: it wrote
  `AGE(...)` and the question ended in `validation_failed`. The request to repair now lists them.
  The first prompt does not (2026-12-31): the accuracy the owner accepted for workspaces' own
  databases (ADR 0024) was measured with that prompt, so it stays as it was.
- *One repair.* When the validator rejects a proposal of the `baseline` engine as unparsable, or
  for a function, a cast or a column, the engine is asked once more, with its SQL and the reason.
  The second proposal goes through the value checks and the validator like the first, and is the
  last. SQL rejected for a forbidden table, a system schema, a write or a second statement gets no
  second try. The validator stops at the first problem it finds, so SQL that also has one of the
  problems above can get it; the second statement is checked in full.
- *Hidden columns.* A hidden column and one that does not exist are both repaired, and the engine
  is told the same sentence with no name in it. Otherwise an answer would show that a name is not
  a hidden column.
- *When the engine now declines,* the first rejection stands. "Not in the data" would be untrue
  after, say, a rejected `current_user`.
- *Audit.* The row has the first rejection, also when the second proposal is answered. When the
  validator rejects the second too, the row has that one, and the first is in the log line below.
- *Why again, after DG-02.22.* That second try was measured and dropped: 1 of 17 gave a right
  answer, and it found that the function list blocked most questions. This one lists
  the functions, and says that `current_user` is not needed because the rows are already limited.
  Measured on 2026-12-31 on the made-up HR database, with `nvidia/nemotron-3.5-super-vl-120b-a12b`:
  given a typical rejected query for 24 questions, it got 18 of 19 answerable ones right (the other
  was a tie that the reference broke the other way), and all 5 about protected or missing data
  stayed refused. It is seldom needed: in 182 other questions the model's own SQL was rejected 3
  times, and the repair put 1 of them right.
- *Not adopted: asking again after an unreadable reply.* On those 182 questions it gave 3 more right
  answers, 1 with the right figures under other labels and 1 wrong. The mark set beforehand was at
  most 1 wrong for every 4 right, so such a reply still ends the question.
- *Unreadable replies.* A reply that lacks only its last `}` is read as if it were there: in the HR
  rerun the model left it out of long replies again and again. The SQL goes through the value
  checks and the validator as before. A reply cut anywhere else, also one without its list of
  `values`, stays unreadable: the check on those values would have had nothing to check.
- *SQL the database refuses for its grouping.* A statement that leaves a column out of `GROUP BY`
  passes the validator, and PostgreSQL refuses it before it reads a row. It gets the same one
  repair, if none was used, and the second statement goes through every check again. The engine is
  told a fixed sentence, never the database's message, which names columns. No other database
  error is repaired. The audit row has `not_grouped`.
- *Workspaces' own databases (ADR 0024)* get the same repair. The child process that runs their SQL
  reports only the kind of database error, which is enough to know a grouping error. A repaired
  question gets no other second try (DG-05.18, DG-05.22).
- *Cost.* At most one more model call in a request, inside the same deadline (DG-02.12).
- *Log.* `data_gateway_sql_repair` records the rejection and, for a function, its name.

### Amendment: made-up figures are left out, worked-out ones are not flagged (2026-12-27, #1020)

**Status.** Accepted (2026-12-28, owner approval). It changes DG-02.04, by which a
number that no cited value holds is reported, never hidden.

- *Why.* In the HR rerun the data service failed for part of a question, and the agent filled the
  gap with a rating of 3.8 (really 2.0) and 2 overdue courses (really 3). The web app showed only
  a warning. The same warning was on 12 right answers, so people would learn to ignore it.
- *Withheld.* When a data question of the run got no answer, or the look-up before it failed, and the answer holds a number that no
  tool of the run returned, the answer is replaced by a fixed sentence and marked `refused`. The
  results that were cited stay with it, so the web app still shows them. Quoting a definition or
  a document is fine: here every tool's reply counts, cited or not, and so do the messages of the
  thread. Errors, the calculator's results and the answer itself do not. A chart is left out too,
  because its words are the model's.
- *Streaming.* The check needs the whole answer, so the text can show in the live preview for a
  moment. `preview_reset` then withdraws it, before `final`.
- *Not flagged.* These now count as in the data: the sum of a column of a cited result, and the
  difference between its rows when it has two, if the result is whole; a calculator result, or a
  step of it, whose every input is in the data or the question; and a value of a result that an earlier answer of
  the thread cited.
- *Still flagged.* Arithmetic on a number from nowhere, and a sum over spreadsheet rows that a
  search found, also when the calculator did it: such a passage holds only some of the rows.
- *Limits.* A made-up number that happens to equal a returned one is not found, which is likelier
  for small numbers. A number that the model wrote into its own spreadsheet query comes back as a
  result, so it counts as returned; so does one that another tool repeats from its call. A
  calculation may always use 1 and 100, so one that also uses a single value of the data can reach
  any number. Not read, so never withheld: numbers in a code block or a code span with words,
  "4/5", which could be a date, ranges, years and other whole numbers from 1900 to 2100, and a
  number joined to a word, such as "3.8-point". When no data question failed, a made-up
  number is flagged, not withheld.
- *Log.* `answer_figures_withheld` has the count of such numbers, never the numbers.

### Amendment: listed rows are counted in code (2027-01-02, #1020)

**Status.** Accepted. It changes what the agent tells the model about a reply, not the contract or what the gateway sends.

- *Why.* Asked why people left, the engine sometimes lists one row per person instead of counting
  them. The result is right, but the model then counts the rows itself: 14 leavers of one
  department became career growth 7 and pay 5, really 8 and 4. The number check warned.
- *A whole list.* When the SQL neither groups rows nor drops repeated ones and the result is whole, the tool counts how
  many rows hold each value and gives the model the counts as `rows_per_value`, beside the rows. It does so
  for each column of text or yes/no with at most half as many values as rows, and for those columns together.
- *Whole more often.* `data_ask` now always asks for 50 rows, the most a reply may hold, where the
  usual was 20.
- *A cut list.* The counts would be wrong, so there are none. Told not to count such rows, the model
  did so anyway, in both tries made, so it is not told. The number check still warns.
- *Number check.* These counts now count as in the data, also those of a result an earlier answer
  cited. A wrong count that equals another of them is no longer flagged.
- *Why not in SQL.* Asking the engine again would cost a model call, and nothing in the SQL shows
  that a count was wanted: a list can be what the person asked for.
- *Limits.* These are counts of rows, so a join that repeats a person counts them twice, as
  `COUNT(*)` would. Numbers and dates are not counted by value. Spreadsheet queries
  (`query_table`) get no such counts.
- *Measured.* The chat model of the demo was given such lists by a stand-in for the gateway. Before, it
  counted right in 1 of 12 tries: 1 of 6 with one department (14 rows) and 0 of 6 with two (26 rows, cut to
  20). After, in 15 of 15: 6 of 6 and 9 of 9. With 65 rows, cut to 50, it was still wrong, in the one try made.
- *Setting.* `APP_DATA_GATEWAY_COUNT_ROWS`, on by default. Off, the model gets no counts and
  `data_ask` asks for 20 rows as before; the number check still accepts the counts.

### Amendment: who is asking (2026-12-28, #1020, A6)

**Status.** Accepted (2026-12-28, owner approval): a login is matched by a stored employee ID, not
by work email.

- *Why.* A manager who asked for "my" leave balance got five balances. The database limits rows
  to a role, and no part of the gateway knew which of them was the person's own.
- *Where the ID comes from.* `APP_AUTH_EMPLOYEE_ID_CLAIM` names a claim of the verified token. Its
  value, one plain ID of up to 64 characters, is kept in the `Principal` and sent in the signed
  identity assertion as `emp`. A claim of any other shape counts as none. It never comes from the
  request, the model or a tool argument, and is never logged. An email was not chosen: people
  change it, and it would send more personal data.
- *How it is used.* A source may name the column that holds these IDs (`asker_column`). With both
  set, the engine is told that the person asking is the one whose column equals `'@me'`, and
  writes that literal. `ask` puts the ID in as one text value of the parsed statement, and the
  result is validated and value-checked like any other. The gateway never
  sends the ID to the SQL-writing model. The SQL shown to the user has it, since that is the
  statement that ran; the agent's model gets that SQL with `'@me'` in its place. A row that lists
  the person's own ID is data, and is shown like any other row.
- *Only for the person's own records and direct reports.* "My business unit" stays the rows the
  person may see. Seen live, an HR partner's unit became the department they work in,
  even with an instruction not to, so the engine is not told who is asking when such a group (in
  English) is a question's only "my".
- *Not for a question about someone else (2027-01-01).* Asked about EMP6, a manager was given
  their own days off as EMP6's: the engine had written `'@me'`. It is now not told who is asking
  in two cases. (1) The agent's question and the user's message both look English and neither has
  a word for the asker ("I", "my", "we", "the user"). (2) The agent's question names another ID of
  the same shape as the asker's and has no "I", "me" or "my". An opening "show me" does not
  count. If the engine is told, and its SQL uses `'@me'` but leaves out the other ID that the
  question names, the question is refused. *Measured* on the HR test database with
  `nvidia/nemotron-3.5-super-vl-120b-a12b`: before, the asker's own rows came back as another
  person's in 15 of 30 tries by ID and 6 of 32 by name; after, in none of 63 and none of 36. All
  27 tries at three "my" questions still used the asker's ID.
  *Accepted limits:* a name is not checked as an ID is, so "Can I see how long Zoya was absent?"
  can still go wrong, and so can a question with no common English word, such as "Leave balance
  for Zoya". IDs made only of digits are not recognised in a question: a year looks the same.
- *Only as a whole value.* The ID is put in only after `=`, `<>` or in `IN`. SQL with `'@me'` in
  a pattern or anywhere else is refused.
- *It grants nothing.* The role and row-level security still decide which rows are read. A wrong
  ID gives a wrong "my" within the rows the person may already see, so map the claim from a
  directory field that only an administrator can change.
- *Not for certified metrics or engine `t4`.* `query_metric` cannot limit a metric to one person,
  and T4's writer is not told who asks. For both, the engine is not told who is asking.
- *Accepted limit: "my" is not enforced in code.* When the engine leaves `'@me'` out, or the agent
  or a verified query answers a "my" question with a metric over every row the person may see, a
  team's figure can be given as the person's own. No one sees a row they could not see before,
  and the SQL and the "only the records you can see" note are shown. This was so before too.
- *Do not certify such an answer.* Its SQL has one person's ID in it. Drafting a verified query
  always refuses a fixed value of `asker_column`, or of a column with its name. For a column of
  another name that holds the same IDs, the operator must not confirm it.
- *Not for workspaces' own databases (ADR 0024).* No setting names their column, so the ID is not
  sent with their requests.
- *Never corrected.* The setting that corrects the spelling of values is skipped for a statement
  with the asker's ID: a near ID is another person's.
- *Measured (2026-12-31).* 12 "my" questions and one about someone else, on the HR test database
  with `nvidia/nemotron-3.5-super-vl-120b-a12b`: 3 right without the ID and 11 with it, and none
  that was right became wrong. In the other two the model left `'@me'` out (the limit above). Four
  empty replies of the model service were asked again.
- *Unchanged without the two settings.* Upgrade the gateway with or before the agent: an older one
  ignores `emp`.
