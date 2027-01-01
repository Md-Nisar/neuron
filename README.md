<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/neuron-logo-dark.png">
    <img src="assets/brand/neuron-logo-light.png" alt="Neuron" width="340">
  </picture>
</p>

<p align="center">
  <strong>Ask your company's documents and data in plain language, and get answers you can check.</strong>
</p>

<p align="center">
  v1.5.0 · Python 3.13 · LangGraph · FastAPI · PostgreSQL + pgvector · <a href="LICENSE">Apache-2.0</a>
</p>

---

## What Neuron does

- **Answers from your documents.** Upload PDFs, Office files, Markdown or public web pages into a
  knowledge base. Every answer cites the exact passage it came from, and citations are checked in
  code.
- **Answers from your tables.** Totals, counts and averages over uploaded spreadsheets and CSV
  files, computed with a read-only query and cited to the sheet.
- **Answers from your database** (experimental, off by default). The Data Gateway turns a
  question into SQL, validates it, and runs it read-only under the asker's own database role.
- **Secure by design.** Sign-in through any OIDC provider, every tool allow-listed and checked on
  each call, retrieved text treated as untrusted. The model is never the security boundary.
- **For one person or a whole company** (companies are off by default). People join a company by
  invitation link and share knowledge bases there. Private chats stay private, from its owners too.
  [Guide](docs/product_documentation/how-to/company-workspaces.md).
- **Shows its work.** Answers stream as they are written, with the steps taken above them.

## See it

| Documents | Database | Both together |
| :---: | :---: | :---: |
| [![Knowledge demo](assets/demo/neuron-hr-knowledge-demo-poster.png)](assets/demo/neuron-hr-knowledge-demo.mp4) | [![Connect your database demo](assets/demo/neuron-connect-database-demo-poster.png)](assets/demo/neuron-connect-database-demo.mp4) | [![Documents and data demo](assets/demo/neuron-hr-combined-demo-poster.png)](assets/demo/neuron-hr-combined-demo.mp4) |

Recorded live on a fictional company's synthetic data. [How they were made](assets/demo/README.md).

## Architecture

```mermaid
flowchart TB
    user([People]) --> web[Web app]
    web -. sign-in .-> idp[OIDC provider]
    web -- bearer token --> api

    subgraph neuron[Neuron]
        direction LR
        api[API<br/>FastAPI] --> service[Agent service<br/>threads · streaming] --> agent[Agent<br/>LangGraph] --> tools[Allow-listed<br/>tools]
        worker[Ingestion<br/>worker]
    end

    agent --> llm[Chat model]
    api -. queues uploads .-> worker
    worker --> parse[Parser and<br/>embedding model]

    subgraph pg[PostgreSQL + pgvector]
        direction LR
        state[(Threads<br/>memory · jobs)]
        kb[(Knowledge<br/>index)]
    end

    service --> state
    tools --> kb
    worker --> kb
    tools -. optional .-> gateway[Data Gateway<br/>read-only SQL] --> db[(Your database)]
```

A request is verified at the API, authorized for each tool call, and answered by one agent loop
that searches only the knowledge bases the person may use. Uploads are parsed, chunked and
embedded by a separate worker. The Data Gateway is its own process: it holds the database
credentials, and the agent reaches it only over HTTP. Details: [ARCHITECTURE.md](ARCHITECTURE.md)
and the [decision records](docs/decisions/).

## Quick start

One command starts the whole local stack: Postgres with pgvector, Keycloak with the login theme, the API, the knowledge worker and the web app. You need only Docker with Compose v2.

```bash
docker compose up --build    # or: make up (detached; make down stops it)
```

Open http://localhost:5173 and sign in as `alice` / `dev-only-alice` (`bob` / `dev-only-bob` can only read threads). The API is on http://127.0.0.1:8000 and Keycloak on http://localhost:8180 (`admin` / `admin-local-only`). Every port binds to loopback and every credential is a throwaway one, so this is for development only.

With no key the stack uses the fake development model and fake embeddings, and makes no external call. For a real model, put `NVIDIA_API_KEY` (or `OPENAI_API_KEY`) and `APP_DEFAULT_MODEL` in `.env`; add `APP_KNOWLEDGE_EMBEDDING_PROVIDER=nvidia` to embed documents with NVIDIA too. PDF and Office files need docling-serve, a 7.6 GB image that takes about 2.5 minutes to start: add `COMPOSE_PROFILES=pdf` and `APP_KNOWLEDGE_PARSER_URL=http://docling:5001` to `.env`. The top of `docker-compose.yml` lists every option. `docker compose down -v` deletes the data.

## Prerequisites

- Python 3.13
- `uv` 0.11 or newer
- Optional: `OPENAI_API_KEY`, or `NVIDIA_API_KEY` for free-tier development models, for live model calls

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

Set `OPENAI_API_KEY` in `.env` before live model execution. Without a key, development and test environments use a fake local chat model so health checks and deterministic tests still run.

For development you can use a model from NVIDIA's API catalog instead (`build.nvidia.com`, which offers OpenAI-compatible models on a free tier): set `NVIDIA_API_KEY` and `APP_DEFAULT_MODEL=nvidia:<model-id>`, such as one of the checked models in `EVALUATION.md` ("Development models"). The app calls NVIDIA's OpenAI-compatible endpoint (`https://integrate.api.nvidia.com/v1`) through the same client, retries and error handling. The model must support tool calling. The free tier is for development and evaluation; keep real user data off it.

Anthropic is a third provider (`ANTHROPIC_API_KEY` or `APP_ANTHROPIC_API_KEY`, `APP_DEFAULT_MODEL=anthropic:<model-id>`). It is covered by unit tests with fakes only: v0.7.0 has no funded Anthropic key, so it has **not been run against the live API**. Without a key, development and test fall back to the local fake model, like the other providers.

A self-hosted OpenAI-compatible server (vLLM, SGLang) is the fourth: `APP_DEFAULT_MODEL=openai_compatible:<model>` with `APP_OPENAI_COMPATIBLE_BASE_URL` (its `/v1` URL) and an optional `APP_OPENAI_COMPATIBLE_API_KEY`. It never falls back to the fake model, since it may need no key.

To keep answering when the default model is down or unavailable to the account, list fallbacks: `APP_FALLBACK_MODELS='["anthropic:<model-id>"]'`. They are tried in order after the default model's own retries; each switch is logged and counted by model id. A default model that failed is skipped for 60 s, so a hung one does not cost every call its timeout. Start-up refuses a list the run timeout would never reach: `APP_REQUEST_TIMEOUT_SECONDS` x (`APP_PROVIDER_MAX_RETRIES` + 1) must be under `APP_RUN_TIMEOUT_SECONDS`, which the defaults (60 s x 3 against 120 s) are not; `APP_REQUEST_TIMEOUT_SECONDS=30` is.

## Authentication

Every `/v1/*` route requires an OAuth 2.0 / OIDC bearer access token (a signed JWT) when `APP_AUTH_MODE=jwt`, which staging and production enforce (ADR 0006). The token's verified issuer and subject identify the caller and own their threads; scopes grant permissions:

| Scope | Allows |
| --- | --- |
| `agent:invoke` | `POST /v1/agent/invoke`, `POST /v1/agent/stream` |
| `agent:approve` | `GET /v1/threads/{id}/approval` (read the pending approval), `POST /v1/threads/{id}/approvals/{approval_id}` (decide a tool call that needs approval) |
| `threads:read` | `GET /v1/threads/{id}/messages`, `GET /v1/me/threads`, `GET /v1/me/export` |
| `threads:write` | `PATCH /v1/threads/{id}` (rename a conversation) |
| `feedback:write` | `POST /v1/threads/{id}/runs/{run_id}/feedback` (rate an answer) |
| `threads:delete` | `DELETE /v1/threads/{id}` (delete one conversation) |
| `data:erase` | `DELETE /v1/me/threads` (erase all of the caller's conversations, memories and knowledge), `DELETE /v1/me/knowledge` (erase all of the caller's knowledge), each in the workspace of the request only |
| `memories:read` | `GET /v1/me/memories` |
| `memories:write` | `DELETE /v1/me/memories/{id}`, `DELETE /v1/me/memories` |
| `knowledge:read` | `GET /v1/knowledge/bases`, `GET /v1/knowledge/bases/{kb_id}/documents`, `GET /v1/knowledge/documents/{doc_id}`, `GET /v1/knowledge/documents/{doc_id}/chunks/{chunk_id}`, `GET /v1/knowledge/documents/{doc_id}/file`, `POST /v1/knowledge/search` (in development, v1.1.0) |
| `knowledge:write` | `POST /v1/knowledge/bases`, `PATCH /v1/knowledge/bases/{kb_id}`, `DELETE /v1/knowledge/bases/{kb_id}`, `POST /v1/knowledge/bases/{kb_id}/documents`, `POST /v1/knowledge/bases/{kb_id}/web-pages`, `DELETE /v1/knowledge/documents/{doc_id}` (in development, v1.1.0) |
| `knowledge:admin` | `GET` and `PUT /v1/knowledge/bases/{kb_id}/grants`: share a base with a token role, or with everyone in its company (ADR 0023), for whoever administers it (RAG-09.03) |
| `workspaces:read` | `GET /v1/me/workspaces` (the companies you are in); `GET /v1/workspace/members`, `/v1/workspace/invitations` and `/v1/workspace/usage`, for owners and admins of the company in `X-Workspace-Id`; `GET /v1/workspace/export`, for its owners (ADR 0023, off by default) |
| `workspaces:manage` | `PATCH` and `DELETE /v1/workspace/members/{member_id}` (change a member's role or remove them), `POST /v1/workspace/invitations` and `DELETE /v1/workspace/invitations/{invitation_id}` (make or revoke a link), for the same people; `DELETE /v1/workspace/members/me` (leave), for every member; `POST /v1/workspace/invitations/accept` (join), for whoever holds a link; `POST /v1/workspace/deletion` (delete the company), for its owners |
| `tools:calculator` | lets the agent use the `calculator` tool |
| `tools:list_knowledge_bases`, `tools:search_knowledge`, `tools:get_document_excerpt` | let the agent use those knowledge tools (in development, v1.1.0) |
| `tools:find_tables`, `tools:query_table` | let the agent find tables in XLSX and CSV uploads and run read-only SQL on one (RAG-11.01, v1.4.0) |
| `tools:mcp.<server>.<tool>` | lets the agent use that MCP tool |

### Approving a tool call

A tool whose risk is `mutating` (an MCP tool configured that way, or a future built-in) never runs without a human decision. When the model calls one, `POST /v1/agent/invoke` returns `200` with `"status": "approval_required"` and the call exactly as the model made it:

```json
{"status": "approval_required", "request_id": "...", "thread_id": "...",
 "approval": {"approval_id": "...", "actions": [{"name": "...", "args": {}}],
              "allowed_decisions": ["approve", "reject"]}}
```

The run has ended; nothing was done. Decide it with `POST /v1/threads/{thread_id}/approvals/{approval_id}` and `{"decision": "approve"}` or `{"decision": "reject"}` (scope `agent:approve`). That starts a new run, with its own rate limit, token budget and timeout, and returns the usual answer (or another `approval_required`). You cannot edit the call; reject and ask again. A client that reloaded can read the pending approval again with `GET /v1/threads/{thread_id}/approval` (scope `agent:approve`: only someone who can decide it sees the arguments); it returns the same `approval_required` object, or the same `404 approval_not_found` when nothing is pending. A decision is single-use: an unknown, someone else's or already-decided approval is the same `404 approval_not_found`. While a decision is pending the thread refuses new messages with `409 approval_pending`. Approvals need thread persistence (not `APP_CHECKPOINTER=none`). Over SSE, `POST /v1/agent/stream` ends with an `approval_required` event (same `approval` object) instead of `final`, and `POST /v1/threads/{thread_id}/approvals/{approval_id}/stream` decides it and streams the continuation. `tool_call` events still carry only the tool name; the arguments appear only in the approval.

`.env.example` starts in `APP_AUTH_MODE=none`, a development-only mode with no authentication in which every caller is the same untrusted local identity. To run locally with real tokens and no identity provider, use the development token tools (development only; they refuse to run unless `APP_ENV=development`):

```bash
make dev-auth >> .env   # once: creates a signing key in .dev/ and appends the jwt settings
make dev-jwks           # terminal 1: serves the public key on http://127.0.0.1:8765/jwks.json
make api                # terminal 2: the API, now in jwt mode
TOKEN=$(make -s dev-token)   # terminal 3: a 1-hour token for subject dev-user with every scope
```

`uv run python scripts/dev_token.py --sub alice --scope "agent:invoke threads:read"` mints a token for another subject or with fewer scopes. To connect a real identity provider, see `OPERATIONS.md#identity-provider`.

Errors: a missing, expired or otherwise invalid token gets `401 authentication_error` with `WWW-Authenticate: Bearer error="invalid_token"`; a valid token without the route's scope gets `403 authorization_error`; if the identity provider's keys can't be fetched, `503 authentication_unavailable`.

## Running

```bash
make api
```

Health endpoints (never authenticated):

- `GET /health/live`
- `GET /health/ready`

Invoke:

```bash
curl -X POST http://127.0.0.1:8000/v1/agent/invoke \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"message":"What is 19 * 3?"}'
```

In `APP_AUTH_MODE=none`, leave out the `Authorization` header.

### Conversations

Every response returns a `thread_id`. Send it back to continue the same conversation, and the agent sees the earlier turns:

```bash
THREAD=$(curl -s -X POST http://127.0.0.1:8000/v1/agent/invoke \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"message":"My name is Ada."}' | jq -r .thread_id)

curl -s -X POST http://127.0.0.1:8000/v1/agent/invoke \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"message\":\"What is my name?\",\"thread_id\":\"$THREAD\"}"
```

Thread rules:
- Thread IDs are server-minted UUIDs. Omit `thread_id` to start a new conversation.
- A thread belongs to the token subject that created it. Anyone else gets `404 thread_not_found`, exactly as for a thread that doesn't exist.
- A second request on a thread while a run is still in flight gets `409 thread_busy`.

Read or delete a thread, and list, export or erase all of your threads:

```bash
AUTH="Authorization: Bearer $TOKEN"
curl -s "http://127.0.0.1:8000/v1/threads/$THREAD/messages?limit=50" -H "$AUTH"
curl -s -X DELETE "http://127.0.0.1:8000/v1/threads/$THREAD" -H "$AUTH"   # 204
curl -s "http://127.0.0.1:8000/v1/me/threads?limit=50&offset=0" -H "$AUTH"
curl -s "http://127.0.0.1:8000/v1/me/export?limit=5&offset=0&message_limit=20&message_offset=0" -H "$AUTH"
curl -s -X DELETE "http://127.0.0.1:8000/v1/me/threads" -H "$AUTH"
```

The messages endpoint also returns each assistant tool call as `tool_calls`: `name`, a bounded `summary` of the arguments (at most 200 characters, built by the server) and a `status` of `pending` (waiting for an approval), `completed`, `failed` or `rejected`. Tool output is never returned.

Export returns only user and assistant text and is bounded by `APP_USER_DATA_EXPORT_MAX_BYTES` (default 5 MB); use the returned pagination fields to fetch further threads/messages. Listing returns summaries without conversation content. See `SECURITY.md` for retention and coverage limitations.

Persistence is selected with `APP_CHECKPOINTER`:
- `auto` (the default) keeps threads in memory in development and test. They're lost on restart.
- `postgres` is the setting for anything durable: see `OPERATIONS.md#thread-persistence-postgres`, or run `docker compose up` for the whole local stack on Postgres.

### Streaming

`POST /v1/agent/stream` takes the same body as `/invoke` and streams server-sent events: `run_started` (with `request_id`, `thread_id` and a server-generated `run_id`), then `token` events (answer text deltas), `preview_reset` (the answer text so far was set aside: clear it, a later reply replaces it) and `tool_call` events (tool names only), then `final` (the same fields as the `/invoke` response, including the same `run_id`) or `error`, and finally `done`.

```bash
curl -N -X POST http://127.0.0.1:8000/v1/agent/stream \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"message":"What is 19 * 3?"}'
```

The browser's `EventSource` can't send a body or an `Authorization` header, so read the stream with `fetch`. This minimal reader works in browsers and Node 18+. A browser page on another origin also needs that origin in `APP_CORS_ALLOWED_ORIGINS`:

```javascript
const token = process.env.TOKEN; // in a browser, the access token from your OIDC client
const response = await fetch("http://127.0.0.1:8000/v1/agent/stream", {
  method: "POST",
  headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
  body: JSON.stringify({ message: "What is 19 * 3?" }),
});
if (!response.ok) throw new Error(`HTTP ${response.status}: ${await response.text()}`);

const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
let buffer = "";
for (;;) {
  const { value, done } = await reader.read();
  if (done) break;
  buffer += value.replaceAll("\r\n", "\n");
  let end;
  while ((end = buffer.indexOf("\n\n")) !== -1) {
    const block = buffer.slice(0, end);
    buffer = buffer.slice(end + 2);
    const event = block.match(/^event: (.*)$/m)?.[1];
    const data = block.match(/^data: (.*)$/m)?.[1];
    if (!event) continue; // heartbeat comment
    const payload = JSON.parse(data);
    if (event === "token") process.stdout.write(payload.text); // in a browser, append to the page
    if (event === "final") console.log("\nfinal:", payload.answer);
    if (event === "error") console.error("\nerror:", payload.code, "retryable:", payload.retryable);
  }
}
```

Treat `token` events as a live preview. The `final` event carries the validated answer. Authentication, validation and authorization failures, `404`, `409`, `429` and `503` are ordinary HTTP errors returned before the stream starts. A token that expires mid-stream doesn't end the stream; it's checked once, at the start.

## Memory (optional)

With `APP_MEMORY_ENABLED=true` the assistant can keep notes for each user, only when the user asks and only after they approve (ADR 0009). The `remember` tool saves only words the user wrote; `recall` reads them back; `forget` deletes one (scopes `tools:remember`, `tools:recall`, `tools:forget`). Users see and control their notes without the model: `GET /v1/me/memories` lists them, `DELETE /v1/me/memories/{id}` and `DELETE /v1/me/memories` delete them, `GET /v1/me/export` includes them on its first page, and `DELETE /v1/me/threads` (erase my data) deletes them with the threads (`erased_memory_count`). Deleting a single thread does not delete memories. Memories are stored per user (the owner key, never the raw identity) with the limits `APP_MEMORY_MAX_ITEMS`, `APP_MEMORY_MAX_CHARS` and `APP_MEMORY_TTL_DAYS`. Run `setup` after enabling it on Postgres. Not available through Agent Server.

## MCP tools (optional)

The agent can use read-only tools from an [MCP](https://modelcontextprotocol.io) server you run or trust (ADR 0009). Nothing is loaded unless you set `APP_MCP_SERVERS`.

1. Start a server. For a local try-out: `uv run python scripts/mcp_reference_server.py` (a unit converter on `http://127.0.0.1:8765/mcp`).
2. Pin it: `uv run neuron-mcp-pin http://127.0.0.1:8765/mcp --name units`. It prints each tool's description and input schema (read both: the model reads them) and a config entry with a SHA-256 pin of the tool's name, description and input schema.
3. Save the entry in a file as `{"servers": [ ... ]}`, set `"risk": "read"` for tools that change nothing, and point `APP_MCP_SERVERS` at it. A remote server must be `https`; give it a token with `APP_MCP_BEARER_TOKENS='{"units": "<token>"}'` (or `"auth": "none"`).
4. Grant the scope `tools:mcp.<server>.<tool>` to the users who may use it (development with `APP_AUTH_MODE=none` grants all).

A tool whose definition later differs from its pin, or that is not in the file, is not registered. Only Streamable HTTP is supported (no stdio). Tools are read once at start-up, so restart after changing the server or the file. Tools marked (or defaulting to) `mutating` are refused until human approval exists.

## Knowledge files (in development, v1.1.0)

With `APP_KNOWLEDGE_ENABLED=true` a user can manage their own knowledge bases and upload documents to them; the worker then ingests each one (ADR 0014, `docs/product/RAG_IMPLEMENTATION_TRACKER.md`):

| Route | Does |
| --- | --- |
| `GET /v1/knowledge/bases` | The caller's knowledge bases, oldest first: `kb_id`, `name`, `processing`, `language`, `created_at`, `access`, `document_count` (live documents) and `shared` (whether a role or the company gives anyone else access); both are `null` in the create and rename responses |
| `POST /v1/knowledge/bases` | `{"name": "...", "processing": "hosted", "language": "simple"}` (`processing` optional, or `self_hosted`; `language` optional, a built-in Postgres text search configuration such as `english` or `german`, fixed at creation, RAG-09.08); `201`. At most `APP_KNOWLEDGE_MAX_BASES_PER_USER` (20), then `409 knowledge_base_limit_reached` |
| `PATCH /v1/knowledge/bases/{kb_id}` | `{"name": "..."}`: rename |
| `DELETE /v1/knowledge/bases/{kb_id}` | `202`: the base and its documents disappear at once, and the worker's purge then deletes their files, rows, chunks and embeddings, then the base |
| `POST /v1/knowledge/bases/{kb_id}/documents` | Upload: `multipart/form-data` with one `file` part and an optional `title` field (else the file name); optional `Idempotency-Key` header (1–200 printable ASCII characters). `202` with `doc_id`, `kb_id`, `status` (`queued`) and `status_url` |
| `POST /v1/knowledge/bases/{kb_id}/web-pages` | Add a web page (in development, v1.3.0): JSON `url` (public `https`, no credentials; `422 url_not_allowed` otherwise) and optional `title` (else the URL); optional `Idempotency-Key`. `202` as an upload; the worker fetches it, and the same URL in the base returns its document |
| `GET /v1/knowledge/bases/{kb_id}/documents?limit&offset&q&status&sort` | A page of the base's documents, with `total` (the documents that match): `doc_id`, `kb_id`, `title`, `mime_type`, `size_bytes`, `page_count`, `status`, `error_code`, `created_at`, `updated_at`. Optional: `q` matches titles, case-insensitively (up to 300 characters); `status` is `processing` (`queued`, `parsing`, `embedding`), `ready` or `failed`; `sort` is `oldest` (the default), `newest`, `name`, `updated` (most recent first) or `size` (largest first). Any other value is `422` |
| `GET /v1/knowledge/documents/{doc_id}` | One document: the same fields. `status` is the stage, below |
| `GET /v1/knowledge/documents/{doc_id}/chunks/{chunk_id}` | The passage behind a citation: its extracted text, headings and pages, with `?neighbours=1` to `3` chunks on each side. Only for a `ready` document; a chunk of another document is `404` |
| `GET /v1/knowledge/documents/{doc_id}/file` | The original file, always as an attachment (`Content-Disposition: attachment`, `nosniff`); text and Markdown go out as `text/plain` |
| `POST /v1/knowledge/search` | `{"query": "...", "kb_ids": [...], "limit": 5}`: hybrid search over the caller's bases (`query` 1–500 characters; `kb_ids` optional, 1–10, narrows the search, and an id that is not one of the caller's bases is ignored; `limit` 1–10). `status` (`ok` or `no_relevant_results`) and `results`: `chunk_id`, `doc_id`, `kb_id`, `title`, `ordinal`, `text`, `headings`, `page_start`, `page_end`, `score`, best first |
| `DELETE /v1/knowledge/documents/{doc_id}` | `202`: the document disappears at once, and the worker's purge then deletes its file, row, chunks and embeddings. A second delete is `404` and queues nothing |

The assistant reads the same bases through three tools, on the FastAPI path only (not through Agent Server): `list_knowledge_bases`, `search_knowledge` (`query`, optional `kb_ids` and `limit`, the same limits as the route; at most 5 searches per answer) and `get_document_excerpt` (a `cite_id` a search returned in the same answer, with `window` 0 to 2 neighbouring passages; at most 10 per answer). Each needs its `tools:` scope. Results reach the model as data, at most 6,000 characters, and after a knowledge result any MCP call needs the user's approval. A request to `/v1/agent/invoke` or `/v1/agent/stream` can add `knowledge_base_ids` (1 to 10) to narrow the answer to those bases: the tools list and search only them, whatever `kb_ids` the model gives, and an id that is not one of the caller's bases is ignored. The list is not stored with the thread: to keep a run narrowed after an approval, send the same `knowledge_base_ids` with the decision (`POST /v1/threads/{thread_id}/approvals/{approval_id}` and its `/stream` form); without it the continued run searches all of the caller's bases.

A name is 1 to 80 characters without control characters; unknown fields are `422`. Another user's base, a deleted one and an unknown id are all `404 knowledge_base_not_found` (`knowledge_document_not_found` for a document, also when its base is deleted). Titles are user text: clients show them as text. With knowledge off every route is `404 knowledge_disabled`.

Upload rules:

- The file's **content** decides its type; the type the client sends only chooses between Markdown and plain text. Anything else, HTML or XML among them (except inside Markdown), is `415 unsupported_media_type`; a mislabelled, encrypted, macro-enabled or non-Office archive file gets the matching code below with `415`. An empty file is `422 empty_file`.
- A file over `APP_KNOWLEDGE_PARSE_MAX_BYTES` (50 MB) is `413 file_too_large`, and a body declared over that plus 64 KiB is `413 payload_too_large` before it is read. A refused file stores nothing.
- The same `Idempotency-Key` again returns the first document without reading the body (`409 idempotency_key_reused` if that key was used for another base or a deleted document). The same content again in the same base returns the existing document.
- Each API process reads at most `APP_KNOWLEDGE_UPLOAD_CONCURRENCY` (4) uploads at once, since each is held in memory while its type is checked; more get `429 upload_busy` with `Retry-After`. Downloads are capped the same way by `APP_KNOWLEDGE_DOWNLOAD_CONCURRENCY` (4; `429 download_busy`), and one user holds at most two upload and two download slots, and a body that has not fully arrived after 300 seconds, or arrives at under about 16 KB a second, is `408 upload_timeout`.
- Per-user quotas (RAG-02.05), checked before the file is stored and again under a per-owner lock when its row is inserted: stored bytes (`APP_KNOWLEDGE_MAX_BYTES_PER_USER`, 1 GB) are `413 byte_quota_exceeded`, documents (`APP_KNOWLEDGE_MAX_DOCUMENTS_PER_USER`, 1,000) `413 document_quota_exceeded`, parsed pages (`APP_KNOWLEDGE_MAX_PAGES_PER_USER`, 20,000) `413 page_quota_exceeded`, and documents still being ingested (`APP_KNOWLEDGE_MAX_INGESTING_PER_USER`, 5) `429 ingestion_concurrency_exceeded` with `Retry-After: 30`. A web page counts as the largest file allowed (`APP_KNOWLEDGE_PARSE_MAX_BYTES`, 50 MB) until the worker has stored it. Bytes, documents and pages count a deleted base's documents until the purge removes them; a page count is known only after parsing, so the page quota can be passed by the documents still being ingested. The same content again returns the existing document and uses no quota.
- The file name is used only as the default title; it never reaches a storage key or a log line.

These are the file types the parser accepts:

| Format | Media type | Parsed by |
| --- | --- | --- |
| PDF, including scanned pages (OCR) | `application/pdf` | docling-serve |
| Word (`.docx`) | `application/vnd.openxmlformats-officedocument.wordprocessingml.document` | docling-serve |
| Excel (`.xlsx`) | `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet` | docling-serve |
| PowerPoint (`.pptx`) | `application/vnd.openxmlformats-officedocument.presentationml.presentation` | docling-serve |
| Plain text (`.txt`; a form feed starts a new page) | `text/plain` | Neuron |
| Markdown (`.md`) | `text/markdown` | Neuron |
| CSV (`.csv`; UTF-8, one table, its first row the header) | `text/csv` | Neuron |

The type is read from the file's content, not its name. Refused, each with a stable error code: encrypted PDFs (`encrypted_pdf`), archives (`archive_refused`), macro-enabled Office files such as `.docm` (`macro_refused`), legacy `.doc`/`.xls`/`.ppt` and anything else (`unsupported_media_type`), and files over the caps `APP_KNOWLEDGE_PARSE_MAX_BYTES` (50 MB), `APP_KNOWLEDGE_PARSE_MAX_PAGES` (2,000) and `APP_KNOWLEDGE_PARSE_MAX_PAGE_CHARS` (50,000). docling-serve runs in its own container with no network access (`--profile knowledge` in the reference stack); the worker sends it the file's bytes, never a URL.

A document's `status` moves `queued` → `parsing` → `embedding` → `ready`, or ends `failed` with an `error_code`; `deleting` means it was deleted and is being purged. Re-processing a `ready` or `failed` document replaces its chunks. `error_code` is one stable value, never an error message:

| `error_code` | Meaning |
| --- | --- |
| `encrypted_pdf`, `archive_refused`, `macro_refused`, `unsupported_media_type`, `media_type_mismatch`, `empty_file` | The file was refused (see above) |
| `file_too_large`, `too_many_pages`, `page_too_long`, `too_many_blocks`, `decompression_limit` | Over a cap |
| `url_not_allowed`, `fetch_http_status`, `fetch_too_many_redirects`, `fetch_too_large`, `unsupported_type`, `unsupported_encoding`, `duplicate_content` | A web page was refused: a non-public address, an error status, too many redirects, over the size cap, not HTML, an unknown charset, or a copy of a page already in the base |
| `fetch_timeout`, `fetch_failed` | The page's server did not answer on any attempt |
| `no_text` | Parsed, but no text to index (an image-only file OCR could not read, or headings only) |
| `parser_timeout`, `parser_failed`, `parser_output_invalid`, `parser_output_too_large` | docling-serve, or Neuron's CSV reader for a `.csv`, could not convert it; the same file would fail again |
| `parser_unavailable`, `parser_not_configured` | docling-serve was down for every retry, or is not configured |
| `processing_locality_forbidden` | The knowledge base is self-hosted only and the embedding provider is hosted |
| `embedding_*` | The embedding provider refused or failed for every retry |
| `blob_not_found`, `blob_checksum_mismatch`, `blob_backend_error` | The stored original is missing, altered or unreachable |
| `worker_lost`, `ingest_failed` | The worker died or failed unexpectedly on every attempt |
| `ingest_stalled` | The document was left without a job and was queued again twice without finishing (the reconcile task) |

## Migrating from 0.3.x

0.4.0 replaces caller-chosen identity with verified tokens. Breaking changes:

- **Bearer tokens are required in staging and production.** Settings refuse to start there unless `APP_AUTH_MODE=jwt` with an issuer, audience, HTTPS JWKS URL and `APP_IDENTITY_HASH_KEY` (`OPERATIONS.md#identity-provider`). Send `Authorization: Bearer <token>` on every `/v1/*` request.
- **`user_id` and `X-User-Id` no longer identify the caller.** In jwt mode they are ignored: identity comes from the token's `(iss, sub)`. Remove them from clients. They still work in `APP_AUTH_MODE=none`, for local development only.
- **Existing threads aren't carried over.** Ownership is now an HMAC of the verified identity, so threads created under 0.3.x return `404` in jwt mode and expire through retention. `OPERATIONS.md#upgrade-from-v03-identity-to-jwt-ownership` has the rollout.
- **New error responses:** `401 authentication_error`, `403 authorization_error`, `503 authentication_unavailable`, `429 quota_exceeded` (per-user token budget) and `429 too_many_concurrent_runs` (per-user run cap). Both `429`s carry `Retry-After`.
- **Rate limits** key on the verified principal instead of the client IP; failed authentication is still limited per IP.
- **Responses** to `/v1/*` are `Cache-Control: no-store`, and `/docs`, `/redoc` and `/openapi.json` are hidden in staging and production unless `APP_EXPOSE_API_DOCS=true`.
- **Postgres:** re-run `make db-setup` to create the index behind `/v1/me/*`.

## Request Limits

The `/v1/agent/invoke` and `/v1/agent/stream` endpoints enforce, before model execution:

- request body size, via `APP_MAX_REQUEST_BODY_BYTES` (default 65536 bytes; rejected with `413`)
- message length, via `APP_MAX_PROMPT_CHARS` (default 12000 characters; rejected with `400`)
- `knowledge_base_ids`, when given, must be 1 to 10 UUIDs (`422` otherwise)
- `thread_id` must be a UUID (and, in `APP_AUTH_MODE=none` only, `user_id` is at most 128 chars)
- unknown request fields and malformed JSON (rejected with `422`)
- empty, whitespace-only, or control-character-containing messages (rejected with `400`)

Error responses return a stable `{"detail": "<error_code>"}` shape and never include internal validation details.

LangGraph local server:

```bash
make run
```

## Reliability Configuration

All reliability settings are `APP_`-prefixed environment variables read once in `config/settings.py::Settings` (see `.env.example` for the full annotated list). Defaults, in the order a request passes through them:

| Setting | Env var | Default | Behavior when exceeded |
| --- | --- | --- | --- |
| Rate limit | `APP_RATE_LIMIT_ENABLED`, `APP_RATE_LIMIT_REQUESTS_PER_WINDOW`, `APP_RATE_LIMIT_WINDOW_SECONDS`, `APP_RATE_LIMIT_BURST` | enabled, 60/60s, burst 20 | `429` with `Retry-After` header |
| Request body size | `APP_MAX_REQUEST_BODY_BYTES` | 65536 bytes | `413` |
| Prompt length | `APP_MAX_PROMPT_CHARS` | 12000 chars | `400 validation_error` |
| Provider request timeout | `APP_REQUEST_TIMEOUT_SECONDS` | 60s | `504 provider_timeout_error` |
| Tool call timeout | `APP_TOOL_TIMEOUT_SECONDS` | 20s | `502 tool_execution_error` (never user-visible detail) |
| Provider retries | `APP_PROVIDER_MAX_RETRIES` | 2 (3 attempts total) | exponential backoff + jitter, then the original provider error propagates |
| Agent loop iterations (model calls) | `APP_MAX_AGENT_ITERATIONS` | 8 | `422 agent_step_limit_exceeded` |
| Whole-run budget | `APP_RUN_TIMEOUT_SECONDS` | 120s | `504 run_timeout`, or a stream `error` event with `run_timeout` |
| Concurrent streams | `APP_MAX_CONCURRENT_STREAMS` | 100 per process | `503 too_many_streams` |
| Model history budget | `APP_MAX_HISTORY_TOKENS` | 8000 tokens | the oldest turns are left out of the model input |
| Stored history | `APP_MAX_THREAD_MESSAGES` | 200 messages | the oldest whole turns are evicted |
| Thread retention | `APP_THREAD_RETENTION_DAYS` | 30 days | `make prune-threads` deletes inactive threads |

See `ARCHITECTURE.md`'s Failure Handling and Rate Limiting sections for the full mechanics, and `OPERATIONS.md` for production configuration guidance.

## Quality Gates

```bash
make format
make lint
make typecheck
make test
make security
```

`make test` never makes live network calls — it only runs `tests/unit`, `tests/graph`, `tests/security`, `tests/resilience`, and the deterministic subset of `tests/evals`. Pytest deselects the `integration` and `eval` markers unless you select them with `-m`, and every other test runs with provider keys blanked, even if `.env` holds one. Tests that call a real model provider live in `tests/integration` (`make test-integration`) and the credentialed subset of `tests/evals` (`make eval`). They use `APP_DEFAULT_MODEL` and its provider key from the shell or `.env`, and are skipped when that key isn't set. See `EVALUATION.md` for the evaluation dataset and live agent-quality checks.

Live smoke test against the configured model (Unix). With the key and model in `.env`, the `export` lines aren't needed:

```bash
export OPENAI_API_KEY=your-key  # or NVIDIA_API_KEY plus APP_DEFAULT_MODEL=nvidia:<model-id>
uv run pytest tests/integration/test_live_openai_smoke.py -m integration -q
```

Live smoke test (PowerShell):

```powershell
$env:OPENAI_API_KEY = "your-key"  # or NVIDIA_API_KEY plus APP_DEFAULT_MODEL
uv run pytest tests/integration/test_live_openai_smoke.py -m integration -q
```

## Troubleshooting

- **No `OPENAI_API_KEY` locally**: expected. `development`/`test` fall back to a fake local chat model (`create_chat_model` in `models/factory.py`); health checks and `make test` still pass. Only live calls (`make test-integration`, `make eval` with a key, or `make api` without a key against a real request) need one.
- **Settings fail to construct with a provider-key error**: `APP_ENV=staging` or `production` require the selected provider's key (`OPENAI_API_KEY`/`APP_OPENAI_API_KEY`, `NVIDIA_API_KEY`/`APP_NVIDIA_API_KEY` for `nvidia:` models, or `ANTHROPIC_API_KEY`/`APP_ANTHROPIC_API_KEY` for `anthropic:` models) to be set — this is `Settings.require_provider_key_outside_tests` failing fast on purpose.
- **Unexpectedly hitting `429 rate_limited` while testing locally**: the default limiter allows a burst of 20 and 60/min thereafter per client IP; set `APP_RATE_LIMIT_ENABLED=false` or raise the limits in `.env` for local load testing.
- **`mypy`/`ruff` failures on a fresh clone**: run `uv sync` first so the dev dependency group (ruff, mypy, bandit) is installed; `make format lint typecheck` assume `uv run` resolves against the synced `.venv`.
- **A test hangs instead of failing**: check whether it's unintentionally exercising the real `ChatOpenAI` client (a credential is set in the shell/`.env` where a test expected the fake model) — `APP_REQUEST_TIMEOUT_SECONDS`/`APP_TOOL_TIMEOUT_SECONDS` only bound the agent's own calls, not an unrelated hang in test setup.

## Documentation

- [Product Documentation Suite (ISO/IEC/IEEE 26514 & Diátaxis)](docs/product_documentation/README.md)
- [ARCHITECTURE.md](ARCHITECTURE.md)
- [DEVELOPMENT.md](DEVELOPMENT.md)
- [OPERATIONS.md](OPERATIONS.md)
- [SECURITY.md](SECURITY.md), and [security testing](docs/security/README.md): what runs, when, and the results
- [EVALUATION.md](EVALUATION.md)
- [AGENTS.md](AGENTS.md)
- [Architecture decisions](docs/decisions/), including [ADR 0005: conversation state and streaming](docs/decisions/0005-conversation-state-and-streaming.md)

## Deployment

The repository includes `langgraph.json` for LangGraph Agent Server/LangSmith deployment and a Dockerfile for self-hosted HTTP deployment. Production deployments must provide secrets through environment-specific secret management, not source control.

- **Self-hosted (FastAPI):** set `APP_CHECKPOINTER=postgres` with `APP_POSTGRES_DSN`, and run `make db-setup` once per schema version. Staging and production default to stateless (`none`) unless configured.
- **Agent Server:** the exported graph has no checkpointer of its own. Agent Server provides persistence, threads and streaming through its own API, and the `/v1/threads/*` endpoints and `APP_CHECKPOINTER` don't apply there. See `OPERATIONS.md`.

## License

This project is licensed under the Apache License 2.0 - see the [LICENSE](LICENSE) and [NOTICE](NOTICE) files for details.
