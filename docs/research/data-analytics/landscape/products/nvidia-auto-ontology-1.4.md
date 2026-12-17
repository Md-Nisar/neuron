# NVIDIA Auto-Ontology 1.4.0, its MCP server and its evaluation toolkit

Note, 2026-12-17. It draws on NVIDIA's blog post of that day ([blog][blog]), the 1.4.0 release
notes ([releases][releases]) and the READMEs of the product ([repo][repo]) and its evaluation
toolkit ([eval][eval]). No code was read or run. The upgrade is #835.

Neuron already uses Auto Ontology as the writer of engine T4 (DG-03, ADR 0016 decision 7). The
gateway calls one endpoint, `POST /api/chat/completions` on the web app, and keeps only the
`sql_code` of the stream's `result` event (`data_gateway/auto_ontology.py`). The pinned version
is 1.3.0 (`deploy/auto_ontology/README.md`).

## What is new

- **The blog post** presents four "toolkits":
  - Build: draft ontologies from schemas, keys and query history;
  - Answer: ontology context for agents over MCP or REST;
  - Evaluate: the toolkit below;
  - Exchange: Apache Ossie YAML, through a converter in `apache/ossie-converters`.
- **1.4.0** (2026-12-09):
  - **A cross-user fix.** A chat-worker bug could send an earlier question's answer to a later
    one, "including one from another user". This is the reason for #835.
  - **Answer checks.** An inflated-aggregate check and an empty-result check are on by default.
    Optional, and off: answer synthesis, a requirements check, an `ask_user` tool.
  - **Answers from conversations.** The agent can search ingested conversation transcripts, if
    the caller sets `conversation` to true.
  - **Other.** A BigQuery connector; import conflicts now return 409 or 422; feature flags
    moved to "Settings > Management", with some environment variables renamed.
- **The MCP server** (`/mcp`, port 3003) has read-only tools:
  - `search_terms`, `get_term`, `get_term_columns`, `get_term_sql_attributes`,
    `get_sql_attribute` and `describe_table`;
  - `check_readiness`, `check_answerable` and `ask_question`.

  Each call runs with the signed-in user's permissions, through the web app's public API.
- **Reported results** (the blog's Table 2, as of 2026-12-10, with Claude Opus 5.5):
  - BIRD-Interact: 2nd, at 24.9%;
  - BEAVER: 1st, at 14.1% execution accuracy.

  The README's badges say first on both, so the two sources disagree on BIRD-Interact.

## Against Neuron

- **The contract T4 reads has not changed in the README.** The README still documents
  `x-api-key`, an SSE stream with a `result` event carrying `answer.response` and
  `answer.sql_code`, an `error` event, and `[DONE]`. #835 checks this against the code at
  `v1.4.0`.
- **The trust boundary has not changed.**
  - FastAPI still trusts the user id the frontend forwards in `x-auto-ontology-user-id`.
  - The ingestion endpoints still have no authentication of their own.
  - So the design stays as it is: only the web app's gateway is called, and ports 3001 and
    3002 stay on a private network (F8, control C2).
- **The MCP server is not adopted.**
  - `check_answerable` resembles the gateway's own first check, which can only refuse (ADR 0016,
    the first check before `ask`).
  - `search_terms` and `get_term` overlap the gateway's `search_semantics` over Neuron's own
    Ossie model, which stays the source of certified terms.
  - Reaching the user's identity through MCP would be a second integration with its own review.
    Nothing in the post asks for that.
- **The new answer checks may change what T4 receives.** An empty-result check could make the
  agent rewrite a query that should return nothing. #835 decides whether to keep them on.

## The evaluation toolkit

`NVIDIA/auto-ontology-eval` is Apache-2.0, and its maintainers do not accept outside pull
requests.

- **What it compares.** Two arms on the same model and questions: `schema_only_sql` (a schema
  dump, no tools) and `auto_ontology_sql` (the agent with the ontology).
- **How it scores.** It runs each arm's SQL and the gold SQL, with no model judge. It reports
  BIRD's execution accuracy, and BEAVER's `ex_acc` for BEAVER.
- **Datasets.**

  | Dataset | Size | Engine |
  |---|---|---|
  | BIRD Dev | 1,534 | SQLite |
  | BIRD Mini-Dev | 500 | SQLite |
  | BEAVER `dw` | 100 | MySQL |
  | FDABench-Lite | 169 | SQLite |
  | Wide World Importers | 41 | PostgreSQL |
  | BIRD-Interact Lite / Full | about 300 / 600 | PostgreSQL |

- **A quality rule.** It withholds results when more than 5% of questions got no output.

How it compares with Neuron's evaluations:

- It has the same shape as EVAL-02 and EVAL-03: frozen questions, gold SQL run on the same
  database, no judge.
- Neuron's sets run through the gateway's validator and the caller's role, so its numbers are
  not comparable with the toolkit's.
- **Worth considering:**
  - BIRD-Interact on PostgreSQL could be a later frozen set for the gateway.
  - Its rule of withholding results above 5% missing output suits Neuron's runs on the free
    tier, where rate limits leave cases unanswered.

[blog]: https://developer.nvidia.com/blog/ground-agents-in-business-context-with-nvidia-auto-ontology
[releases]: https://github.com/NVIDIA/auto-ontology/releases
[repo]: https://github.com/NVIDIA/auto-ontology
[eval]: https://github.com/NVIDIA/auto-ontology-eval
