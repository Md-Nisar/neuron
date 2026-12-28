# Architecture

## Problem

Provide a maintainable AI agent application baseline that can be run locally, tested without provider credentials, and deployed through LangGraph-compatible infrastructure.

## Requirements

- LangChain/LangGraph agent orchestration.
- Typed request/response and graph state schemas.
- Centralized environment configuration.
- Bounded tool surface with explicit safety model.
- Structured logs and request/thread correlation.
- CI-ready linting, typing, tests, and security scanning.

## System Diagram

```mermaid
flowchart TD
    Client[Client] -->|POST /v1/agent/invoke JSON| API[FastAPI API]
    Client -->|POST /v1/agent/stream SSE| API
    Client -->|GET/DELETE /v1/threads/id| API
    API -->|bearer token| Verifier[TokenVerifier]
    Verifier -->|signing keys, cached| JWKS[Identity provider JWKS]
    API --> Service[AgentService]
    Service --> Graph[LangGraph StateGraph]
    Graph --> Agent[LangChain create_agent Harness]
    Agent --> Model[Configured Model Provider]
    Agent --> Tools[Read-only Tools]
    Graph --> State[Typed Graph State]
    Graph --> Checkpointer[Checkpointer: memory / Postgres / none]
    Service --> Checkpointer
    API --> Logs[Structured Logs]
    Graph --> LangSmith[LangSmith Tracing when enabled]
```

Request flow:
- **`/invoke`** returns one JSON response.
- **`/stream`** runs the same graph through a producer task and relays `astream` output as server-sent events (see Streaming).
- **Shared preparation:** both go through `AgentService.prepare`, which validates the request, resolves and authorizes the thread, and claims the run lease before any model call. Both commit the turn to the thread's checkpoint the same way.

## Graph Flow

```mermaid
flowchart LR
    START --> AgentNode[agent]
    AgentNode --> END
```

The graph is intentionally simple. It uses LangGraph for explicit state and deployment compatibility, while LangChain's agent harness owns the model/tool loop.

## Component Responsibilities

- `api/`: HTTP transport, health endpoints, HTTP error mapping.
- `services/`: application use cases and request normalization.
- `graphs/`: LangGraph construction and node behavior.
- `agents/`: high-level agent composition and approved tool wiring.
- `models/`: LangChain `create_agent` boundary, provider configuration, and provider/harness exception classification.
- `tools/`: bounded tool implementations.
- `state/`: graph state type definitions.
- `persistence/`: checkpointer construction and lifecycle (`APP_CHECKPOINTER`), plus the `setup` operator command.
- `schemas/`: public API and structured output contracts.
- `security/`: authentication (`auth.py`: `TokenVerifier`, `Principal`, the `/v1` route dependency), permissions and the per-run `AuthorizationContext` (`authorization.py`), Agent Server auth handlers (`agent_server.py`), rate limiting, input, URL and tool policy checks, and the output policy (`output_policy.py`), which replaces an answer that reproduces the system prompt with a fixed refusal and turns images in answers into plain text.
- `observability/`: structured logging, audit events and OpenTelemetry setup.
- `prompts/`: versionable prompt assets.
- `errors/`: shared `AppError` taxonomy and HTTP/retry/visibility metadata.
- `knowledge/`: the Knowledge Engine (ADR 0014), being built for v1.1.0: storage, ingestion, retrieval and the knowledge tools, behind the `/v1/knowledge` routes. `graphs/` uses only `citations.py`, which `_final_answer` calls to keep the citations a knowledge tool returned in the run (RAG-05.01).
- `data_gateway/`: the Data Gateway (ADR 0016, [`docs/decisions/0016-structured-data-gateway.md`](docs/decisions/0016-structured-data-gateway.md)), being built in DG-E01, off by default. A separate process, `neuron-data-gateway`, that answers questions about a connected database: it validates engine-proposed SQL and runs it read-only under the caller's database role, and returns a typed envelope with no engine prose. Neuron reaches it through native `read` tools over HTTP (`APP_DATA_GATEWAY_URL`); the agent process never imports it, except `tools/` using `data_gateway/contract.py`.

## Authentication Across Deployment Paths

Request flow in JWT mode (ADR 0006):

1. **API.** Every `/v1/*` route declares one dependency, `require_permission(<scope>)`. It extracts the bearer token and calls the process-wide `TokenVerifier`: size cap, header checks, signing key by `kid` from the cached JWKS, then signature, `iss`, `aud`, `exp`/`nbf`/`iat` and `sub`. The result is a frozen `Principal` (issuer, subject, scopes, token ID); the raw token goes no further. A failure is `401`, a JWKS outage `503`, a missing scope `403`, and every failure is audited. The same dependency applies the per-principal request rate limit, then checks `X-Workspace-Id`: the company it names must be one the caller belongs to, read from the database each time, or the answer is `404 workspace_not_found` (ADR 0023).
2. **Service.** Routes pass the `Principal` to `AgentService` as a keyword argument; request `user_id` and `X-User-Id` are ignored. The service derives the owner key, HMAC-SHA256(`APP_IDENTITY_HASH_KEY`, issuer + subject), or takes the member key when the request works in a company, and uses it for thread ownership checks, the per-principal run cap and token budget, and the `owner` checkpoint metadata.
3. **Graph and tools.** The service passes an `AuthorizationContext` (permissions, the principal, a usage accumulator) as the LangGraph runtime `context`, never in state, prompts or checkpoints. Tool authorization reads it to filter the model-visible tools and to check each call again before it runs. A denied call never runs; the model gets a fixed-text tool error and the run continues.

In `APP_AUTH_MODE=none` (development and test only) the dependency returns no principal, permissions are the fixed development set, and the owner is a SHA-256 of the request's `user_id`.

FastAPI and the `langgraph.json` Agent Server path use the same process-wide
`TokenVerifier` and identity model. In JWT mode, the verified `(issuer, subject)`
is converted to the HMAC owner key from `APP_IDENTITY_HASH_KEY`; that opaque key
is the Agent Server identity and the `owner` metadata value on created threads
and assistants. Raw JWT subjects and claims are not returned to LangGraph's
authorization context. Scope and role-to-permission mapping is the same as for
FastAPI routes.

`security/agent_server.py` is registered in `langgraph.json`. Its global authz
handler denies unregistered actions; explicit thread and assistant handlers
enforce permissions and add owner filters for resource access. Runs are scoped
through their parent thread. Inside a run, the graph takes permissions and the owner key
from the authenticated user that Agent Server records in reserved `configurable` keys
(`langgraph_auth_permissions`, `langgraph_auth_user_id`), which clients can't set; the
run's `context` comes from the client and grants nothing. Only an `AuthorizationContext`
object, which `AgentService` passes and no HTTP client can send, is used as is. `agent:invoke` permits assistant discovery and
thread/run creation; assistant mutations additionally require
`assistants:write` or `assistants:delete`, since invocation alone does not grant
administrative access. The only bearer-free path is the explicit local
development Studio identity (`APP_ENV=development` and `APP_AUTH_MODE=none`);
production-like settings reject `APP_AUTH_MODE=none` and never enable that
identity.

## State Model

`MainGraphState` contains:
- message history (`messages`), the thread's persisted conversation;
- per-run fields, overwritten every turn: request ID, run ID, `user_message`, answer, and error;
- the thread ID;
- the optional owner value, which records the thread's owner. `AUTH_MODE=none`
  stores the v0.3.0 `user_id_hash`; JWT mode stores the HMAC owner key derived
  from the verified principal under ADR 0006.

Request-provided user IDs are hashed only in `AUTH_MODE=none`. JWT mode ignores
request identity fields and stores neither the raw principal claims nor the raw
request user ID.

A turn is committed atomically (ADR 0005). `AgentService` passes the new user text as `user_message` with an empty `messages` input. The `agent` node sends `history + HumanMessage(user_message)` to the agent and, only on success, appends that `HumanMessage` and the final `AIMessage` to `messages` while clearing `user_message`. A failed run leaves `messages` unchanged. Its `user_message` does remain in that run's checkpoint until the next turn overwrites it. History is only ever read from `messages`, so the stale value is never replayed. Like every turn's input, it is part of the stored checkpoint history, which is user data removed by thread deletion and retention (ADR 0005, decision 7). The agent's intermediate tool-call and tool-result messages are not persisted. Inputs that already carry the user turn in `messages`, as Agent Server and LangGraph Studio send them, still work: the node appends only the answer.

## Persistence

Thread persistence and streaming are governed by ADR 0005 (`docs/decisions/0005-conversation-state-and-streaming.md`): checkpointer selection per environment (`memory`, `postgres`, `none`), thread ID and ownership rules, atomic turn commits, history trimming, the SSE event protocol, and the reject-on-busy concurrency policy. The graph exported to `langgraph.json` is compiled without a checkpointer, because Agent Server supplies its own persistence.

`persistence/checkpointer.py::build_persistence` selects the backend from `APP_CHECKPOINTER`:
- `auto` is the default. It resolves to `memory` in development and test and is refused in staging and production (ADR 0008 decision 9): choose `postgres`, or `none` for a deliberately stateless deployment.
- `none` keeps v0.2.0's stateless behaviour.
- `memory` (`InMemorySaver`) is rejected in staging and production.
- `postgres` uses `AsyncPostgresSaver` over a `psycopg_pool.AsyncConnectionPool` sized by `APP_POSTGRES_POOL_MAX_SIZE` and `APP_POSTGRES_POOL_TIMEOUT_SECONDS`.

`AgentService` passes the checkpointer to `build_graph`. The FastAPI `lifespan` opens the pool on startup and closes it on shutdown. Schema creation is explicit: `make db-setup`, or `APP_CHECKPOINTER_SETUP_ON_STARTUP=true` for local use. `/health/ready` returns `503 {"status": "not_ready"}` while the database is unreachable. A `psycopg` failure during a run is classified as `PersistenceError` (`503 persistence_error`, retryable, detail hidden from clients). The DSN is a `SecretStr` and is never logged.

Thread rules (`AgentService._resolve_thread`):
- A request without `thread_id` starts a new thread with a server-minted UUIDv4.
- A supplied `thread_id` must be a UUID (`422 validation_error` otherwise) and is normalized to its canonical lowercase form.
- With persistence enabled, a supplied `thread_id` must name an existing thread
  whose stored owner value matches the effective caller. In `AUTH_MODE=none`
  this is the request-derived `user_id_hash`; JWT mode uses the principal HMAC
  owner key. A missing thread and another user's thread both return
  `404 thread_not_found`.
- With `none`, a supplied `thread_id` is only a correlation ID.

History bounds (`graphs/main_graph.py`, ADR 0005 decision 3):
- **Model input:** before each agent call, `bound_model_history` trims the thread to `APP_MAX_HISTORY_TOKENS` (default `8000`, approximate token count) with `trim_messages`. It keeps the newest messages as a contiguous suffix that starts on a `HumanMessage`, so a tool call is never separated from its result. The current user turn is always sent, even when it alone exceeds the budget; `APP_MAX_PROMPT_CHARS` bounds it instead. Trimming logs `history_trimmed` with message counts only.
- **Storage:** after each successful turn, `evict_oldest_turns` removes the oldest whole turns, through `RemoveMessage`, so a thread holds at most `APP_MAX_THREAD_MESSAGES` messages (default `200`).
- **No summarization:** `SummarizationMiddleware` is deliberately not used (ADR 0005), so no model-written summaries are persisted. Long-term memory (LangGraph `Store`) and domain persistence are not implemented because there is no product requirement yet.

### Knowledge storage

The Knowledge Engine (ADR 0014; RAG-01.02) keeps its tables in the `knowledge` schema, owned by the migrator, created by migrations 17–25 only when `APP_KNOWLEDGE_ENABLED=true`. Queries schema-qualify their tables: the schema is not on any role's `search_path`.

| Table | Holds | Keys and constraints |
| --- | --- | --- |
| `index_profiles` | One row per embedding model: provider, model, dimensions (1–4,000), chunker, status (`building`, `active`, `retired`) | `profile_id`. `setup` seeds profile 1 from settings and refuses a change to it. |
| `bases` | A knowledge base: owner, name, processing locality (`hosted`, `self_hosted`, RAG-02.03), text-search configuration, profile | `kb_id`; `owner_key` is the HMAC owner key (64 hex characters), never a raw subject. |
| `grants` | Who may use a base: the owner row at creation; role rows from Phase 2 | (`kb_id`, `subject_type`, `subject`); an owner subject and `granted_by` are owner keys. |
| `documents` | One uploaded file: title, type, size, SHA-256, blob key, source, status, error code | `doc_id`; unique live (`kb_id`, `sha256`) and (`uploaded_by`, `idempotency_key`). |
| `chunks` | Chunk text, headings, pages, Docling bounding boxes, token count, a generated `tsvector` | `chunk_id`; (`doc_id`, `kb_id`) references `documents`, so the copied `kb_id` always matches. GIN on `tsv`; indexes on `kb_id` and `doc_id`. |
| `embeddings` | One `halfvec` per chunk and profile | (`chunk_id`, `profile_id`); (`chunk_id`, `kb_id`) references `chunks`. Index on (`profile_id`, `kb_id`) and, per profile, a partial HNSW index on `embedding::halfvec(<dimensions>)` (`embeddings_p1_hnsw`). |

Deleting a base or document cascades to its grants, documents, chunks, embeddings and stored tables (`document_tables`, RAG-11.01). Authorisation is SQL first: every query on `bases`, `grants` and `documents` filters on the caller's owner key or grant (RAG-04.01). Row-level security repeats it where the content is: the `kb_scope` policy on `chunks`, `embeddings` and `document_tables` (`USING` and `WITH CHECK`) admits only rows whose `kb_id` is in `neuron.kb_ids`, which each transaction sets with `SET LOCAL`. Unset, or reset to an empty string after an earlier transaction on a pooled connection, it matches nothing. `grants` and `documents` have no RLS: the API reads them to find the allowed KB ids, before it can set `neuron.kb_ids`. `bases` has its own policy (migration 41, ADR 0023): `workspace_scope` shows personal bases and those of the company in `neuron.workspace_id`, set the same way; with nothing set, no company's. With workspaces on, each API transaction reads the company from the caller's key, which in a company is their member key there (`enter_workspace`), and `allowed_kbs` admits only that workspace's bases. Only the worker role has a second policy, `worker_all_rows`, because its purge, reconcile and re-index jobs compare all bases. The policy binds the app role and the worker role (`neuron_worker`, which sets `neuron.kb_ids` per job), because neither owns the tables or has `BYPASSRLS`. The migrator, as owner, is not bound, and neither are foreign-key cascades. Grants per role are in `OPERATIONS.md`, "Database roles".

Ingestion jobs are Procrastinate's (`knowledge/jobs.py`, RAG-02.01): migration 25 installs its `procrastinate_*` tables and functions in the same schema. A job carries ids only, and the document row stays the public status (there is no job resource). `jobs.defer` queues a job on the caller's connection and refuses one outside a transaction, so the job exists exactly when the row it is about commits. The app role can only queue (`SELECT, INSERT` on `procrastinate_jobs`, `INSERT` on `procrastinate_events`); the worker role has DML on the four queue tables. The queue tables have no RLS. The `neuron-worker` process (`knowledge/worker.py`) runs the tasks named in `jobs.Task` as the worker role, with its own pool and `search_path=knowledge`; every few seconds one worker at a time (an advisory lock) puts jobs of a worker that stopped sending heartbeats back in the queue, or fails them after 5 attempts (Procrastinate does not do this itself), so a killed worker's job runs again, and jobs must therefore be idempotent. `SIGTERM` drains running jobs and releases the rest to be retried. The API does not depend on it: `/health/ready` ignores the worker (ADR 0014, "Worker process").

Parsing (`knowledge/parsing.py`, RAG-02.02) treats every file as untrusted. `check_input` runs before any parser: it takes the type from the content (a `%PDF-` header, a zip, or UTF-8 text), refuses a declared type the content does not match, files over `APP_KNOWLEDGE_PARSE_MAX_BYTES`, encrypted PDFs, zips that are not Office files, macro-enabled Office files and zip bombs. A parser returns a `ParsedDocument` (blocks of text with kind, page and heading level), and `validate_output` checks it against that schema and the page and characters-per-page caps. Errors are stable codes for the document's `error_code`, never content or file names. `PlainTextParser` reads `.txt` and `.md` in the worker; form feeds split pages, since plain text has no other page provenance. `DoclingServeParser` (`knowledge/docling_serve.py`) sends PDF and Office bytes, never a URL, to docling-serve's `/v1/convert/file` with a total deadline (`APP_KNOWLEDGE_PARSER_TIMEOUT_SECONDS`, then `parser_timeout`, not retried), a page range one past the page cap and a cap on the reply (`APP_KNOWLEDGE_PARSER_MAX_RESPONSE_BYTES`). It validates only the parts of Docling's JSON it reads, walks the body's references in reading order with its own stack (one spelling per reference, each item once), drops running heads and footers, turns tables into rows of ` | `-separated cells, and measures boxes from the top left. A refused connection, 408, 429, 502, 503 or 504 is `parser_unavailable` and retryable; anything else, including a 500 or a reply cut off, is final, because a file that crashes the converter would crash it again. In the reference stack docling-serve (pinned by digest) is only on the `parser` network, which is `internal`: it has no route out and publishes no port, the container is read-only without capabilities, and the worker, which listens on nothing, is the only other service on it (docling-serve has no API key).

Chunking (`knowledge/chunking.py`, RAG-02.04) works on the `ParsedDocument` every parser returns. A heading closes the current chunk and sets the heading path recorded on the chunks after it; blocks under one heading fill a chunk up to `APP_KNOWLEDGE_CHUNK_MAX_TOKENS`, and a longer block is split at lines, then spaces, then characters. Tokens are estimated as one per three UTF-8 bytes, because the worker has no tokenizer file and no egress. Each chunk keeps its first and last page for citations.

Ingestion (`knowledge/ingest.py`, RAG-02.04) is the worker's `ingest_document(doc_id)` task. The job carries the id only; the knowledge base, file, type and processing setting come from the document's row, and a tombstoned document (or base) is skipped and left to the purge job. Each status change (`parsing`, `embedding`, `ready`, `failed`) is a guarded update that never touches a tombstoned row. The worker fetches the original (SHA-256 checked), parses it with `parse_document`, chunks it, checks `ensure_processing_allowed` and embeds the heading path and text of each chunk. One transaction then locks the document's row, scopes RLS to its base (`neuron.kb_ids`), deletes its previous chunks (their embeddings cascade), inserts the new ones and sets `ready`, so a re-run or a retry after a crash replaces the chunk set and never adds a second. A failure records a stable `error_code` and deletes the document's chunks, in one transaction. Retryable failures (parser, embedding or blob store unavailable) are raised for Procrastinate to retry, and recorded on the last attempt; an unexpected error on the last attempt is `ingest_failed`, and a job that killed its worker five times leaves its document `worker_lost` (the sweep). Chunk text and exception messages are never logged.

Deletion (`knowledge/purge.py`, RAG-03.03) is a tombstone, then a purge. A delete sets `deleted_at` (and status `deleting` on documents; a base's delete tombstones all its documents) and queues the purge in the same transaction, so no read path returns the rows from that moment. The worker's `purge_document(doc_id)` and `purge_knowledge_base(kb_id)` tasks delete each document's file, then its row, whose chunks and embeddings cascade, and last the base's row, whose grants cascade. The file goes first and each document commits on its own, so a purge stopped half way leaves rows for the retry and never a file without a row; a file already gone counts as deleted. Only rows whose own or base's `deleted_at` is set are purged, so a forged or early job removes nothing; failures are retried by Procrastinate, and a purge that used its attempts is left to the reconciliation sweep (RAG-07.02).

Reconciliation (`knowledge/reconcile.py`, RAG-07.02) is two periodic worker tasks, queued once across workers by Procrastinate's periodic deferrer and not retried. `reconcile_knowledge` (every 10 minutes, under an advisory lock, in one transaction) queues again a document left in a non-terminal status, or a tombstone left unpurged, that has no `todo`/`doing` job: rows with a live job belong to the stalled-job sweep, so the two never retry the same work. A stuck document is re-queued twice, then fails with `ingest_stalled`. `sweep_knowledge_blobs` (hourly) lists the blob store and deletes files older than a grace period that no document row names; a row of any status keeps its file for the purge, and the grace period outlasts any upload between storing its file and committing its row.

Knowledge bases are managed by `knowledge/service.py` (RAG-03.01) for the `/v1/knowledge/bases` routes. Every statement filters on the caller's owner key, so another user's base, a deleted one and an unknown id are the same `404`. Creating a base also writes its owner's `admin` grant, and `KnowledgeAuthorization.allowed_kbs` (`knowledge/authorization.py`) reads the grants for the bases a caller may read and write: in Phase 1 the owner's only. A per-owner advisory lock serialises creates, so the per-user limit holds under concurrent requests. Delete sets `deleted_at`, which hides the base from every query, and queues `purge_knowledge_base` in the same transaction. Documents are read through the same `allowed_kbs` set and the base's owner, and a tombstoned document or base is never shown. An upload (`POST .../documents`) is the one route the body-size middleware does not buffer: it refuses a declared body over the parse cap and lets `api/multipart.py` read the stream, counting every byte and keeping only the file part (up to `APP_KNOWLEDGE_PARSE_MAX_BYTES`) and the title. Before the body is read the base is checked and an `Idempotency-Key` replay answered; afterwards `parsing.accepted_type` takes the type from the content and runs `check_input`, so a refused file stores nothing. The original is then stored under a random key, and the `queued` row and its `ingest_document` job commit together; if they do not (a lost race on the same content or key, or the base deleted meanwhile), the stored file is deleted.

Search (`knowledge/retrieval.py`, RAG-04.01) serves `POST /v1/knowledge/search` (RAG-03.05) and the agent's `search_knowledge` tool (`knowledge/tools.py`, RAG-04.02, which `AgentService` adds to the registry on the FastAPI path only). One transaction finds the caller's readable bases (`allowed_kbs`, filtered on the owner key), sets `neuron.kb_ids` to them with `set_config(..., true)` and ranks only chunks of live, `ready` documents of those bases. Full-text candidates (top 80, `websearch_to_tsquery` in each base's `ts_config`, `simple` by default) and dense candidates (top 80, cosine, the active index profile only, below `APP_KNOWLEDGE_SEARCH_MIN_SIMILARITY` dropped) are fused with reciprocal rank fusion (k = 60); `APP_KNOWLEDGE_SEARCH_MODE` picks hybrid (default), dense or full text. The dense path is chosen in code, not by the planner (RAG-00.02): an exact scan while the readable bases hold at most `APP_KNOWLEDGE_EXACT_SCAN_MAX_CHUNKS` (10,000) embeddings, ordering by the uncast column, which the HNSW index cannot serve; above it the HNSW index with `hnsw.iterative_scan = relaxed_order`, `hnsw.ef_search = 400` (RAG-14.02) and bitmap scans and sorts priced out, after the full-text query so those settings do not reach its GIN scan. The query is embedded before the search transaction, only for bases whose `processing` and the policy allow the provider; others are searched by text only, and hybrid falls back to full text when the provider fails. Full text needs every word of the query, except in that fallback, where passages that hold only some of its words (the first 32) follow.

Original files are kept by a `BlobStore` (`knowledge/blobs.py`, RAG-01.03): a local directory or a private S3-compatible bucket, both through `obstore`. `put` streams the file to a new random key (128 bits as hex; no part of a file name reaches it) and returns the key, SHA-256 and size for the `documents` row; `get` re-checks the SHA-256 and raises `BlobIntegrityError` on a mismatch; `delete` succeeds for a missing key. A key that is not 32 lowercase hex characters is refused. Blobs have no public URL.

## Streaming

`POST /v1/agent/stream` takes the same `AgentRequest` body as `/v1/agent/invoke` (including the optional `knowledge_base_ids`, which reaches the knowledge tools in the run's `AuthorizationContext`, never graph state; RAG-04.04) and returns `text/event-stream` (ADR 0005, decision 4). It is rate-limited and body-size-limited like `/invoke`.

- **Before the first byte:** `AgentService.prepare` validates the message and resolves the thread. Those failures (`422`, `400`, `404 thread_not_found`, `429`, `413`) are ordinary HTTP responses.
- **After the stream starts:** `AgentService.stream` drives `graph.astream(stream_mode=["messages", "updates"], subgraphs=True)`. `subgraphs=True` is required because `create_agent` runs as a nested graph inside the `agent` node; without it, LangGraph drops the model's token events.
- **Token filtering:** only `AIMessageChunk`s from the nested `model` node become `token` and `tool_call` events. The outer node's own output, which repeats the user turn and the final answer, is ignored.

Event protocol, version 1. Each event is an SSE `event:` name with a JSON `data:` payload:

| Event | Data | When |
| --- | --- | --- |
| `run_started` | `request_id`, `thread_id`, `run_id` | always first |
| `token` | `text` | answer delta; zero or more |
| `tool_call` | `name` | a real tool call starts; never arguments or results |
| `final` | `request_id`, `thread_id`, `run_id`, `answer`, `used_tools`, `confidence`, `refused`, `clarification_needed`, and `citations`, `citation_schema_version`, `grounded` (null unless the run searched or read knowledge; additive, RAG-05.02) | success; same shape as the `/invoke` response |
| `error` | `code`, `retryable` | failure after start; replaces `final` |
| `done` | `{}` | always last |

`token` deltas come from `services/streaming.py::AnswerTokenExtractor`:
- For JSON structured output, whether in message content or in the `AgentAnswer` tool-call arguments, it re-parses the partial JSON on each chunk (`parse_partial_json`) and emits only the growth of the `answer` field.
- Plain text is passed through.
- Other tools' arguments are never fed in.

Citations (RAG-05.02, ADR 0014 K6) are the server-validated ones the graph stamps on the stored answer's `additional_kwargs` with `run_id`, as `citations` (each `cite_id`, `doc_id`, `chunk_id`, `title`, `headings`, `page_start`, `page_end`; never passage text), `citation_schema_version` (1) and `grounded` (whether any citation was kept). The `/invoke` response, the `final` event and thread history read the same stamp, so a reloaded thread shows the citations it was answered with. They are set only when the run called `search_knowledge` or `get_document_excerpt`; otherwise all three are null, never `grounded: false`. A client reads the passage from the chunk route, which checks access each time.

Deltas are a best-effort preview; `final` is authoritative. `error` codes follow the same `user_visible` rule as HTTP errors, so internal failures appear as `internal_server_error`. Heartbeat comments are sent every `APP_STREAM_HEARTBEAT_SECONDS` (default `15`). Responses set `Cache-Control: no-store` and `X-Accel-Buffering: no`. A streamed turn is persisted to the thread exactly like an `/invoke` turn.

### Thread history and lifecycle

ADR 0005, decision 7.

- **History.** `GET /v1/threads/{thread_id}/messages?limit=&offset=` returns `{thread_id, messages: [{role, content}], total, limit, offset}`, oldest first. `limit` is 1–100 (default 50). Only user and assistant turns with text are included.
- **Deletion.** `DELETE /v1/threads/{thread_id}` returns `204` after `adelete_thread` removes every checkpoint. It returns `409 thread_busy` while a run is in flight, because that run's final write would re-create the thread.
- **Memories** (ADR 0009): when enabled, `GET /v1/me/memories`, `DELETE /v1/me/memories/{id}` and `DELETE /v1/me/memories` list and delete the caller's own memories; `/v1/me/export` includes them on its first page and `DELETE /v1/me/threads` deletes them.
- **Conversation titles.** `persistence/thread_meta.py` stores a per-owner title for each thread a run creates (ADR 0011): a Postgres table beside the Postgres checkpointer, process memory otherwise. The service sets it on a run's success and clears it wherever it deletes a thread.
- **Answer ratings.** `persistence/feedback.py` keeps one rating per (owner, run) (ADR 0011): a Postgres table beside the Postgres checkpointer, process memory otherwise. `POST /v1/threads/{id}/runs/{run_id}/feedback` records it; the service clears it wherever it deletes a thread.
- **Standing instructions.** `persistence/instructions.py` keeps one text per owner (ADR 0024): a Postgres table beside the Postgres checkpointer, process memory otherwise. `GET` and `PUT /v1/me/instructions` serve it. `AgentService` reads it once per run into the `AuthorizationContext`, never graph state, and `models/instructions.py` appends it to the system prompt of every model call. Agent Server runs have none.
- **User data rights.** `GET /v1/me/threads?limit=&offset=` lists paginated summaries (no message content); `GET /v1/me/export` returns paginated thread history, only user/assistant text, bounded by `APP_USER_DATA_EXPORT_MAX_BYTES`; `DELETE /v1/me/threads` idempotently erases the caller's threads and reports erased/busy counts. With knowledge on, export lists the caller's knowledge bases and documents (metadata only) and erasure tombstones them and queues their purge, as `DELETE /v1/me/knowledge` does; `complete` stays false until the purge has removed them (RAG-07.01). List/export require `threads:read`; bulk erase requires `data:erase`. Export and erasure emit `user_data_exported` and `user_data_erased` audit events.
- **Ownership.** Both endpoints apply the same owner check as conversations. In v0.3.0, GET and DELETE use `X-User-Id` as the pre-auth identity because they have no body; v0.4.0 JWT mode derives ownership from the verified principal under ADR 0006. Missing, foreign and non-persisted threads all return `404 thread_not_found`.
- **Owner discovery.** New checkpoints carry the opaque owner key in checkpoint metadata. `persistence/thread_index.py` lists an owner's threads with their first and last root-checkpoint times, without loading any messages. On Postgres this is one paginated aggregate query served by `neuron_checkpoints_owner_idx`; the in-memory saver (development and test only) scans its checkpoints instead. List and export then load the latest checkpoint only for the threads on the returned page, export stops as soon as it exceeds `APP_USER_DATA_EXPORT_MAX_BYTES`, and bulk erase loads no messages. A thread with no tagged checkpoint is not discoverable by list/export/bulk erase until an authenticated run writes one; per-thread history and deletion remain available for a known thread ID.
- **Retention.** `persistence/retention.py::prune_threads` deletes threads whose newest root checkpoint is older than the cutoff. On Postgres this is one SQL aggregate; for other savers it scans `alist(None)`. Run it with `make prune-threads`.
- **Rate limiting** applies to every `/v1/agent/*` and `/v1/threads/*` route.

### Cancellation, timeouts and concurrency

ADR 0005, decisions 5 and 6.

- **Run lease.** `AgentService.prepare` claims a `RunLease` before any output. `invoke` and `stream` release it when the run ends, whatever the outcome. The SSE response class also releases it, and closes the stream, in a `finally` around the whole response, so it's freed even when sending fails before streaming begins; sse-starlette's own `background` hook would be skipped in that case. Release is idempotent.
  - **Busy thread:** with persistence enabled, a second run on a thread that already has a run in flight is rejected with `409 thread_busy`, and the first run is unaffected. Without persistence, `thread_id` is only a correlation ID and isn't guarded.
  - **Stream cap:** streams also take one of `APP_MAX_CONCURRENT_STREAMS` slots (default `100`); beyond that, `503 too_many_streams`.
  - **Shared or per process:** with `APP_LIMITS_BACKEND=memory` both guards live in process memory and, like ADR 0004's rate limiter, don't coordinate across replicas or workers. With `APP_LIMITS_BACKEND=postgres` the busy-thread check and `APP_MAX_CONCURRENT_RUNS_PER_USER` are shared: each run holds a row in `neuron_run_leases` (`persistence/run_guard.py`; one `READ COMMITTED` transaction per claim, serialised per owner by `pg_advisory_xact_lock`, timestamps from the database's `clock_timestamp()` (not `now()`, which a lock wait would leave stale), `expires_at = clock_timestamp() + APP_RUN_TIMEOUT_SECONDS + 15 s`, row deleted on release). `DELETE /v1/threads/{id}` and the bulk erase hold a lease on each thread while it is deleted. Any guard failure is `503 persistence_error` and no model call runs. `APP_MAX_CONCURRENT_STREAMS` stays per process. The token budget is shared too (#147): `persistence/token_budget.py` keeps a logged ledger `neuron_token_ledger (owner_key, minute, tokens)`; admission reserves `APP_MAX_OUTPUT_TOKENS` plus a prompt estimate under a per-owner `pg_advisory_xact_lock` and every run settles to its real usage in a shielded `finally`, with database-clock minutes and fail-closed `503` on any database error. The request rate limiter is shared too (#148): `persistence/rate_limiter.py` keeps an `UNLOGGED` table `neuron_rate_buckets (key, tokens, refilled_at, allowed)` and spends a token with one `INSERT ... ON CONFLICT DO UPDATE ... RETURNING` per rate-limited request, with database-clock timestamps and a fail-closed `503` on any database error (see Rate Limiting).
- **Run timeout.** Every run, `invoke` or `stream`, is bounded by `APP_RUN_TIMEOUT_SECONDS` (default `120`), which covers all model calls, retries and tool calls. `APP_REQUEST_TIMEOUT_SECONDS` still bounds each individual provider call. For streams, the budget is enforced inside the producer task, so it holds even when the client stops reading. A client that doesn't accept data for 30 seconds is disconnected (`send_timeout`), which frees its lease. On timeout, `invoke` returns `504 run_timeout`; a stream emits `error {"code": "run_timeout", "retryable": true}`, then `done`.
- **Disconnect.** The graph runs in a producer task feeding a queue, and the SSE generator relays it. When the client disconnects, `sse-starlette` cancels the generator, whose `finally` cancels the producer exactly once and waits for it to unwind, logging `agent_stream_cancelled`. Cancelling LangGraph's `astream` cancels the running `agent` node, so model and tool calls stop.
  - The wait uses `asyncio.wait` inside a shielded, bounded anyio scope. A plain `await task` inside the already-cancelled anyio scope would forward a new `cancel()` to the producer on every retry, interrupting LangGraph's cleanup and orphaning the model call (covered by a regression test).
- **Shutdown.** On server shutdown, `sse-starlette` sets the stream's `shutdown_event`. The generator stops the run and sends `error {"code": "service_shutting_down", "retryable": true}` and `done` within a 2-second grace period.
- **Thread state.** A cancelled, timed-out or stopped run doesn't touch the thread's `messages`, because turns commit only on success. The thread can be continued immediately.

## Security Boundaries

The model is not trusted as a security boundary. Tool availability is enforced in application code. Current tools are read-only and bounded. External URLs are rejected if they target local hosts.

## Observability

Security events use the separate `neuron_agent.audit` logger and the fixed JSON schema
below (`timestamp` is UTC ISO-8601). Route this logger/`logger` field to a SIEM sink
independently of application logs. `actor` is only the first 12 hex characters of the
principal owner HMAC; `issuer_id` is the configured `APP_AUTH_ISSUER_ID` alias, never the
issuer URL. `workspace_id` is the company the request works in, once its membership check has
passed (ADR 0023), and ordinary log lines carry it too (`auth_succeeded` comes before that check, so it has none); a company's name is never logged. Fields with no applicable value are `null`. Reasons are stable codes, not
exception or claim text. Authentication success auditing is off by default and can be
enabled with `APP_AUTH_AUDIT_SUCCESS_ENABLED=true`.

```json
{"audit":true,"event":"authorization_denied","outcome":"denied","actor":"4a3f...","issuer_id":"primary","action":"threads:read","resource_type":"thread","resource_id":"00000000-0000-0000-0000-000000000001","request_id":"...","run_id":null,"workspace_id":null,"reason":"insufficient_scope","count":null,"timestamp":"2026-10-10T12:00:00+00:00"}
```

The `output_blocked` event (reason `system_prompt_disclosure`, ADR 0003) records an answer replaced by the output policy; it carries no answer text, and the matching policy-block metric uses the same rule name.

Audit events never contain bearer tokens, raw claims/subjects, email addresses, client IPs,
prompts, answers or tool arguments. With `APP_AUDIT_LOG_ENABLED` the same events also go to a
hash-chained Postgres table (`persistence/audit_log.py`, ADR 0021).
`observability/audit.py::audit` is the only emitter;
it accepts only explicit schema fields and emits through the dedicated logger.

Logs are JSON-formatted through `structlog` and include service, version, environment, request ID, and thread ID where available. LangSmith tracing can be enabled through `APP_ENABLE_LANGSMITH`.

`AgentService.invoke` generates a `run_id` per graph invocation alongside `request_id` (per HTTP call) and `thread_id` (per conversation), binds all three to `structlog`'s contextvars (`observability/logging.py::bind_correlation_context`), and passes `run_id` into the LangChain/LangGraph `RunnableConfig` so the same ID also tags the LangSmith trace when tracing is enabled. Because contextvars are merged into every log line for the duration of the request, correlation IDs appear on tool-call and provider-retry logs without those call sites needing to pass them explicitly.

Beyond correlation IDs, structured logs carry, where applicable: `model` (the configured `provider:model` identifier), `tool` (as `tool_name` on tool-call logs), `error_type` (the raw exception class name) alongside the stable `error_code` from the `AppError` taxonomy, `duration_ms` (per tool call, per agent execution, and per HTTP request), and `retry_count`/`retry_attempt` (provider-retry attempts tracked for the current agent execution via `models/factory.py::get_retry_attempts`). Key log events: `agent_request_completed`/`agent_request_failed`/`agent_request_unexpected_error` (API layer), `agent_execution_started`/`agent_execution_completed`/`agent_execution_failed` (graph layer), `tool_call_succeeded`/`tool_call_failed` and `provider_call_retry_candidate` (model/tool layer).

Streaming and conversation-state telemetry, listed in full in `OPERATIONS.md#streaming-and-conversation-state-events`:
- **Stream summary.** `services/agent_service.py::_StreamStats` emits one summary per stream: `stream_completed` with a `termination` reason or `stream_cancelled` on disconnect. It includes `ttft_ms`, `duration_ms`, and token and event counts. Correlation IDs are set explicitly on these events rather than relying on contextvars, because streams run across tasks.
- **Turn position.** `agent_execution_started` adds `turn` and `history_messages`.
- **Checkpoint I/O.** `persistence/checkpointer.py::instrument_checkpointer` wraps the saver's async read and write methods on the instance, so the saver keeps its class, and logs slow (at least 250 ms) or failed checkpoint operations. Logs carry the operation, backend and duration only, never keys, values or the DSN.
- **LangSmith.** Streamed runs pass the same `run_id` into the `RunnableConfig` as `invoke`, so they're tagged identically in LangSmith.

Logging never includes raw user prompts, tool arguments, exception text, or provider secrets — only stable, pre-classified fields (IDs, names, codes, counts, durations). API keys are read once in `models/factory.py::create_chat_model` and are never passed to a logger. See `SECURITY.md` for the broader logging/secrets policy.

v0.5.0 adds OpenTelemetry traces and metrics, token accounting, LangSmith governance and live evaluation, under [ADR 0007](docs/decisions/0007-evaluation-and-observability.md). Its OpenTelemetry tracing and metrics:
- `observability/telemetry.py` builds the SDK providers from `Settings` and exports over OTLP/HTTP when `APP_OTEL_ENABLED=true`. Otherwise the global no-op providers stay in place and nothing is exported.
- `api/main.py` instruments the FastAPI app, excluding `/health/*`, and records `X-Correlation-ID` on the server span.
- `observability/logging.py::add_trace_context` adds `trace_id` and `span_id` to every log line written inside a valid span context, sampled or not.
- The graph's `agent` node opens one `invoke_agent neuron` span per run, on both deployment paths. `models/factory.py::tracing_middleware`, the outermost agent middleware after the empty-reply retry (below), opens a `chat {model}` span per model call (covering its retries) and an `execute_tool {tool}` span per tool call (covering authorization). `AgentService.stream` opens `neuron.stream` and starts the run's producer task inside it, so the run's spans are its children. Spans hold IDs, names, counts and `AppError` codes only, and `telemetry.start_span` never records exceptions.
- `observability/metrics.py` creates the metric instruments and the views that set histogram buckets and the HTTP metrics' attributes. Metrics are recorded where the matching span is: model and tool calls in `tracing_middleware`, the run in the graph's `agent` node, streams in `AgentService.stream`, checkpoints in `persistence/checkpointer.py`, policy blocks where the rule is enforced, and errors where a request or run fails. Only the attribute keys in `semconv.METRIC_ATTRIBUTE_ALLOW_LIST` label a metric, enforced by a test. The graph module also calls `configure_telemetry` (once per process), so Agent Server exports too.
- `observability/semconv.py` is the only place span, metric and attribute names are defined, pinned to a semantic-conventions version; a test rejects them anywhere else.

Configuration is in `OPERATIONS.md#opentelemetry`.

## Scaling

The service is stateless except for provider clients and graph construction. Horizontal scaling is supported for the HTTP layer. Durable thread state requires Agent Server managed persistence or a configured production checkpointer.

The Knowledge Engine's capacity model (unit costs, three reference sizes, how each component scales, failure modes and SLOs) is in [`docs/operations/knowledge-capacity.md`](docs/operations/knowledge-capacity.md) (RAG-14.04).

## Extensible Agent Platform (v0.7.0)

Designed in [ADR 0009](docs/decisions/0009-extensible-agent-platform.md). The request flow is unchanged; what changed is what the agent harness is built from:

- **Tool registry** (`tools/registry.py`): one `ToolSpec` per tool (scope, risk `read` or `mutating`, source `builtin` or `mcp`, optional `approval_when`, and `in_workspaces` for a tool that works in a company workspace; others are refused there, ADR 0023). Authorization, the model-visible tool list and approval gating all read it.
- **MCP tools** (`tools/mcp/`): pinned, text-only tools from operator-configured servers over Streamable HTTP, read once at start-up. With `"auth": "user"` a call carries a token exchanged for the caller at that server only (`agents/mcp_access.py`, `security/token_exchange.py`, ADR 0022).
- **Approvals**: `HumanInTheLoopMiddleware` pauses a run before a `mutating` tool; the service stores the LangGraph interrupt ID as the approval ID and `POST /v1/threads/{id}/approvals/{approval_id}` resumes it from the thread checkpoint (needs a persistent checkpointer); `GET /v1/threads/{id}/approval` re-reads the pending interrupt for a reloaded client.
- **Memory** (`memory/`): per-user notes in a LangGraph `Store` (in-memory, or `AsyncPostgresStore` on the shared pool) behind `recall`, `remember` and `forget` tools and `/v1/me/memories` routes.
- **Models** (`models/factory.py`): providers `openai`, `nvidia`, `anthropic`; an ordered fallback chain on provider errors; a bounded retry for invalid structured output.
- **Telemetry**: `neuron.approval` and `neuron.memory.*` spans and counters, names only.


Multi-instance deployment, shared Postgres-backed limits and leases, migrations, the container image and the Render reference platform are designed in [ADR 0008](docs/decisions/0008-production-deployment.md) (v0.6.0); they are being implemented issue by issue, so this document describes the code that exists today.

## Web Application (v0.8.0)

Designed in [ADR 0010](docs/decisions/0010-user-application.md). `web/` is a separate single-page app (React, Vite, strict TypeScript) served from its own origin by any static host; it calls the existing API with CORS and a bearer token. The API gains no static-file route and the image does not contain `web/`. The module boundary is the HTTP contract: `web/` shares no code with the Python package, and the stream payloads are pinned to the server's models by `tests/unit/test_web_stream_contract.py`.

- **`lib/stream`**: a typed reader for the seven-event stream (`POST /v1/agent/stream` and the approval stream), with runtime-checked payloads and a guaranteed `error`-then-`done` ending.
- **`lib/auth`**: Authorization Code + PKCE against the identity provider; the token is held in memory only.
- **`features/chat`**: send, stream, stop, retry, sanitised Markdown, and the approval card.
- **`features/data`**: memories, export and erase, on `/v1/me/*`.

Headers for hosting it are in `scripts/web_headers.py` and OPERATIONS.md ("Web Application"); the browser threat model is in SECURITY.md.

## Failure Handling

Expected failures are classified through `AppError` subclasses (`src/neuron_agent/errors/base.py`), each carrying an `ErrorContext(code, http_status, retryable, user_visible, alert)`:

| Exception | Code | HTTP | Retryable | Client sees reason |
| --- | --- | --- | --- | --- |
| `ValidationAppError` | `validation_error` | 400 | no | yes |
| `AuthorizationError` | `authorization_error` | 403 | no | yes |
| `RateLimitError` | `rate_limit_error` | 429 | yes | yes |
| `ProviderQuotaError` | `provider_quota_exhausted` | 503 | no | no |
| `ProviderTimeoutError` | `provider_timeout_error` | 504 | yes | yes |
| `ConfigurationError` | `configuration_error` | 500 | no | no |
| `ProviderError` | `provider_error` | 502 | yes | no |
| `ToolExecutionError` | `tool_execution_error` | 502 | yes | no |
| `StructuredOutputError` | `structured_output_error` | 502 | yes | no |
| `AgentStepLimitError` | `agent_step_limit_exceeded` | 422 | no | yes |
| `AgentExecutionError` | `agent_execution_error` | 500 | yes | no |
| `PersistenceError` | `persistence_error` | 503 | yes | no |
| `ThreadNotFoundError` | `thread_not_found` | 404 | no | yes |
| `ThreadBusyError` | `thread_busy` | 409 | yes | yes |
| `CapacityError` | `too_many_streams` | 503 | yes | yes |
| `RunTimeoutError` | `run_timeout` | 504 | yes | yes |
| `ShuttingDownError` | `service_shutting_down` | 503 | yes | yes |

`api/main.py` centralizes the HTTP mapping: it raises `HTTPException(status_code=exc.context.http_status, detail=...)`, where `detail` is the stable `code` when `user_visible` is `True`, or the generic `internal_server_error` otherwise — so provider/tool/internal failure detail never reaches the client, only the server logs (via `logger.warning`/`logger.exception`). Any exception that isn't an `AppError` also maps to a generic `500 internal_server_error`.

`graphs/main_graph.py::call_agent` classifies failures from the agent loop by underlying exception type: `openai.RateLimitError` → `RateLimitError`, `openai.APITimeoutError` → `ProviderTimeoutError`, `openai.AuthenticationError` → `ConfigurationError`, any other `openai.OpenAIError` → `ProviderError`, `langchain`'s structured-output errors → `StructuredOutputError`, and a LangGraph recursion-limit error → `AgentStepLimitError` (`APP_MAX_AGENT_ITERATIONS` counts model calls; the recursion limit is twice that, because each model and tool call is a step), and anything else falls back to `AgentExecutionError`. When the model replies with no text and no tool call (a reasoning model that spends all of `APP_MAX_OUTPUT_TOKENS` thinking, finish reason `length`), `models/factory.py::empty_reply_retry_middleware` repeats the model call, at most twice and logging `model_empty_reply_retry`, before the empty reply becomes `StructuredOutputError` (#125). It only repeats the model call: tool authorization and `APP_MAX_AGENT_ITERATIONS` are unchanged, and a retried call still counts against the token budget. `models/factory.py` raises `ConfigurationError` for an unsupported model provider or a malformed `provider:model` identifier. Health endpoints do not perform LLM calls.

Every tool call is bounded by `APP_TOOL_TIMEOUT_SECONDS`, except the Data Gateway's tools, which time out on their own after `APP_DATA_GATEWAY_TIMEOUT_SECONDS` and are bounded at the sum of the two, via a `wrap_tool_call` agent middleware (`models/factory.py::tool_timeout_middleware`); a tool that exceeds it raises `ToolExecutionError` directly, which `classify_agent_error` now passes through unchanged instead of reclassifying.

An outer `wrap_tool_call` middleware (`models/factory.py::tool_failure_isolation_middleware`) wraps every tool call — including timeouts from the middleware above — to log invocation metadata safely (`tool_name`, `duration_ms`, `error_code`; never raw arguments or exception text) and to isolate failures: a `ValidationAppError` (e.g. the calculator's rejected input) becomes a `ToolMessage` with `status="error"` and fixed text that never echoes the input, so the model can correct the call or answer without the tool (the failure is still logged as `tool_call_failed`, and the `execute_tool` span records `validation_error`); any other `AppError` (such as a timeout) passes through unchanged and ends the run, while any other exception is reclassified as `ToolExecutionError` so a tool bug can never surface an unclassified error or crash the agent loop. `calculator` additionally rejects expressions over 200 characters as `ValidationAppError` before parsing, bounding recursion depth during AST parsing/evaluation.

Model calls are retried up to `APP_PROVIDER_MAX_RETRIES` times (default `2`, i.e. up to 3 attempts total) via a `wrap_model_call` agent middleware (`models/factory.py::provider_retry_middleware`, built on `langchain`'s `ModelRetryMiddleware`) with exponential backoff (`backoff_factor=2.0`, `initial_delay=1.0s`, `max_delay=60.0s`) and jitter; only transient provider failures (`openai.APIConnectionError`, `APITimeoutError`, `RateLimitError`, `InternalServerError`) are retried — anything else (auth, malformed requests, unrecognized errors) propagates immediately. `on_failure="error"` means retry exhaustion re-raises the original exception rather than returning a degraded answer, so it still flows through `classify_agent_error`. The OpenAI SDK's own client-level retries are disabled (`max_retries=0` on `ChatOpenAI`) so this middleware is the single, centralized retry policy. Each attempt still respects `APP_REQUEST_TIMEOUT_SECONDS`; retries are not wrapped in an additional aggregate timeout.

## Rate Limiting

Every `/v1/agent/*` and `/v1/threads/*` route is protected by a token-bucket limiter, and health endpoints are exempt. This is (`security/rate_limiter.py::InMemoryTokenBucketRateLimiter`, ADR 0004) applied in `api/main.py` before the request reaches `AgentService`. Keyed by client IP, with capacity `APP_RATE_LIMIT_BURST` (default `20`) refilling at `APP_RATE_LIMIT_REQUESTS_PER_WINDOW` / `APP_RATE_LIMIT_WINDOW_SECONDS` (default `60` requests per `60`s). An exceeded limit returns `429 {"detail": "rate_limited"}` with an integer `Retry-After` header, independent of the unrelated `RateLimitError` in the `AppError` taxonomy above (which classifies the *model provider's* rate limiting, not this API-boundary control). With `APP_LIMITS_BACKEND=memory` the limiter is in-process and resets on restart; it does not coordinate across multiple worker processes or instances (see ADR 0004's Consequences). With `postgres` (`persistence/rate_limiter.py`, #148) every replica spends from one `UNLOGGED` token-bucket table: one atomic upsert per rate-limited request, timestamps from the database clock, idle rows deleted as the limiter writes and by the retention job, and a database error fails the request closed (`503 persistence_error`). The `UNLOGGED` table is empty after a crash, failover or point-in-time restore, so every key then gets one fresh burst. `security/auth.py` does not import `api/`: `api/main.py` injects the limiters, the verifier and the client-IP function through `app.state.request_security`, and a test pins that no module in `security/` imports `api/`. In front of the shared IP limiter a bounded in-memory limiter sheds unauthenticated and failed-authentication floods without a database write. Disable with `APP_RATE_LIMIT_ENABLED=false`.
