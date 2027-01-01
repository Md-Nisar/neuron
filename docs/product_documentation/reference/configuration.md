# Reference: Application Configuration Dictionary

> **Document ID:** DOC-REF-003  
> **Diátaxis Mode:** Reference (Information-Oriented)  
> **Standard Alignment:** Structured in alignment with ISO/IEC/IEEE 26514:2022 §7.3 (Reference Information) and Diátaxis (Reference)  
> **Scope:** All environment variables read by `src/neuron_agent/config/settings.py`  
> **Code Traceability:** `src/neuron_agent/config/settings.py`, `.env.example`

All configuration parameters are read from environment variables (or `.env` in development) with the `APP_` prefix, using Pydantic Settings.

---

## 1. Core Service & Network Settings

| Environment Variable | Type | Default | Staging/Prod Requirement | Description |
| :--- | :--- | :--- | :--- | :--- |
| `APP_ENV` | `development` \| `staging` \| `production` \| `test` | `development` | **Required** | Operational environment tier. Staging and production enforce strict security checks. |
| `APP_HOST` | string (IP or hostname) | `127.0.0.1` | Optional | HTTP listen bind address. Public binds (`0.0.0.0`) are rejected in dev unless `APP_ALLOW_UNAUTHENTICATED_PUBLIC_BIND=true`. |
| `PORT` / `APP_PORT` | integer (1–65535) | `8000` | Optional | HTTP listen port. `PORT` (set by Render/Heroku) takes precedence over `APP_PORT`. |
| `APP_NAME` | string | `neuron-agent` | Optional | Service identifier used in logs and default OTel service name. |
| `APP_LOG_LEVEL` | `DEBUG` \| `INFO` \| `WARNING` \| `ERROR` | `INFO` | Optional | Root logging level for structlog JSON output. |
| `APP_ALLOWED_HOSTS` | JSON list of strings | `[]` | Recommended in Prod | Allowed HTTP `Host` headers. Empty list disables header check. |
| `APP_CORS_ALLOWED_ORIGINS` | JSON list of strings | `[]` | Required for Web | Allowed origins for browser CORS (exact match, including scheme and port). |
| `APP_HSTS_MAX_AGE_SECONDS` | integer ($\ge 0$) | `0` | **Required > 0 in Prod** | Strict-Transport-Security `max-age` seconds. Must be positive in production. |
| `APP_EXPOSE_API_DOCS` | boolean | `false` | **Must be `false` in Prod** | When `true`, exposes `/docs` (Swagger) and `/redoc`. Rejected at startup if enabled in production. |

---

## 2. Model & Provider Settings

| Environment Variable | Type | Default | Staging/Prod Requirement | Description |
| :--- | :--- | :--- | :--- | :--- |
| `APP_DEFAULT_MODEL` | string | `openai:gpt-5.4-mini` | **Required** | Model identifier in `provider:model-name` format. Supported providers: `openai`, `nvidia`, `anthropic`. |
| `APP_FALLBACK_MODELS` | JSON list of strings | `[]` | Optional (max 3) | Ordered list of backup models tried when the primary model fails retries. A failed primary is skipped for 60 s. Requires `APP_REQUEST_TIMEOUT_SECONDS` x (`APP_PROVIDER_MAX_RETRIES` + 1) under `APP_RUN_TIMEOUT_SECONDS`. |
| `OPENAI_API_KEY` / `APP_OPENAI_API_KEY` | Secret string | `None` | Required for `openai` | API key for OpenAI model calls. |
| `NVIDIA_API_KEY` / `APP_NVIDIA_API_KEY` | Secret string | `None` | Required for `nvidia` | API key for NVIDIA API Catalog model calls. |
| `ANTHROPIC_API_KEY` / `APP_ANTHROPIC_API_KEY` | Secret string | `None` | Required for `anthropic` | API key for Anthropic model calls. |
| `APP_OPENAI_COMPATIBLE_BASE_URL` | URL | `None` | Required for `openai_compatible` | `/v1` base URL of a self-hosted OpenAI-compatible server (vLLM, SGLang). http(s), no credentials, query or fragment; https in production, and in staging when a key is set. A private address is allowed. |
| `APP_OPENAI_COMPATIBLE_API_KEY` | Secret string | `None` | Optional | Key for that server. Without one, no key is sent (never `OPENAI_API_KEY`). |
| `APP_REQUEST_TIMEOUT_SECONDS` | integer (1–300) | `60` | Optional | Timeout per individual HTTP request to model provider. |
| `APP_PROVIDER_MAX_RETRIES` | integer (0–5) | `2` | Optional | Max retry attempts for transient provider errors (connection, timeout, rate limit). |
| `APP_PROVIDER_MAX_REQUESTS_PER_MINUTE` | integer (1–100000) | unset | Optional | Model calls per minute this process may make, retries included. Calls above the rate wait for a slot instead of failing with the provider's `429`. Set it a little under the provider's limit; each replica counts its own calls. |
| `APP_MAX_OUTPUT_TOKENS` | integer (1–16384) | `4000` | Optional | Max token completion budget passed to model provider. A reasoning model's thinking counts towards it. |
| `APP_MAX_PROMPT_CHARS` | integer (100–200000) | `12000` | Optional | Maximum allowed character length for incoming user prompt. |
| `APP_MAX_AGENT_ITERATIONS` | integer (1–25) | `8` | Optional | Maximum model invocation steps allowed in a single turn before step-limit error. |
| `APP_RUN_TIMEOUT_SECONDS` | integer (1–900) | `120` | Optional | Total deadline for an entire agent run across all retries, model calls, and tools. |

---

## 3. Security & Authentication Settings

| Environment Variable | Type | Default | Staging/Prod Requirement | Description |
| :--- | :--- | :--- | :--- | :--- |
| `APP_AUTH_MODE` | `none` \| `jwt` | `none` | **Must be `jwt` in Prod** | Authentication mode. `none` is strictly forbidden outside development/test. |
| `APP_AUTH_ISSUER` | string (URL) | `None` | Required in JWT mode | Expected `iss` claim in caller's JWT token. |
| `APP_AUTH_ISSUER_ID` | string (alphanumeric) | `default` | Optional | Short identifier used in audit log records to mask the full IdP URL. |
| `APP_AUTH_AUDIENCE` | string | `None` | Required in JWT mode | Expected `aud` claim in caller's JWT token. |
| `APP_AUTH_JWKS_URL` | string (HTTPS URL) | `None` | Required in JWT mode | Public JWKS endpoint URL for fetching signing keys. |
| `APP_AUTH_ALGORITHMS` | JSON list of strings | `["RS256", "ES256"]` | Optional | Allowed JWT signature verification algorithms. |
| `APP_IDENTITY_HASH_KEY` | Secret string ($\ge 32$ chars) | `None` | **Required in Prod** | Secret key for computing HMAC-SHA256 owner pseudonym identifiers. |
| `APP_AUTH_REQUIRE_TYP` | boolean | `false` | **Required `true` in Prod** | When `true`, requires explicit `typ: at+jwt` RFC 9068 header in token. Enforced in production. |
| `APP_AUTH_ROLES_CLAIM` | string \| `None` | `roles` | Optional | Token claim name containing verified user roles (RAG-09.02). Used for role-based knowledge sharing. |
| `APP_AUTH_EMPLOYEE_ID_CLAIM` | string \| `None` | `None` | Optional | Token claim with the person's own record ID, such as an employee ID. The Data Gateway uses it to answer "my" questions. It grants no access. |
| `APP_AUTH_ROLE_PERMISSIONS` | JSON map of string to list | `{}` | Optional | Maps IdP realm/client roles to Neuron's internal scopes. |
| `APP_AUTH_AUDIT_SUCCESS_ENABLED` | boolean | `false` | Optional | When `true`, emits audit log events for successful authentications. |

---

## 4. Rate Limiting, Concurrency & Budgets

| Environment Variable | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `APP_LIMITS_BACKEND` | `auto` \| `memory` \| `postgres` | `auto` | Backend for rate limits and run leases. Must be `postgres` in production multi-instance. |
| `APP_RATE_LIMIT_ENABLED` | boolean | `true` | Enables token-bucket rate limiting on `/v1/*` endpoints. |
| `APP_RATE_LIMIT_REQUESTS_PER_WINDOW` | integer ($\ge 1$) | `60` | Sustained request rate per window. |
| `APP_RATE_LIMIT_WINDOW_SECONDS` | integer ($\ge 1$) | `60` | Duration of rate limiting window in seconds. |
| `APP_RATE_LIMIT_BURST` | integer ($\ge 1$) | `20` | Maximum token bucket burst capacity. |
| `APP_MAX_CONCURRENT_STREAMS` | integer ($\ge 1$) | `100` | Per-process concurrent SSE stream cap before returning `503 too_many_streams`. |
| `APP_MAX_CONCURRENT_RUNS_PER_USER` | integer ($\ge 1$) | `2` | Maximum concurrent active runs per owner before returning `429 too_many_concurrent_runs`. |
| `APP_USER_TOKEN_BUDGET` | integer ($\ge 1$) | `100000` | Rolling provider token allowance per user within budget window. |
| `APP_USER_TOKEN_BUDGET_WINDOW_SECONDS`| integer ($\ge 1$) | `3600` | Duration of the token budget windows, a user's and a company's (default 1 hour). |
| `APP_WORKSPACES_ENABLED` | boolean | `false` | Company workspaces (ADR 0023). Refused at start-up unless `APP_CHECKPOINTER=postgres`, `APP_AUTH_MODE=jwt` and `APP_CHECKPOINTER_SETUP_ON_STARTUP=false`; the database user must be the least-privilege `APP_POSTGRES_APP_ROLE`, in every environment. |
| `APP_WORKSPACE_DATA_SOURCES_ENABLED` | boolean | `false` | Each company's or person's own database (ADR 0024), being built. Refused at start-up without `APP_DATA_GATEWAY_URL` and `APP_AUTH_MODE=jwt`. |
| `APP_WORKSPACE_TOKEN_BUDGET` | integer ($\ge 1$) | `1000000` | Rolling token allowance of each company (ADR 0023), beside each member's own; the stricter refuses. |
| `APP_WORKSPACE_MAX_CONCURRENT_RUNS` | integer ($\ge 1$) | `20` | Active runs of each company before returning `429 workspace_too_many_concurrent_runs`. |
| `APP_WORKSPACE_MAX_BYTES` | integer ($\ge 1024$) | `10000000000` | Stored file bytes in each company's knowledge bases (10 GB). |
| `APP_WORKSPACE_MAX_DOCUMENTS` | integer ($\ge 1$) | `10000` | Documents in each company's knowledge bases. |

---

## 5. Persistence & PostgreSQL Settings

| Environment Variable | Type | Default | Staging/Prod Requirement | Description |
| :--- | :--- | :--- | :--- | :--- |
| `APP_CHECKPOINTER` | `auto` \| `memory` \| `postgres` \| `none` | `auto` | **Must be `postgres` in Prod** | Checkpointer backend. `auto` resolves to `memory` in dev. |
| `APP_POSTGRES_DSN` | Secret string | `None` | Required if postgres | Connection string for `neuron_app` runtime role (pooled). |
| `APP_POSTGRES_MIGRATION_DSN` | Secret string | `None` | Required for setup | Connection string for `neuron_migrator` role (direct/non-pooled). |
| `APP_POSTGRES_WORKER_DSN` | Secret string | `None` | Required for worker | Connection string for `neuron_worker` role. |
| `APP_POSTGRES_APP_ROLE` | string | `neuron_app` | Optional | Name of runtime application role granted DML rights. |
| `APP_POSTGRES_WORKER_ROLE` | string | `neuron_worker` | Optional | Name of ingestion worker role granted knowledge rights. |
| `APP_POSTGRES_POOL_MAX_SIZE` | integer (1–100) | `10` | Optional | Max connections in the async psycopg pool per process. |
| `APP_POSTGRES_POOL_TIMEOUT_SECONDS` | integer (1–120) | `10` | Optional | Max seconds to wait for an available pool connection. |
| `APP_THREAD_RETENTION_DAYS` | integer (1–3650) | `30` | Optional | Inactive thread age before deletion by `prune-threads`. |
| `APP_MAX_HISTORY_TOKENS` | integer (256–200000) | `8000` | Optional | Message history window budget sent to the LLM. |
| `APP_MAX_THREAD_MESSAGES` | integer (2–10000) | `200` | Optional | Maximum message turns persisted per thread before older turns are evicted. |

> [!IMPORTANT]
> **Persistence Validation Rules:**
> - In `APP_ENV=production`, `APP_POSTGRES_DSN` and `APP_POSTGRES_MIGRATION_DSN` must use different database users. Reusing the same role fails startup validation.
> - When `APP_KNOWLEDGE_ENABLED=true`, `APP_CHECKPOINTER=postgres` is mandatory (in-memory or none is rejected).

---

## 6. Knowledge Engine (RAG) Settings

| Environment Variable | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `APP_KNOWLEDGE_ENABLED` | boolean | `false` | Enables knowledge bases, document ingestion, and RAG tools. |
| `APP_KNOWLEDGE_SHARING_ROLES` | JSON list of strings | `[]` | Token roles that knowledge bases may be shared with. A role not listed gives no access. Empty turns sharing by role off; sharing with a whole company (ADR 0023) does not need it. |
| `APP_KNOWLEDGE_EMBEDDING_PROVIDER` | `nvidia` \| `openai_compatible` \| `fake` | `nvidia` | Embedding model provider. |
| `APP_KNOWLEDGE_EMBEDDING_MODEL` | string | `nvidia/nemotron-3.5-embed-1b` | Model identifier for generating embeddings. |
| `APP_KNOWLEDGE_EMBEDDING_DIMENSIONS` | integer (1–4000) | `1024` | Vector dimension size indexed in pgvector `halfvec`. |
| `APP_KNOWLEDGE_EMBEDDING_BATCH_SIZE` | integer (1–256) \| `None` | `None` | Texts per embedding request. Unset defaults to `1` for `nvidia` (due to NVIDIA catalog 500 error on batches >1) and `32` otherwise. |
| `APP_KNOWLEDGE_EMBEDDING_TIMEOUT_SECONDS` | integer (1–300) | `30` | Per-request timeout for embedding generation. |
| `APP_KNOWLEDGE_EMBEDDING_MAX_RETRIES` | integer (0–8) | `3` | Max retries for transient embedding API failures. |
| `APP_KNOWLEDGE_EMBEDDING_CONCURRENCY` | integer (1–16) | `1` | Embedding requests one ingestion or re-index job keeps in flight. Raise it only as far as the provider's rate limit allows. |
| `APP_KNOWLEDGE_SEARCH_MODE` | `hybrid` \| `dense` \| `fts` | `hybrid` | Search candidate retrieval mode. |
| `APP_KNOWLEDGE_SEARCH_MIN_SIMILARITY`| float (-1.0–1.0) | `0.0` | Minimum vector similarity threshold for returned passages. |
| `APP_KNOWLEDGE_RERANKER` | `none` \| `nvidia` \| `None` | `None` | Cross-encoder reranker. Unset defaults to `nvidia` when embedding provider is `nvidia` and `NVIDIA_API_KEY` is set; otherwise `none`. |
| `APP_KNOWLEDGE_RERANKER_MODEL` | string | `nvidia/nemotron-3.5-rerank-8b` | Reranker model identifier in `provider/model` format. |
| `APP_KNOWLEDGE_RERANKER_TIMEOUT_SECONDS` | float (0.5–30.0) | `6.0` | Timeout per rerank request before falling back to RRF candidate order. |
| `APP_KNOWLEDGE_REINDEX_EMBEDDING_PROVIDER` | `nvidia` \| `openai_compatible` \| `fake` \| `None` | `None` | Target provider when migrating index profiles (RAG-09.04). Requires `_MODEL` and `_DIMENSIONS`. |
| `APP_KNOWLEDGE_REINDEX_EMBEDDING_MODEL` | string \| `None` | `None` | Target embedding model identifier for re-indexing. |
| `APP_KNOWLEDGE_REINDEX_EMBEDDING_DIMENSIONS` | integer (1–4000) \| `None` | `None` | Target vector dimensions for re-indexing. |
| `APP_KNOWLEDGE_REINDEX_EMBEDDING_BASE_URL` | string (URL) \| `None` | `None` | Target embedding provider base URL. Must be `https` in production. |
| `APP_KNOWLEDGE_REINDEX_EMBEDDING_API_KEY` | Secret string \| `None` | `None` | Target embedding provider API key. |
| `APP_KNOWLEDGE_REINDEX_EMBEDDING_LOCALITY` | `hosted` \| `self_hosted` | `hosted` | Locality of target model. Refused if any live base is `self_hosted` only. |
| `APP_KNOWLEDGE_PROCESSING_POLICY` | `allow_hosted` \| `self_hosted_only` | `allow_hosted` | Global egress policy. `self_hosted_only` forbids hosted embedding or reranking in staging/production. |
| `APP_KNOWLEDGE_PARSER_URL` | string (URL) | `None` | Endpoint of `docling-serve` container on internal network. Must be `https` in production. |
| `APP_KNOWLEDGE_PARSER_TIMEOUT_SECONDS` | integer (10–7200) | `900` | Total parsing deadline per file sent to `docling-serve`, both passes included when a PDF is parsed again with OCR. |
| `APP_KNOWLEDGE_PARSER_OCR` | `if_needed` \| `always` | `if_needed` | OCR for PDFs. `if_needed` parses without OCR (about twice as fast) and again with it when over a tenth of the pages have no text, as in a scan. `always` OCRs every PDF, which also reads text inside figures. |
| `APP_KNOWLEDGE_PARSE_MAX_BYTES` | integer | `50000000` | Maximum uploaded document file size (50 MB). |
| `APP_KNOWLEDGE_PARSE_MAX_PAGES` | integer | `2000` | Maximum page count parsed from a single document. |
| `APP_KNOWLEDGE_PARSE_MAX_PAGE_CHARS` | integer | `50000` | Maximum extracted characters allowed per page. A spreadsheet sheet is not a page: only the limit for the whole document (pages times this) applies. |
| `APP_KNOWLEDGE_BLOB_BACKEND` | `local` \| `s3` | `local` | Storage backend for original uploaded files. |
| `APP_KNOWLEDGE_BLOB_ROOT` | string | `var/knowledge-blobs` | Directory path when blob backend is `local`. |
| `APP_KNOWLEDGE_BLOB_BUCKET` | string | `None` | S3 bucket name when blob backend is `s3`. |
| `APP_WORKER_CONCURRENCY` | integer (1–32) | `2` | Number of concurrent ingestion tasks executed by worker. |

---

## 7. OpenTelemetry & Observability Settings

| Environment Variable | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `APP_OTEL_ENABLED` | boolean | `false` | Enables OpenTelemetry tracing and metric instrumentation. |
| `APP_OTEL_SERVICE_NAME` | string | `None` | Service name resource attribute (defaults to `APP_NAME`). |
| `APP_OTEL_EXPORTER_OTLP_ENDPOINT` | string (URL) | `http://localhost:4318` | Base URL of OTLP/HTTP collector. |
| `APP_OTEL_TRACES_SAMPLE_RATIO` | float (0.0–1.0) | `1.0` | Head sampling probability ratio for new traces. |
| `APP_ENABLE_LANGSMITH` | boolean | `false` | Enables LangSmith agent execution tracing. |
| `LANGSMITH_API_KEY` | Secret string | `None` | API key for LangSmith tracing platform. |
| `APP_LANGSMITH_CONTENT_APPROVED` | boolean | `false` | When `false`, redacts all prompt and answer text from LangSmith traces. |
