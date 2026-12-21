# ADR 0005: Conversation State and Streaming

## Status

Accepted. Partially supersedes ADR 0002 (the "local invocation has no checkpointer" decision).

> **Amended by [ADR 0014](0014-knowledge-engine.md)** (Knowledge Engine, accepted 2026-11-02). A Postgres job queue runs ingestion jobs in a separate worker. It does not queue agent runs: the reject-on-busy policy and the rejection of run queues in decision 5 are unchanged.

> **Proposed amendment by [ADR 0018](0018-charts-in-data-answers.md)** (charts in data answers, proposed 2026-12-21, not accepted). The `final` payload's data citations gain an optional `result` (the cited query's columns and at most 50 rows, copied in code from the run's tool artifact). No new event type; protocol version 1 is unchanged, and clients that do not know the field ignore it.

## Problem

v0.3.0 ("Stateful + Streaming", `docs/ROADMAP.md`) requires multi-turn conversations and real-time responses. Today:

- `AgentRequest.thread_id` is accepted and forwarded as `configurable.thread_id`, but `build_graph()` compiles **without a checkpointer**, so every request starts with an empty history. `thread_id` is only a log correlation ID.
- ADR 0002 delegates short-term memory to LangGraph Agent Server. The self-hosted FastAPI path (`make api`, `Dockerfile`) has no persistence at all.
- The only response mode is a single blocking JSON payload from `POST /v1/agent/invoke`.

`AGENTS.md` forbids custom persistence without an ADR. This ADR records the decisions v0.3.0 issues #21–#29 implement.

## Requirements

- Conversations continue across requests, process restarts, and multiple API replicas when a durable backend is configured.
- `make test` stays deterministic and needs no external services.
- The `langgraph.json` / Agent Server deployment keeps working unchanged.
- Responses can be streamed incrementally, with the same validation, limits, error taxonomy, and redaction rules as `/invoke`.
- Conversation data at rest has a defined retention and deletion story.

## Decisions

### 1. Checkpointer selection

A new `persistence/` module owns checkpointer construction, selected by `APP_CHECKPOINTER`:

| Value | Saver | Allowed in |
| --- | --- | --- |
| `auto` (default) | resolves to `memory` in `development`/`test`; refused in `staging`/`production` (ADR 0008 decision 9) | `development`, `test` |
| `memory` | `langgraph.checkpoint.memory.InMemorySaver` | `development`, `test` |
| `postgres` | `langgraph.checkpoint.postgres.aio.AsyncPostgresSaver` over a `psycopg_pool.AsyncConnectionPool` (`autocommit=True`, `row_factory=dict_row`, `prepare_threshold=0`) | any |
| `none` | no checkpointer: stateless, v0.2.0 behaviour | any |

- `auto` gives local development conversations with no setup. Originally it resolved to `none` in staging and production so that an upgrade kept v0.2.0's stateless behaviour; since v0.6.0 (ADR 0008 decision 9) it is refused there, so a deployment must choose `postgres`, or `none` for a deliberately stateless deployment (logged at warning level).
- `memory` is rejected at startup in `staging` and `production`. Process memory isn't durable and isn't shared across replicas (the same reasoning ADR 0002 used).
- The Postgres DSN is a `SecretStr` read only through `Settings`, and it's never logged.
- The pool is opened and closed in the FastAPI `lifespan`. Schema creation (`AsyncPostgresSaver.setup()`) is an explicit, idempotent operator step, `python -m neuron_agent.persistence.cli setup` (`make db-setup`), with an opt-in `APP_CHECKPOINTER_SETUP_ON_STARTUP` for local use. It never runs implicitly per request. Since v0.6.0 (ADR 0008 decision 7) `setup` is the pre-deploy step, it records neuron's own migrations in `neuron_migrations`, and start-up setup is refused in staging and production. The first of those migrations is the index v0.4.0 added to LangGraph's `checkpoints` table: `neuron_checkpoints_owner_idx`, on root checkpoints' `owner` metadata, for the `/v1/me/*` thread listing (#76). It is additive: LangGraph's migrations and queries don't depend on it.
- The module-level `graph` exported to `langgraph.json` is always compiled **without** a checkpointer. Agent Server injects its own persistence. Only `AgentService` passes a checkpointer to `build_graph`.
- Checkpoint serialization registers `neuron_agent.schemas.agent.AgentAnswer` in `allowed_msgpack_modules`. Without it, LangGraph warns that deserializing an unregistered type stored in state will be blocked in a future version.

Rejected:
- SQLite: not shared across replicas.
- Redis: an additional service without a requirement.
- A custom repository layer: duplicates what checkpointers already do.

### 2. Thread semantics and isolation

- The server mints thread IDs as UUIDv4 when the request omits `thread_id`. Client-supplied IDs must be canonical UUIDs (`422 validation_error` otherwise).
- When persistence is enabled, a supplied `thread_id` must refer to an **existing** thread. New threads are only created by the server. This keeps "exists but not yours" and "doesn't exist" indistinguishable.
- A thread is bound to the owner key that created it. In v0.3.0 this is the `user_id_hash` derived from the request; v0.4.0 replaces it in JWT mode with the keyed principal owner defined by ADR 0006. A request whose owner key doesn't match gets the same `404 thread_not_found` as a missing thread.
- With `APP_CHECKPOINTER=none`, there is nothing to look up, so `thread_id` remains a correlation ID (backward compatible).
- v0.3.0's `user_id` is not authenticated. JWT authentication, principal ownership, and the migration boundary are defined by ADR 0006 for v0.4.0.

### 3. What is persisted, and the context window

> **Amended by [ADR 0009](0009-extensible-agent-platform.md) decision 6.** An agent that has `mutating` tools no longer runs with `checkpointer=False`: it inherits the thread's checkpointer so a run paused for approval can resume. Without such tools nothing changes. Thread history is unchanged (user turns and final answers only; the history, export and summary routes read `messages` only), but the checkpoint of a paused or approved run now also holds that run's tool calls and results, which thread deletion and retention remove with the rest.

- Thread history persists only the user turn (`HumanMessage`) and the final answer (`AIMessage`). The intermediate tool-call and tool-result messages produced inside `create_agent` aren't persisted. This avoids storing raw tool output and makes it impossible for history trimming to orphan a tool call from its result.
- A turn is committed atomically. `AgentService` passes the new user message in a per-run `user_message` state field, not in `messages`. The agent node appends both the `HumanMessage` and the final `AIMessage` to `messages` in a single update, only on success. A failed or cancelled run therefore never leaves a dangling user turn in history. Graph inputs that arrive with `messages` already populated (Agent Server, LangGraph Studio) are still supported.
- Per-run fields (`request_id`, `run_id`, `user_message`, `answer`, `error`) are overwritten on every turn and never read across turns.
- Context window: before each agent call, history is trimmed to a token budget (`langchain_core.messages.trim_messages`, keeping the newest turns, starting on a human message). Stored history is capped at `APP_MAX_THREAD_MESSAGES`, and older messages are removed from state with `RemoveMessage`.

Rejected for now: `SummarizationMiddleware`. It adds a second model call per long turn (cost, latency, a new failure mode), and it persists model-written summaries, which become an injection-persistence surface. It can be revisited when an eval shows that trimming loses needed context.

### 4. Streaming protocol

- Endpoint: `POST /v1/agent/stream`, taking the `AgentRequest` body and returning `text/event-stream` (SSE via `sse-starlette`). `/v1/agent/invoke` is unchanged.
- Engine: `graph.astream(stream_mode=["messages", "updates"])`. This is stable across LangGraph 1.x and captures tokens from the model call nested inside the `create_agent` loop. The v1.2 event-streaming API (`astream_events(version="v3")`) was rejected for now: it's newer, and its single-consumer projections add no value for one SSE consumer.
- Event schema (versioned, documented):

  | Event | Data |
  | --- | --- |
  | `run_started` | `request_id`, `thread_id`, `run_id` |
  | `token` | `text` (answer delta) |
  | `preview_reset` | empty: a later model reply replaces the answer text streamed so far, which the client clears (e.g. an answer set aside by the forced data query, DG-02.18). Additive: protocol version 1 |
  | `tool_call` | `name` only, never arguments |
  | `final` | the validated `AgentAnswer` payload (same fields as `AgentResponse`) |
  | `approval_required` | (ADR 0009) the pause: `request_id`, `thread_id`, `approval` (`approval_id`, `actions` with their arguments in full, `allowed_decisions`); instead of `final`. Additive: protocol version 1 |
  | `error` | `code`, `retryable`, following `AppError.user_visible` rules |
  | `done` | empty |

- Structured output: the model emits `AgentAnswer` as JSON. Token deltas are produced by incrementally parsing the partial JSON (`langchain_core.utils.json.parse_partial_json`) and emitting only the growth of the `answer` field. Plain-text model output is streamed as is. Tokens are a best-effort preview; the `final` event always carries the schema-validated answer and is authoritative.
- Errors before the first byte (validation, rate limit, body size, unknown thread) use normal HTTP status codes. Errors after the stream has started become a single `error` event followed by closing the stream.
- Responses set `Cache-Control: no-cache` and `X-Accel-Buffering: no`, and send periodic heartbeat comments.

Rejected: WebSockets (bidirectional is not needed, and they're harder to proxy and rate-limit); `GET` with query parameters (puts the prompt in URLs and access logs).

### 5. Concurrent runs on one thread

The double-texting strategy is **reject**. A second run on a thread with a run in flight gets `409 thread_busy`, and the first run is unaffected. With `APP_LIMITS_BACKEND=memory` the guard is process-local (an in-memory set of active thread IDs), so it doesn't coordinate across replicas. With `APP_LIMITS_BACKEND=postgres` it is shared: each run holds a lease row in Postgres, unique per thread, so a second run on the same thread is refused on whichever replica it lands (ADR 0008 decision 8; `persistence/run_guard.py`). `APP_MAX_CONCURRENT_RUNS_PER_USER` is shared the same way; `APP_MAX_CONCURRENT_STREAMS` stays per process, by design. The Postgres guard fails closed: if the database cannot answer, the run is refused with `503 persistence_error` and the model is not called.

Rejected: enqueue, interrupt, and rollback (Agent Server's other multitask strategies). They need a run queue and cross-replica coordination, which ADR 0001 rules out without a requirement.

### 6. Cancellation and limits

- A client disconnect cancels the in-flight graph task, which stops provider and tool calls.
- Streamed runs are bounded by the same request timeout and recursion limit as `/invoke`.
- The number of concurrently open streams per process is capped (`503` beyond the cap).
- A cancelled or failed run leaves the thread's `messages` at the last completed turn (see the atomic turn commit in decision 3).

### 7. Conversation data at rest

- Checkpoints contain user prompts and model answers, so they're user data.
- `DELETE /v1/threads/{thread_id}` removes all checkpoints for a thread (`adelete_thread`).
- `APP_THREAD_RETENTION_DAYS` drives an idempotent prune job (`make prune-threads`) that operators schedule. `PostgresSaver` has no built-in TTL.
- Encryption at rest is delegated to the database or storage layer. LangGraph's `EncryptedSerializer` is a documented option, not enabled by default.

## Non-goals (v0.3.0)

- Long-term or cross-thread memory (LangGraph `Store`).
- Resumable or replayable streams.
- WebSockets.
- Multi-replica concurrency coordination (in v0.3.0; added by ADR 0008 with `APP_LIMITS_BACKEND=postgres`).
- Authentication: v0.4.0, defined by ADR 0006.

## Consequences

- Local development gets working multi-turn conversations with no setup. `make test` stays dependency-free.
- Production gains durable conversations by configuring Postgres. Operators now own a database: setup, backups, retention, and capacity are documented in `OPERATIONS.md`.
- `langgraph-checkpoint-postgres` and `psycopg[binary,pool]` become runtime dependencies.
- With `APP_LIMITS_BACKEND=memory` (the default) the thread-busy guard and stream cap are per-process: multi-replica deployments get correct persistence, but concurrent same-thread runs on different replicas aren't prevented. With `APP_LIMITS_BACKEND=postgres` the thread-busy guard and the per-user run cap are shared through Postgres lease rows (ADR 0008 decision 8); the stream cap stays per process.
- Streamed tokens may be cut short by an error. Clients must treat `final` as the authoritative answer.
