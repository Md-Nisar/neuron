# Auto Ontology's stack: security review (DG-01.16, #693)

Reviewed 2026-12-06, by Claude under the owner's standing delegation. The owner has not yet
read it.

**Verdict: conditional GO** for the Auto Ontology adapter (DG-E03), with the seven controls
below. The adapter may be built only with every control in place. One control (C6) is an
exception to ADR 0016 decision 7, and it needs the owner's approval before DG-E03 starts. If the
owner refuses C6, the verdict is NO-GO.

**Owner decision (2026-12-06, D37): C6 approved.** The adapter is a GO for DG-E03, with all
seven controls in place and tested.

This answers the decision record's last open NO-GO condition ("the tools need the full stack, and
the stack fails a security review"): the stack does not fail, if these controls hold. No adapter
code was written; that is DG-E03.

## What was reviewed

| Item | Value |
| --- | --- |
| Pinned commit | `NVIDIA/auto-ontology` `7dac5ff7bce3daf42e2115ef392146a542fa15d2` (labelled 1.3.0, 2026-11-17), as in P0 (D17). The pin moved to `v1.4.0` on 2026-12-18 and to `v1.5.0` on 2026-12-23: see the last two sections |
| Upstream then | As of 2026-12-03: `main` at `d1bc33e`, version 1.4.0, no release tags yet. The files behind F6, F8, F9 and F14 were compared with the pin: none of the findings is fixed or changed in substance |
| Method | Source read at the pin, against F6, F8, F9 and F14 from P0's spike log (`data-gateway-p0/design-spike-log.md`, sections 7 and 8), Neuron's `SECURITY.md` and ADR 0016 decisions 2, 5, 7 and 8. P0's runtime evidence (egress log, write attempts, connection shortage) is reused, not re-run |
| Stack | Four services: the FastAPI backend (port 3001), the ingestion service (3002), the Next.js gateway (3000) and the pgvector metadata store; the reference Compose also runs pgAdmin (5050) |

## Findings and verdicts

| Finding | What the code does at the pin | Verdict | Control |
| --- | --- | --- | --- |
| **F6.** Its queries need `set_config` | `connectors/postgres.py` `execute()` runs `SELECT set_config('transaction_read_only', 'on', true)` and `set_config('statement_timeout', …)` in a transaction whenever `read_only` or a timeout is asked. All text-to-SQL and profiling ask. Decision 5's hardening revokes `set_config` from PUBLIC, so these queries fail | Conditional pass | C1 |
| **F8.** The backend trusts an unauthenticated header | `server/identity.py` takes the caller from `x-auto-ontology-user-id` without checking it; no FastAPI route checks a token. Both Python services bind `0.0.0.0` (`server/__main__.py`, `ingestion_service/__main__.py`), and the reference Compose publishes 3001, 3002, 5050 and the metadata store's port. The ingestion service's `/ingest`, `/ingest/delete`, `/semantic/reset` and `/semantic/compile` take no credential at all. Upstream says port 3001 must stay private (`docs/conversation-api.md`, "Trust boundary") | Conditional pass | C2 |
| **F9.** Compilation sends data, not only schema | `semantic/attribute_descriptions.py` puts each column's sample values in the description prompt. PII detection tags columns and does not stop the sampling. The table allow and deny patterns (`catalog/table_filter.py`) work per table, not per column | Conditional pass, as decision 8 already allows on a source whose policy permits it | C3 |
| **F14.** Connections and query history | One pool of up to 4 connections per connected database in each process (`connectors/postgres.py`). P0 ran out of connections with 13 databases, and the shortage showed up as empty answers. Ingestion reads `pg_stat_activity` (`catalog/extract.py`, `get_queries`); with `pg_read_all_stats`, that hands it every user's SQL | Conditional pass | C4, C5 |
| **F16 (new).** It runs SQL while answering and shows the rows to the model | The ReAct agent's `run_sql` tool (`retrieval/text_to_sql/react/run_sql.py`) runs drafts and `SELECT DISTINCT` probes against the source under Auto Ontology's own login, and returns the first rows to the model as text. `retrieve.py` and `information.py` also put stored sample values in question-time prompts. So, while answering one user's question, the model sees rows under the engine's login, not the caller's. Values from those rows can come back as literals in the SQL it proposes, and the gateway shows that SQL to the caller (`explain.sql`). The read-only transaction and a function deny-list (`set_config`, `pg_*`, `dblink`, `lo_*`, `query_to_xml`) limit what these probes can do | Conditional pass, only with an exception to decision 7 | C5, C6 |

Also relevant, already recorded in P0:

- **F7:** the MCP server takes per-user OAuth only, so the adapter would use a viewer's API token on the REST routes.
- **F15:** a model failure looks like a refusal, so the adapter must tell them apart.

Neither blocks the adapter. Both go into DG-E03's acceptance criteria.

## Controls required before the adapter is used

| Control | Requirement | Finding |
| --- | --- | --- |
| C1 | **Login.** Auto Ontology gets a login of its own. It is granted `EXECUTE` on `set_config` (as D18 did in P0) and is a member of no other role, so `set_config('role', …)` can switch to nothing. It is read-only by default, has a statement timeout, and never logs in as a user's data role | F6 |
| C2 | **Network.** FastAPI (3001), the ingestion service (3002), pgAdmin and the metadata store are reachable from no network but the stack's own. The gateway calls only the Next.js gateway, with a viewer API token held as a secret file. The deployment check fails if any of those ports answers from outside the stack | F8 |
| C3 | **Sample values.** Auto Ontology connects only to sources whose policy allows sample values to reach the model, as decision 8 requires. Columns the policy excludes are hidden from its login by column-level grants, since it has no per-column switch. Its model endpoint is Neuron's configured model, and its egress is limited to that host | F9 |
| C4 | **Capacity.** The source's and the metadata store's `max_connections` are sized for 4 connections per process per connected database. The adapter treats an empty reply as a failure, not an answer (F15) | F14 |
| C5 | **Its login's reach.** It holds no `pg_read_all_stats` and no `pg_monitor`, so `pg_stat_activity` shows only its own SQL. Its row scope and column grants are no wider than the policy allows to reach the model | F14, F16 |
| C6 | **Exception to decision 7.** It needs an owner decision. Decision 7 says engines never execute against the governed source. Auto Ontology does, under its own login, while compiling and answering. The exception is acceptable only because Neuron never returns those rows: the adapter takes the proposed SQL alone, and the gateway validates it and runs it under the caller's role as for every engine. Not approved: NO-GO | F16 |
| C7 | **Literals in its SQL.** Every literal in the adapter's SQL goes through the value check under the caller's role before the SQL or its result is shown. The literals include values the engine did not declare. A value the caller cannot see refuses the question (`not_in_data` or `out_of_scope`), so the SQL text cannot carry values from outside the caller's scope | F16 |

## Against Neuron's `SECURITY.md`

- **Model-written SQL never reaches a connected database directly.** This holds for Neuron's path: Auto Ontology's proposal goes through the validator and the executor like the baseline's. Auto Ontology's own probes do reach the source, under its own login; C1, C5 and C6 bound them.
- **Model output is untrusted.** Its reply is parsed for SQL only. Prose is never passed on (decision 7).
- **The single-origin egress rule** (`security/egress.py`) covers the agent process, not the gateway's engine. Auto Ontology's egress is set by C3 and was observed in P0: NVIDIA's host only.

## Spike S1's open item: a non-NVIDIA OpenAI-compatible endpoint

**Now available.** On 2026-12-06 this environment has keys for two OpenAI-compatible endpoints
that are not NVIDIA's:

- Google's Gemini API (`generativelanguage.googleapis.com`, `/v1beta/openai`);
- OpenRouter (`openrouter.ai/api/v1`).

Both listed their models with the key (HTTP 200). xAI's endpoint did not answer the same request (400). Both keys are free tier, though: Gemini allows 20 requests a day per model, and OpenRouter's free models about 50. That is enough to try an endpoint, not to run a stack or an evaluation.

Auto Ontology was **not** run on either, because that needs its four-service stack. S1's "runs with
no NVIDIA key" condition is therefore still untested: it is now testable, and stays a DG-E03
acceptance check. Auto Ontology's embeddings and rerank models default to NVIDIA hosts too, so a
no-NVIDIA run also needs an embeddings endpoint.

## Residual risks of C7 as built (DG-03.03, 2026-12-06)

C7 bounds what the SQL shown with an answer can carry to values the caller can see. It does not
make the SQL independent of rows the writer saw:

- **Numbers are not checked.** A number, or the digits of a date, in the writer's SQL could encode
  a value from rows outside the caller's scope. Dates must be real ISO dates, at most 10 per
  statement, which bounds that channel without closing it. **Accepted risk** by the owner's
  decision (2026-12-11, #708 B2), while T4 stays experimental and off by default. The query still
  runs under the caller's role and its row-level security; the risk is that the SQL text shown with
  an answer, or a value it filters on, could carry one number taken from rows the writer saw. Not
  closed now because legitimate numbers the user never typed (the months of a quarter, a year, a
  `LIMIT`) would be refused, and a digit budget cannot close a channel of one number. **Revisit**
  before T4 is enabled for real users, or if the set of T4 writers grows beyond Auto Ontology.
- **Which visible value is chosen** can itself reflect what the writer saw elsewhere, for example
  comparing with a region the caller can see because another region holds no rows.
- **Lookups are bounded in number** (60 per question), not in wall-clock time. Each runs under the
  source's statement timeout.

Closed in the same story, after the security reviewer's findings: strings in forms the check does
not read (`E'…'`, `X'…'`, `N'…'`, `B'…'`, `U&'…'`) fail closed; names the writer chooses (aliases,
CTE and subquery names) are renamed before the SQL is shown or run; at most two strings of one
character (after trimming spaces) are allowed per statement, so a value cannot be spelled out one
character at a time; date formats must be one of a fixed list of common formats. A second review
pass found the padding, format and date-separator variants; each is closed, with a test.

## Re-read at 1.4.0 (2026-12-18, #835)

The pin moved to tag `v1.4.0`, commit `f6a21107b6da9522f470114262e692e54c0c796a` (2026-12-09).
The table above records the review as made at `7dac5ff`, which is the "Bump version to 1.3.0"
commit of 2026-11-17, not the `v1.3.0` tag (`2531876`). Source read between the two commits. The
runbook was then run end to end at 1.4.0 (`deploy/auto_ontology/README.md`, "Verified at 1.4.0"):
C1 and C5 (the login tests), C2 (the ports check, 3003 included) and the viewer token's refusal on
admin routes hold. The worker fix itself was not reproduced.

- **Reason for the move.** At `7dac5ff`, `PrewarmedWorker.events()` raised on a worker error
  before reading the `done` message the worker sends after it, and the router returned the worker
  to the pool. The next question on that worker read the stale `done` as its own end and the
  question after it received its answer, whoever asked it. For T4 that is SQL written for another
  question, possibly another user's, carrying that question's literals. C7 refuses literals the
  caller cannot see and the SQL runs under the caller's role, so rows were not exposed, but an
  answer to the wrong question could pass. 1.4.0 drains `done` before raising and replaces a worker
  after an error.
- **F6, F8, F9, F14, F16: unchanged in substance.** `connectors/postgres.py` still sets
  `transaction_read_only` and `statement_timeout` with `set_config`; `server/identity.py` still
  takes the caller from `x-auto-ontology-user-id` unchecked, and both Python services still bind
  `0.0.0.0`; `run_sql` still runs drafts and probes under Auto Ontology's login. C1 to C7 stand
  as written.
- **New probes on by default: turned off.** The inflated-aggregate (fan-out) and empty-result
  checks run more probes under Auto Ontology's login while answering, so the writer would see more
  rows and C7's accepted residual risk (numbers in its SQL) would widen. `env.example` turns both
  off, with the three new options that already ship off (`ask_user`, answer synthesis, the
  requirements check). These are environment settings, not Settings flags. Turning the checks on
  is a decision for when T4 is revisited, with the residual risk above.
- **Feature flags** are now read from the metadata store's `frontend.configurations` (Settings >
  Management) before the environment. Only Auto Ontology's admin can write them; the gateway's
  token is a viewer's.
- **MCP server (F7).** Not run. Its port, 3003, is added to the ports check (C2).

## Read at 1.5.0 (2026-12-23)

Upstream released `v1.5.0`, commit `d1ca25881a31547e65b5d5828053acd36cd3b2ce`, on 2026-12-22. The
source was compared between the two tags for the parts Neuron depends on, not for all 775 changed
files. Nothing read blocks adopting it, and its release notes list no security fix. The pin first
stayed at 1.4.0, then moved to 1.5.0 the same day by the owner's decision. The runbook was run
end to end (`deploy/auto_ontology/README.md`, "Verified at 1.5.0"): C1 and C5 (the login tests), C2
(the ports check) and the viewer token's refusal on admin routes hold. Embeddings came from a
local model, as NVIDIA's was down.

- **F6, F8, F9, F14, F16: unchanged in substance.** `server/identity.py` still takes the caller
  from `x-auto-ontology-user-id` unchecked, and both Python services still bind `0.0.0.0`. The
  ingestion service gains one more route without a credential, `/conversations/graph/build`. The
  read-only transaction and `run_sql`'s function deny-list are unchanged. C1 to C7 stand as
  written.
- **The adapter's contract holds.** The chat route and the API token code are unchanged, and so is
  the start of the canned reply. The `result` event gains `target_db`, which the adapter ignores.
  The viewer role gains no permission in `frontend/auth/access.json`.
- **Conversation memory (new, off by default): keep it off.** `app_conversation_enabled` stores
  users' questions, answers and SQL, and `conversation_enabled` lets the agent answer from them.
  Memory is limited to the asking user, but Neuron calls with one service account, so all of
  Neuron's users would share one memory.
- **Model timeout.** At 1.4.0 `LLM_INVOKE_TIMEOUT_S` (120 s by default) does not take effect:
  `ChatNVIDIA`'s own 60 s default overrides it. 1.5.0 passes it through. This may help slow calls
  on the free tier; it does not change rate limits.
- **The crawler still needs table-level `SELECT`** (`has_table_privilege`), so the ingestion
  service must stay stopped for Acme (`deploy/auto_ontology/README.md`, step 4).
- **`/* unverified */` comments** now mark joins in the text the agent copies from. The gateway's
  validator emits SQL without comments, so none is run.
- **Ossie import.** The importer is pinned to the same commit (`ba8c7b8`). A repeated import now
  also writes embeddings that are missing.
- **C3 with a local embedding model.** The sample values and questions sent for embedding then stay
  on the host. The chat model's calls still go to NVIDIA.
