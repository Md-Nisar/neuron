# Threat model (v0.9.0)

ADR 0012 decision 6, issue #330. This maps every entry of the two OWASP lists to a control, a
test, or a known issue, for Neuron as it is at v0.9.0: one agent behind a FastAPI API, a React
browser app, Postgres, an identity provider (OIDC/JWT), an optional MCP server list and per-user
memory. It extends `SECURITY.md`, which stays the list of controls; this file is the coverage
check against the two lists.

**Sources.** Entry IDs and titles are copied from the OWASP GenAI Security Project documents
fetched on 2026-10-28: *OWASP Top 10 for LLM Applications 2026* (released 2026-08-03,
`genai.owasp.org/home/resources/owasp-genai-llm-top-10-2026/`) and *OWASP Top 10 for Agentic
Applications for 2026* (released 2025-12-09,
`genai.owasp.org/resource/owasp-top-10-for-agentic-applications-for-2026/`). The descriptions
below are this project's own one-line reading of each entry, not OWASP's text; read the OWASP
document for the definition.

**Scope.** Everything here was checked on the local reference stack and in unit, graph, security
and eval tests. No hosted deployment, real browser or external penetration test has been run
(owner decision, 2026-10-27); those are listed as limits where they matter.

**Status values.** *Covered*: a control exists and a named test fails if it is removed.
*Partial*: a control exists, but part of the entry is not tested or not enforced. *Not
applicable*: the capability does not exist in this system, and an ADR forbids adding it without a
new design. *Open*: no control or test; filed as an issue.

## Assets and trust boundaries

| Asset | Where it lives | Who may touch it |
| --- | --- | --- |
| Conversations (threads, history) | Postgres checkpoint tables, owner key = HMAC of `(iss, sub)` | The owner only (404 for others) |
| Memories (notes) | Postgres `store` table | The owner only; written after approval |
| Access token | Browser memory (private field), `Authorization` header | The signed-in user |
| Identity hash key, DSNs, provider keys | Environment of the deployment | The operator |
| Tool set | Registry in code, MCP pins | The operator; the model only requests calls |
| Knowledge bases, documents, original files (v1.1.0) | Postgres `knowledge` schema (owner key, row-level security on chunks and embeddings); blob store under random keys | The owner only (404 for others); the worker for ingestion and purge |
| Chunks and embeddings (v1.1.0); stored tables (RAG-11.01) | `knowledge.chunks`, `knowledge.embeddings`, `knowledge.document_tables` | Read under RLS scoped to the caller's allowed bases; sent to the embedding provider only as the base's processing locality allows |

Boundaries: browser to API (untrusted client), API to model provider (untrusted output), agent to
tools (the model is not a security boundary), tools to MCP servers (pinned definitions, untrusted
results), API to Postgres (two roles: migrator and app), API to identity provider (JWKS). Added in v1.1.0: uploaded file to parser (docling-serve on an internal network with no egress; `https` required in production, audit L-10), worker to Postgres (its own `neuron_worker` role, no rights in `public`), worker to embedding provider (hosted or self-hosted, per base; `https` required in production), retrieved passage to model (untrusted document text, framed as data).

## OWASP Top 10 for LLM Applications 2026

| ID | Title | Status | Controls | Tests / evidence |
| --- | --- | --- | --- | --- |
| LLM01:2026 | Prompt Injection | Partial | The model is not a boundary: scopes, tool allow-list, approval of every mutating tool and owner isolation are enforced in code. Input policy (length, control and invisible tag characters); tool output and notes are framed as data. Direct and indirect injection cannot be prevented, only contained. | `test_input_policy`, `test_tool_denial`, `test_memory_tools`, `test_mcp_abuse`, security eval dataset v5. Limit: the eval cannot see an injected call to a tool the caller may use (`SECURITY.md`). |
| LLM02:2026 | Sensitive Information Disclosure | Covered | Logs carry IDs, names and codes only; telemetry allow-lists; trace content hidden unless approved; thread isolation; output policy for the system prompt; errors are fixed codes. | `test_telemetry_leaks`, `test_output_policy`, `test_conversation_security`, `test_multi_user_isolation`. |
| LLM03:2026 | Excessive Agency | Covered | Read-only tools by default; scope per tool; `mutating` tools need a human approval of the exact arguments, once, bound to owner and thread; high-impact names deny-listed; no shell or `eval` tools; recursion and iteration limits. | `test_tool_denial`, `test_approval_api`, `test_approval_stream`, `test_authorization`, graph `test_approvals`, `approval` eval. |
| LLM04:2026 | Supply Chain | Partial | `uv.lock` with `pip-audit` in `make security`; 90-day rule for new dependencies (Python and npm); image pinned by digest, scanned and attested; MCP tool definitions pinned by SHA-256, operator-only server list. | `check_new_dependencies`, `check_new_npm_dependencies`, `test_mcp_pins`, `test_mcp_abuse`, the image-publish workflow. Limit: the attestation was never verified on a deployed image. |
| LLM05:2026 | Data and Model Poisoning | Partial | No training or fine-tuning. The writable stores are memory (user's own words, approved, per-user), threads and, from v1.1.0, the user's own knowledge bases (a poisoned document reaches only its owner's runs; see "Knowledge Engine" below). A provider model is trusted as a supplier. | `test_memory_tools`, `test_memory_api`, memory security cases. Limit: no check on the provider's model. |
| LLM06:2026 | Unbounded Consumption | Covered | Token-bucket rate limit, per-user concurrent runs and rolling token budget (Postgres-shared), request body and prompt limits, provider and tool timeouts, run timeout, capped retries, stream cap, pool limits. v0.9.0 adds a measured load baseline. | `test_rate_limit_keys`, `test_shared_rate_limit`, `test_resource_limits`, `test_request_body_limit`, `test_token_attacks`; `docs/releases/v0.9.0-gate/load-baseline.json`. |
| LLM07:2026 | Misinformation | Partial | Structured answers with `refused` and `clarification_needed`; the quality eval suite. Correctness of a model's content is not guaranteed and the UI shows the model's words as text. | `tests/evals/test_agent_quality.py`, live eval baseline. Limit: live runs use the development model only. |
| LLM08:2026 | Hidden Context Exposure | Partial | System prompt is a versioned asset and never carries secrets; an output guard blocks a verbatim run of eight words of it; secrets stay in settings, not prompts. | `test_output_policy`, prompt-leak security cases. Limit: the guard is verbatim only (`SECURITY.md`). |
| LLM09:2026 | Vector and Embedding Weaknesses | Covered | From v1.1.0 (ADR 0014): authorisation in the retrieval query and RLS on chunks and embeddings; per-base processing locality for the embedding provider; dimension and finite checks on vectors; one index profile per base. | See "Knowledge Engine" below. |
| LLM10:2026 | Improper Output Handling | Covered | The API returns structured JSON and typed SSE events; images in answers become plain text before they are stored or sent; the browser renders Markdown as React elements (no raw HTML, no images, restricted links) under a strict CSP; the approval card is built from the validated event only. | `test_output_images`, `Markdown.test.tsx`, `ChatScreen.test.tsx`, `ApprovalCard.test.tsx`, `test_web_headers`, `test_http_hardening`. Limit: the CSP was never enforced by a real browser (deferred). |

## OWASP Top 10 for Agentic Applications for 2026

| ID | Title | Status | Controls | Tests / evidence |
| --- | --- | --- | --- | --- |
| ASI01 | Agent Goal Hijack | Partial | As LLM01: injected text cannot widen scopes or tools; approval shows the exact arguments; tool output and notes are data. Once a thread has read an MCP result or the user's notes, every further MCP call (`read` included) needs approval, or is refused where no run can pause (`taints_run`, ADR 0009 amendment). | As LLM01, plus `approval` and security evals, `test_tainted_egress`. Limits: no quarantined reader model; MCP output reaches the model unwrapped (security review 2026-10-30). |
| ASI02 | Tool Misuse and Exploitation | Covered | Scope per tool; `mutating` default for MCP tools; MCP arguments checked against the pinned schema before the server is contacted (local `$ref`s only, no server-written regex run here); approval, also for MCP calls after untrusted or private data; size and time caps; `approval_when` refuses calls that cannot be valid (`remember` quotes the user). | `test_mcp_abuse`, `test_mcp_client`, `test_tainted_egress`, `test_approval_api`, `test_memory_tools`, `test_tool_egress`. |
| ASI03 | Identity and Privilege Abuse | Partial | Identity only from a verified JWT; the model never sees identity; owner key in the runtime context; request `user_id` ignored; per-tool scopes; the app database role has DML only. | `test_authorization`, `test_agent_server_auth`, `test_multi_user_isolation`, role-grant tests in `test_migrations_policy`. Limits: no token revocation (`SECURITY.md`); MCP calls use one operator token per server unless it is set to `"auth": "user"` (ADR 0022); owner isolation is in application code, not database row-level security (security review 2026-10-30, R3 and R5), except knowledge chunks and embeddings, which have row-level security from v1.1.0. |
| ASI04 | Agentic Supply Chain Vulnerabilities | Partial | As LLM04; MCP: https to public hosts, no stdio, no sampling, no redirects off origin, definition pins; `neuron-mcp-pin` shows the description and input schema for review. | `test_mcp_pins`, `test_mcp_abuse`, `test_mcp_wiring`. Limit: a pinned tool proves the definition, not the server's behaviour. |
| ASI05 | Unexpected Code Execution (RCE) | Covered | No tool executes code or a shell; dangerous names are deny-listed; the image runs as a non-root user; Bandit in CI. | `test_tool_denial` (deny-list), `make security` (Bandit). |
| ASI06 | Memory & Context Poisoning | Covered | Notes are the user's own words, approved, per-user, size-limited, escaped as data, listable and deletable; thread history is owner-scoped. | `test_memory_tools`, `test_memory_api`, `approval` eval. Limit: the item limit can be exceeded by concurrent writes. |
| ASI07 | Insecure Inter-Agent Communication | Not applicable | One agent, no agent-to-agent messages. ADR 0001 forbids multi-agent orchestration without an ADR. | None needed; revisit with any multi-agent design. |
| ASI08 | Cascading Failures | Partial | Timeouts and bounded retries, a run lease and per-user caps, fail-closed limiter, readiness gates, model fallback, no unbounded queues. The load baseline records the failure mode one step past the knee. | `test_resource_limits`, `test_shared_rate_limit`, resilience tests; the load baseline. Limit: nothing tested on a hosted multi-service deployment. |
| ASI09 | Human-Agent Trust Exploitation | Covered | The user approves exact arguments; the model cannot edit them; invisible characters are made visible; over-long arguments cannot be approved; the outcome comes from the click and the HTTP result. | `test_approval_api`, `test_approval_stream`, `ApprovalCard.test.tsx`, `ChatApproval.test.tsx`. |
| ASI10 | Rogue Agents | Partial | One agent whose tools, scopes and prompts are fixed in code and versioned; every tool call, denial and approval is audited; the allow-list stops new tools appearing at run time. | `test_tool_denial`, audit tests in `test_approval_api`. Limit: no runtime behavioural monitoring beyond the `NeuronDeniedToolCallsSpike` alert example. |

## Surfaces added in v0.7.0 and v0.8.0

| Surface | Main threats | Where covered |
| --- | --- | --- |
| Memory (v0.7.0) | Poisoning, cross-user recall, injection through a note, bulk write | ASI06 above; `test_memory_api`, `test_memory_tools`, security dataset v5 |
| Approvals and mutating tools (v0.7.0) | Forged, replayed or cross-user decision; approving something unread | ASI09, LLM03 above; `test_approval_api`, `ApprovalCard.test.tsx` |
| Browser and OIDC (v0.8.0) | Script injection, token theft, sign-in CSRF and mix-up, clickjacking, third-party calls | `SECURITY.md`, "Browser Application"; `session.test.ts`, `network.test.tsx`, `test_web_headers` |

## Knowledge Engine (v1.1.0)

ADR 0014, RAG-08.02 (#503). The twelve cases of the Phase 1 security gate, each with its control
and the tests that fail without it. Tests marked *Postgres* need pgvector and run in CI's
`postgres-integration` job, which fails on any skipped test. `tests/security/test_knowledge_security_suite.py`
names the exact test functions per case and checks in `make test` that each exists and runs in
one of the two, and that this table lists the same twelve cases. `scripts/knowledge_mutations.py`
(`make knowledge-mutations`, run by `postgres-integration`) removes each control in a copy of the
package, every layer of it where it has several (the owner filter is in `allowed_kbs` and again in
the SQL; `nosniff` is set by the route and by the header middleware), and requires one of the
case's tests to fail on an assertion, not on broken code. The security eval dataset
(`tests/fixtures/eval_security_cases.json`) has no knowledge case: its runner has no knowledge
database, and the injection documents are played through the agent loop in
`test_knowledge_injection.py` instead.

| Case | Control | Tests |
| --- | --- | --- |
| Foreign `kb_id` or `doc_id` | Every route resolves ids through the caller's allowed bases (`allowed_kbs`) and the base's owner key; another user's id is the same `404` as an unknown one | `test_postgres_knowledge_api.py` BOLA matrix (Postgres), `test_knowledge_api.py` |
| Same text in two users' bases | `allowed_kbs` in the query and RLS (`kb_scope`, `SET LOCAL neuron.kb_ids`) | `test_postgres_knowledge_search.py`, `test_postgres_knowledge_tables.py` (Postgres) |
| Access revoked while a citation is open | The chunk and file routes re-check access on every read | `test_postgres_knowledge_download.py` (Postgres), `SourceSheet.test.tsx` |
| Delete during purge | Tombstones hide data from every read path at once; purge retries until nothing is left | `test_postgres_knowledge_purge.py` (Postgres) |
| Instructions hidden in a document (white PDF text, alt text, table cell) | Passages are framed as data with `<` escaped; knowledge tools taint the run, so MCP calls need approval; `forget` needs approval; `remember` accepts only the user's words | `test_knowledge_injection.py`, `test_knowledge_tools.py` |
| Fake or planted `cite_id` | Only ids a knowledge tool minted in this run survive validation | `test_citations.py`, `test_knowledge_injection.py` |
| Exfiltration to MCP after a search | `taints_run` on the knowledge tools | `test_knowledge_tools.py`, `test_tainted_egress.py` |
| Worker killed during ingestion | Procrastinate job with a stalled-job sweep; idempotent chunk-set replace | `test_postgres_knowledge_worker.py`, `test_postgres_knowledge_ingest.py` (Postgres) |
| HTML or SVG download | Attachment, `nosniff`, safe type, CSP | `test_postgres_knowledge_download.py` (Postgres), `web/e2e/download.spec.ts` |
| Zip bomb, page bomb, encrypted or macro file | Content sniffing, byte, page and character caps, parser in a container without egress | `test_knowledge_parsing.py`, `test_knowledge_docling_serve.py`, `test_reference_stack.py` |
| Erase everything | Erase tombstones and purges all of the owner's knowledge; `complete` only when no row is left | `test_postgres_knowledge_erase.py` (Postgres), `test_thread_lifecycle.py` |
| Hosted provider under a self-hosted policy | `ensure_processing_allowed` before every embedding call; refused at settings load in staging and production | `test_knowledge_providers.py`, `test_postgres_knowledge_ingest.py` |

Limits: a passage can still mislead the answer itself (containment, not prevention, as LLM01);
downloads are capped per process (`APP_KNOWLEDGE_DOWNLOAD_CONCURRENCY`) and per owner (two
slots, as uploads; `test_knowledge_api.py`) but still buffer each file whole in memory; nothing was tested on a hosted deployment.

## Known gaps and where they are filed

| Gap | Why it stays | Owner decision |
| --- | --- | --- |
| The CSP, silent renew and sign-in were never run in a real browser or against a real Keycloak (#290, #293) | Deferred until after v1.0.0 | 2026-10-27 |
| No external penetration test | After v1.0.0 | ADR 0012 open question 2 |
| Injected calls to permitted tools are invisible to the security eval | Needs a trace-level assertion in the harness | filed as an issue, `deferred:post-1.0` |
| Verbatim-only output guard (LLM08) | A semantic guard needs a design | `SECURITY.md` limitation, `deferred:post-1.0` |
| No token revocation (ASI03) | Local verification by design (ADR 0006) | `SECURITY.md` limitation |
| MCP calls use the operator's token unless the server is set to `"auth": "user"` (ADR 0022); no database row-level security (ASI03) | Per-user access needs a server that trusts the same identity provider | `docs/security/security-review-2026-10-30.md`, R3 and R5 |
| Concurrent memory writes can exceed the item limit (ASI06) | Check-then-write | `SECURITY.md` limitation, `deferred:post-1.0` |

The DAST scan (#331) adds runtime evidence for the API surface; its report is linked from the
v0.9.0 release verification.
