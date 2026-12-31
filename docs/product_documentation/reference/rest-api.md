# Reference: REST API Specification

> **Document ID:** DOC-REF-001  
> **Diátaxis Mode:** Reference (Information-Oriented)  
> **Standard Alignment:** Structured in alignment with ISO/IEC/IEEE 26514:2022 §7.3 (Reference Information) and Diátaxis (Reference)  
> **API Version:** v1 (`/v1/*`)  
> **Endpoint Count:** 45 distinct operations  
> **Base URL:** `http://127.0.0.1:8000` (Local) / `https://<domain>` (Production)  
> **Content-Type:** `application/json` (unless multipart specified)  
> **Code Traceability:** `src/neuron_agent/api/main.py`, `src/neuron_agent/schemas/`

---

## 1. Global HTTP Conventions

### 1.1 Authentication & Authorization
All endpoints under `/v1/*` require a Bearer token in the `Authorization` header when `APP_AUTH_MODE=jwt`:
```http
Authorization: Bearer <JWT_ACCESS_TOKEN>
```
To work in a company (ADR 0023), also send `X-Workspace-Id: <workspace ID>`; without it a request works in the caller's personal workspace. A company the caller is not an active member of, or an ID that is not one, returns `404 workspace_not_found`.

Missing or invalid tokens return `401 Unauthorized`. Insufficient scopes return `403 Forbidden`.

### 1.2 Correlation & Tracing Headers
Every response includes:
- `X-Correlation-ID`: Server-minted or client-supplied correlation UUID for distributed trace correlation.
- `Cache-Control: no-store`: Caching is disabled across all authenticated endpoints.

### 1.3 Error Response Format
All error responses adhere to a uniform, non-leaking JSON structure:
```json
{
  "detail": "<error_code>"
}
```
Client-visible error codes are listed in the [Error Catalogue](error-catalogue.md).

> [!NOTE]
> **Validation Error HTTP Status Codes:**
> - HTTP `422 Unprocessable Entity` with `{"detail": "validation_error"}` is returned for low-level Pydantic request schema validation failures (malformed JSON, wrong data types, missing required fields).
> - HTTP `400 Bad Request` with `{"detail": "validation_error"}` is returned for domain-level business validation violations (e.g. invalid UUID formats, illegal parameter combinations).

### 1.4 Rate Limiting & Retry Headers
Responses returning `429 Too Many Requests` or temporary capacity `503 Service Unavailable` include a standard `Retry-After: <seconds>` HTTP header:
- **Token Budget Exceeded (`429 quota_exceeded`):** Dynamic integer calculated from the remaining window seconds until sufficient token budget recovers.
- **Worker / Resource Concurrency Limits (`429 upload_busy`, `429 download_busy`, `429 concurrent_runs_exceeded`):** Fixed `Retry-After: 1`.
- **Knowledge Ingestion Concurrency (`429 ingestion_concurrency_exceeded`):** Fixed `Retry-After: 30`.
- **Server Shutdown in Progress (`503 shutting_down`):** Fixed `Retry-After: 1`.
- **Token Bucket Rate Limiter (`429 rate_limited`):** Dynamic integer specifying wait duration until the bucket allows next request.

### 1.5 CORS Policy & Methods
When cross-origin resource sharing is configured via `APP_CORS_ALLOWED_ORIGINS`:
- **Allowed HTTP Methods:** `GET, POST, PATCH, PUT, DELETE` (includes `PUT` for role grants replacement).
- **Allowed Headers:** `Authorization, Content-Type, Idempotency-Key, X-Correlation-ID, X-Workspace-Id`.
- **Exposed Headers:** `Retry-After, X-Correlation-ID`.
- **Max Age:** 600 seconds.

---

## 2. Health & System Endpoints

### 2.1 Liveness Probe
`GET /health/live`  
- **Authentication:** None.  
- **Description:** Verifies that the FastAPI process is responsive.  
- **Response:** `200 OK`
  ```json
  {"status": "ok"}
  ```

### 2.2 Readiness Probe
`GET /health/ready`  
- **Authentication:** None.  
- **Description:** Verifies that the PostgreSQL connection pool is open and the JWKS cache is primed.  
- **Response:** `200 OK`
  ```json
  {"status": "ready"}
  ```
- **Error:** `503 Service Unavailable`
  ```json
  {"status": "not_ready"}
  ```

---

## 3. Agent Invocation & Streaming Endpoints

### 3.1 Invoke Agent (Single Turn)
`POST /v1/agent/invoke`  
- **Scope Required:** `agent:invoke`  
- **Description:** Submits a user message to the agent graph. Runs synchronously to completion.  
- **Request Body (`AgentRequest`):**
  ```json
  {
    "message": "Summarize this email.",
    "pasted_text": "Hi team, the Lisbon office moves on 3 March...",
    "thread_id": "019318b2-5f6e-7b3c-8a12-abcdef123456",
    "knowledge_base_ids": ["8f3b2e1a-4c5d-6e7f-8a9b-0c1d2e3f4a5b"]
  }
  ```
  - `message` (string, required): 1 to 12,000 characters.
  - `pasted_text` (string, optional): Text the user pasted that someone else may have written, such as an email or a log. Send it here, not in `message`: the model gets it as data, and a tool that sends data out then needs approval. The character limit covers `message` and `pasted_text` together. A user turn in the thread's messages returns it as `pasted_text`.
  - `thread_id` (string UUID, optional): Omit to start a new conversation.
  - `knowledge_base_ids` (array of UUIDs, optional): 1 to 10 IDs to restrict knowledge search.
- **Successful Response (`200 OK`, `AgentResponse`):**
  ```json
  {
    "status": "completed",
    "request_id": "req-123",
    "thread_id": "019318b2-5f6e-7b3c-8a12-abcdef123456",
    "run_id": "run-456",
    "answer": "19 * 3 is 57.",
    "used_tools": ["calculator"],
    "confidence": 1.0,
    "refused": false,
    "clarification_needed": false,
    "citations": null,
    "citation_schema_version": null,
    "grounded": null
  }
  ```
  - `answer` is untrusted model text and may contain Markdown. Neuron turns images in it into plain text (`![` becomes `!\[`, and the `<` of an HTML tag becomes `&lt;`), because loading an image can send the chat's text to an attacker. A closed fenced code block is left as written, so use a Markdown renderer that supports them, and stop diagrams drawn from code (such as Mermaid) from loading images. Do not undo this, do not load images yourself, and sanitise any HTML you render.
- **Paused for Approval Response (`200 OK`, `ApprovalRequiredResponse`):**
  ```json
  {
    "status": "approval_required",
    "request_id": "req-123",
    "thread_id": "019318b2-5f6e-7b3c-8a12-abcdef123456",
    "approval": {
      "approval_id": "appr-789",
      "actions": [{"name": "create_ticket", "args": {"title": "Outage"}}],
      "allowed_decisions": ["approve", "reject"]
    }
  }
  ```
- **Errors:** `400 validation_error`, `404 thread_not_found`, `409 thread_busy`, `409 approval_pending`, `413 payload_too_large`, `429 rate_limited`, `429 quota_exceeded`, `504 run_timeout`.

---

### 3.2 Stream Agent (Server-Sent Events)
`POST /v1/agent/stream`  
- **Scope Required:** `agent:invoke`  
- **Description:** Submits a message and streams real-time Server-Sent Events (`text/event-stream`).  
- **Request Body:** Identical to `AgentRequest`.  
- **Response Stream (`200 OK`):** Streams 7 event types (`run_started`, `token`, `tool_call`, `final`, `error`, `done`, `: ping`). See [SSE Protocol Specification](sse-protocol.md).
- **Shutdown:** while a replica drains, an open stream ends with `service_shutting_down` when the drain delay ends, but a non-streaming `invoke` may run to its timeout. Retry an interrupted stream on another replica (`OPERATIONS.md`, "Shutdown").

---

## 4. Conversation Thread Management

### 4.1 Read Thread Messages
`GET /v1/threads/{thread_id}/messages`  
- **Scope Required:** `threads:read`  
- **Query Parameters:**
  - `limit` (integer, default 50, max 100): Number of messages to return.
  - `offset` (integer, default 0): Number of messages to skip.
- **Response (`200 OK`, `ThreadHistoryResponse`):**
  ```json
  {
    "thread_id": "019318b2-5f6e-7b3c-8a12-abcdef123456",
    "messages": [
      {"role": "user", "content": "Hello!"},
      {"role": "assistant", "content": "Hello! How can I help you today?"}
    ],
    "total": 2,
    "limit": 50,
    "offset": 0
  }
  ```
- While a run waits for an approval, its message and an assistant message with the waiting tool calls are the last two messages. A token without `agent:approve` sees a waiting call's name but an empty `summary`.

### 4.2 Rename Thread
`PATCH /v1/threads/{thread_id}`  
- **Scope Required:** `threads:write`  
- **Request Body (`RenameThreadRequest`):**
  ```json
  {"title": "Compiler Architecture Discussion"}
  ```
- **Response (`200 OK`, `ThreadTitleResponse`):**
  ```json
  {
    "thread_id": "019318b2-5f6e-7b3c-8a12-abcdef123456",
    "title": "Compiler Architecture Discussion"
  }
  ```

### 4.3 Submit Answer Feedback
`POST /v1/threads/{thread_id}/runs/{run_id}/feedback`  
- **Scope Required:** `feedback:write`  
- **Request Body (`FeedbackRequest`):**
  ```json
  {"rating": "positive"}
  ```
  *(Rating: `"positive"` or `"negative"`)*
- **Response (`200 OK`, `FeedbackResponse`):**
  ```json
  {
    "thread_id": "019318b2-5f6e-7b3c-8a12-abcdef123456",
    "run_id": "run-456",
    "rating": "positive"
  }
  ```

### 4.4 Delete Thread
`DELETE /v1/threads/{thread_id}`  
- **Scope Required:** `threads:delete`  
- **Description:** Deletes all checkpoints, messages, titles, and ratings for this thread.  
- **Response:** `204 No Content`  
- **Error:** `409 thread_busy` if a run is currently in flight on the thread.

---

## 5. Approvals (Human-in-the-Loop)

### 5.1 Read Pending Approval
`GET /v1/threads/{thread_id}/approval`  
- **Scope Required:** `agent:approve`  
- **Response (`200 OK`, `ApprovalRequiredResponse`):** Returns the currently pending approval object.  
- **Error:** `404 approval_not_found` if no decision is pending.

### 5.2 Submit Approval Decision (Synchronous)
`POST /v1/threads/{thread_id}/approvals/{approval_id}`  
- **Scope Required:** `agent:approve`  
- **Request Body (`ApprovalDecisionRequest`):**
  ```json
  {
    "decision": "approve",
    "knowledge_base_ids": ["8f3b2e1a-4c5d-6e7f-8a9b-0c1d2e3f4a5b"]
  }
  ```
- **Response (`200 OK`):** Returns final `AgentResponse` or another `ApprovalRequiredResponse`.

### 5.3 Submit Approval Decision (Streaming)
`POST /v1/threads/{thread_id}/approvals/{approval_id}/stream`  
- **Scope Required:** `agent:approve`  
- **Response (`200 OK`):** Streams the continuation of the run over SSE.

---

## 6. User Data Rights & Privacy (GDPR / CCPA)

Every request here, and in sections 7 and 8, covers **only the workspace it runs in**: the company in `X-Workspace-Id`, or the personal workspace without it. Someone who is also in a company repeats an export or erase in each.

### 6.1 List User Threads
`GET /v1/me/threads`  
- **Scope Required:** `threads:read`  
- **Query Parameters:** `limit` (default 20, max 100), `offset` (default 0).  
- **Response (`200 OK`, `UserThreadsResponse`):** Summaries of caller threads (IDs, titles, timestamps).

### 6.2 Export Complete User Data
`GET /v1/me/export`  
- **Scope Required:** `threads:read`  
- **Query Parameters:** `limit` (default 5), `offset` (default 0), `message_limit` (default 20), `message_offset` (default 0).  
- **Response (`200 OK`, `UserDataExportResponse`):** Structured JSON containing threads, messages, memories, and knowledge base metadata.  
- **Error:** `413 export_too_large` if the page exceeds 5 MB.

### 6.3 Bulk Erase User Data
`DELETE /v1/me/threads`  
- **Scope Required:** `data:erase`  
- **Description:** Irreversibly deletes all conversation checkpoints, metadata, ratings, and memory notes, and the caller's knowledge as in 8.14. In a company, bases they shared and what they uploaded to colleagues' bases stay with the company.  
- **Response (`200 OK`, `UserDataErasureResponse`):**
  ```json
  {
    "erased_count": 5,
    "skipped_busy_count": 0,
    "erased_memory_count": 2,
    "knowledge": {"erased_base_count": 1, "erased_document_count": 4, "purge_pending": false, "complete": true},
    "complete": true
  }
  ```
- **Contract:** the request erases what exists when it runs. A thread with a run in progress, including a new thread whose first run has not saved anything yet, is not erased and is counted in `skipped_busy_count`, so `complete` is `false`. Repeat the request until `complete` is `true`, after the run ends. Data written by a request that starts after the erase has finished is not covered.

---

## 7. User Memory Subsystem

### 7.1 List Memories
`GET /v1/me/memories`  
- **Scope Required:** `memories:read`  
- **Response (`200 OK`, `MemoriesResponse`):** List of stored user notes.

### 7.2 Delete Single Memory
`DELETE /v1/me/memories/{memory_id}`  
- **Scope Required:** `memories:write`  
- **Response:** `204 No Content`

### 7.3 Delete All Memories
`DELETE /v1/me/memories`  
- **Scope Required:** `memories:write`  
- **Response (`200 OK`, `MemoryErasureResponse`):** `{"erased_count": 3}`

---

## 8. Knowledge Engine (RAG) Endpoints

### 8.1 List Knowledge Bases
`GET /v1/knowledge/bases`  
- **Scope Required:** `knowledge:read`  
- **Response (`200 OK`, `KnowledgeBasesResponse`):** Array of the live knowledge bases the caller owns or that are shared with their verified token roles or, in a company, with everyone there.
  ```json
  {
    "bases": [
      {
        "kb_id": "8f3b2e1a-4c5d-6e7f-8a9b-0c1d2e3f4a5b",
        "name": "Engineering Docs",
        "processing": "hosted",
        "language": "english",
        "created_at": "2026-11-13T10:00:00Z",
        "access": "owner"
      }
    ]
  }
  ```
  - `access`: Indicates the caller's access level (`owner`, `admin`, `write`, `read`). Clients offer actions matching this level; the server enforces the same check on every request.

### 8.2 Create Knowledge Base
`POST /v1/knowledge/bases`  
- **Scope Required:** `knowledge:write`  
- **Request Body (`KnowledgeBaseCreate`):**
  ```json
  {
    "name": "Engineering Docs",
    "processing": "hosted",
    "language": "english"
  }
  ```
  - `name` (string, required): 1 to 80 characters.
  - `processing` (choice, default `"hosted"`): `"hosted"` or `"self_hosted"`.
  - `language` (choice, default `"simple"`): One of 29 PostgreSQL full-text search configurations (`simple`, `english`, `german`, `french`, `spanish`, `hindi`, etc.). Fixed at creation; cannot be changed on rename.
- **Response (`201 Created`, `KnowledgeBase`):** Returns created knowledge base object with `access="owner"`.  
- **Errors:** `409 knowledge_base_limit_reached` (max 20 bases per user); `409 knowledge_reindex_running` (a `self_hosted` base, while all bases are re-indexed for a hosted model; try again later).

### 8.3 Rename Knowledge Base
`PATCH /v1/knowledge/bases/{kb_id}`  
- **Scope Required:** `knowledge:write`  
- **Access Required:** Caller must be the `owner` or have `admin` role grant on the base.  
- **Request Body (`KnowledgeBaseUpdate`):** `{"name": "New Name"}`  
- **Response (`200 OK`):** Updated `KnowledgeBase`.  
- **Error:** `403 knowledge_access_denied` for members without `admin` access; `404 knowledge_base_not_found` for bases not visible to caller.

### 8.4 Delete Knowledge Base
`DELETE /v1/knowledge/bases/{kb_id}`  
- **Scope Required:** `knowledge:write`  
- **Access Required:** Caller must be the `owner` (`admin` or `write` roles cannot delete bases).  
- **Description:** Tombstones the knowledge base and queues background purge.  
- **Response:** `202 Accepted`  
- **Error:** `403 knowledge_access_denied` if caller has `admin`/`write`/`read` grant but is not the creator; `404 knowledge_base_not_found` if not visible.

### 8.5 Get Knowledge Grants
`GET /v1/knowledge/bases/{kb_id}/grants`  
- **Scope Required:** `knowledge:admin`  
- **Access Required:** Base creator (`owner`) or a role with `admin` access to the base (RAG-09.03).  
- **Response (`200 OK`, `KnowledgeGrants`):**
  ```json
  {
    "grants": [
      {
        "role": "engineering",
        "access": "write"
      },
      {
        "role": "support",
        "access": "read"
      }
    ],
    "workspace": null
  }
  ```
  Grants are sorted alphabetically by role. The base owner's own implicit access is not listed. `workspace` is what everyone in the base's company may do: `"read"`, `"write"`, or `null` when it is not shared with everyone (ADR 0023).

### 8.6 Replace Knowledge Grants
`PUT /v1/knowledge/bases/{kb_id}/grants`  
- **Scope Required:** `knowledge:admin`  
- **Access Required:** Base creator (`owner`) or a role with `admin` access to the base (RAG-09.03).  
- **Request Body (`KnowledgeGrants`):**
  ```json
  {
    "grants": [
      {
        "role": "engineering",
        "access": "write"
      },
      {
        "role": "analysts",
        "access": "read"
      }
    ]
  }
  ```
  - Replaces all role grants on the base atomically. Any role omitted loses access immediately on the next request.
  - Maximum 50 grants. Each role name must appear once, 1–200 characters without control characters or outer whitespace.
  - `access`: `"read"`, `"write"`, or `"admin"`.
  - `workspace` (optional): `"read"` or `"write"` shares the base with everyone in its company, whose owners and admins may then also administer it; `null` stops that; left out, nothing changes. A personal base answers `400 workspace_required`. Emits `knowledge_workspace_access_changed`.
- **Response (`200 OK`, `KnowledgeSharing`):** Updated grants list, as `GET` returns it. `roles_active` is `false` on a personal base once a company exists: its role grants then give nobody access. Leave it out of a `PUT`.  
- **Errors:** `403 knowledge_access_denied` for non-admin members; `404 knowledge_base_not_found` for non-visible bases. Emits `knowledge_grant_changed` audit event.
- **Error:** `422 knowledge_role_not_shareable` for a role outside `APP_KNOWLEDGE_SHARING_ROLES`.
- **Error:** `422 knowledge_personal_role_sharing_off` for a new role on a personal base once a company exists: it would give nobody access.


### 8.7 Upload Document
`POST /v1/knowledge/bases/{kb_id}/documents`  
- **Scope Required:** `knowledge:write`  
- **Access Required:** Caller must have `owner`, `admin`, or `write` access.  
- **Content-Type:** `multipart/form-data`  
- **Headers:** `Idempotency-Key` (optional, 1–200 ASCII chars).  
- **Form Fields:** `file` (binary, required), `title` (string, optional).  
- **Response (`202 Accepted`, `DocumentAccepted`):**
  ```json
  {
    "doc_id": "a1b2c3d4-e5f6-7a8b-9c0d-1e2f3a4b5c6d",
    "kb_id": "8f3b2e1a-4c5d-6e7f-8a9b-0c1d2e3f4a5b",
    "status": "queued",
    "status_url": "/v1/knowledge/documents/a1b2c3d4-e5f6-7a8b-9c0d-1e2f3a4b5c6d"
  }
  ```
- **Errors:** `403 knowledge_access_denied`, `413 file_too_large` (>50MB), `415 unsupported_media_type`, `429 upload_busy`.

### 8.7a Add Web Page
`POST /v1/knowledge/bases/{kb_id}/web-pages`  
- **Scope Required:** `knowledge:write`  
- **Headers:** `Idempotency-Key` (optional, 1–200 ASCII chars).  
- **Body:** `{"url": "https://...", "title": "optional"}`. A public `https` URL without credentials; the fragment is dropped and the title defaults to the URL.  
- **Response (`202 Accepted`, `DocumentAccepted`):** as for an upload. The worker fetches the page (public addresses only, on every redirect too) and ingests it; the same URL in the base returns its document.  
- **Errors:** `422 url_not_allowed`, the upload quotas.

### 8.8 List Base Documents
`GET /v1/knowledge/bases/{kb_id}/documents`  
- **Scope Required:** `knowledge:read`  
- **Access Required:** Caller must have `owner`, `admin`, `write`, or `read` access.  
- **Query Parameters:** `limit` (default 50), `offset` (default 0).  
- **Response (`200 OK`, `KnowledgeDocumentsResponse`):** Paginated documents list.

### 8.9 Get Document Details
`GET /v1/knowledge/documents/{doc_id}`  
- **Scope Required:** `knowledge:read`  
- **Access Required:** Caller must have access to parent base.  
- **Response (`200 OK`, `KnowledgeDocument`):** Status, error codes, page count, sizes.

### 8.10 Get Document Chunk
`GET /v1/knowledge/documents/{doc_id}/chunks/{chunk_id}`  
- **Scope Required:** `knowledge:read`  
- **Access Required:** Caller must have access to parent base.  
- **Query Parameters:** `neighbours` (integer, 0 to 3, default 0).  
- **Response (`200 OK`, `KnowledgeChunk`):** Extracted text, headings, pages, and surrounding neighbor chunks.

### 8.11 Search Knowledge Bases
`POST /v1/knowledge/search`  
- **Scope Required:** `knowledge:read`  
- **Request Body (`KnowledgeSearchRequest`):**
  ```json
  {
    "query": "sliding window token budget",
    "kb_ids": ["8f3b2e1a-4c5d-6e7f-8a9b-0c1d2e3f4a5b"],
    "limit": 5
  }
  ```
- **Response (`200 OK`, `KnowledgeSearchResponse`):**
  ```json
  {
    "status": "ok",
    "reranked": true,
    "results": [
      {
        "chunk_id": "c1a2b3c4-d5e6-7f8a-9b0c-1d2e3f4a5b6c",
        "doc_id": "a1b2c3d4-e5f6-7a8b-9c0d-1e2f3a4b5c6d",
        "kb_id": "8f3b2e1a-4c5d-6e7f-8a9b-0c1d2e3f4a5b",
        "title": "Architecture Spec",
        "ordinal": 4,
        "text": "The token budget uses a sliding minute window...",
        "headings": ["Security", "Token Budget"],
        "page_start": 10,
        "page_end": 10,
        "score": 0.942
      }
    ]
  }
  ```
  - `reranked`: `true` when a cross-encoder reranker successfully scored and reordered results; `false` when reranker is disabled or when search fell back to RRF ordering.

### 8.12 Download Original File
`GET /v1/knowledge/documents/{doc_id}/file`  
- **Scope Required:** `knowledge:read`  
- **Access Required:** Caller must have access to parent base.  
- **Response (`200 OK`):** Raw file stream with `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff`.

### 8.13 Delete Document
`DELETE /v1/knowledge/documents/{doc_id}`  
- **Scope Required:** `knowledge:write`  
- **Access Required:** Caller must have `owner`, `admin`, or `write` access.  
- **Response:** `202 Accepted`

### 8.14 Erase All Knowledge
`DELETE /v1/me/knowledge`  
- **Scope Required:** `data:erase`  
- **Description:** Tombstones all of the caller's knowledge bases and documents (including their uploads to bases shared with them) and queues their asynchronous purge. In a company (`X-Workspace-Id`), only the caller's unshared bases: shared ones, and uploads to colleagues' bases, stay with the company.  
- **Response (`200 OK`, `KnowledgeErasureResponse`):**
  ```json
  {
    "erased_base_count": 2,
    "erased_document_count": 8,
    "purge_pending": false,
    "complete": true
  }
  ```

---

## 9. Company Workspaces

Off by default: set `APP_WORKSPACES_ENABLED` (ADR 0023). The routes need `X-Workspace-Id`, and the caller's role in that company as well as the scope must allow the action.

### 9.1 List Members
`GET /v1/workspace/members`  
- **Scope Required:** `workspaces:read`  
- **Access Required:** Company `owner` or `admin`.  
- **Response (`200 OK`):** `members`, each with `member_id`, `display_name`, `role` (`owner`, `admin` or `member`), `joined_at` and `you`.  
- **Errors:** `400 workspace_required` without the header; `403 workspace_role_insufficient`; `404 workspace_not_found`.

### 9.2 Change a Member's Role
`PATCH /v1/workspace/members/{member_id}`  
- **Scope Required:** `workspaces:manage`  
- **Access Required:** Company `owner`, or `admin` for people who are not owners. Nobody can give a role above their own.  
- **Request Body:** `{"role": "admin"}`  
- **Response:** `204 No Content`. It counts from the person's next request. Emits `workspace_member_role_changed`.  
- **Errors:** as above, and `404 workspace_member_not_found`; `409 workspace_last_owner` when the company would have no owner.

### 9.3 Remove a Member, or Leave
`DELETE /v1/workspace/members/{member_id}` · `DELETE /v1/workspace/members/me`  
- **Scope Required:** `workspaces:manage`  
- **Access Required:** To remove someone, as in 9.2. Every member may leave.  
- **Response:** `204 No Content`. Access ends at the person's next request, and at the next tool call of a run in progress.  
- **What they leave:** knowledge bases they shared pass to the owner who removed them, or else to the longest-serving owner, and count toward that owner's limit of bases. Uploads to other people's bases stay. Private chats, memories and unshared bases stay out of everyone's reach and are deleted by `make prune-threads` after 30 days; a chat that was idle too long goes sooner, as for everyone.  
- **Errors:** as in 9.2. Emits `workspace_member_removed`, and `knowledge_base_handed_over` for each base.

### 9.4 Invitation Links
`POST /v1/workspace/invitations` · `GET /v1/workspace/invitations` · `DELETE /v1/workspace/invitations/{invitation_id}`  
- **Scope Required:** `workspaces:manage`; `workspaces:read` to list.  
- **Access Required:** Company `owner` or `admin`.  
- **Request Body (`POST`):** `{"role": "member"}` or `"admin"`, never `owner`.  
- **Response:** `POST` returns `201` with `invitation_id`, `token`, `role` and `expires_at`. The token is shown this once; Neuron stores only its hash and sends no email. `GET` lists the links that can still be used, without tokens. `DELETE` returns `204`.  
- **When a link ends:** when used, revoked, after 24 hours, or when its sender leaves, is removed or gets a lower role.  
- **Errors:** as in 9.1, and `404 workspace_invitation_not_found`; `409 workspace_too_many_invitations` while 100 links are open or after 500 in 24 hours. Emits `workspace_invitation_created` and `workspace_invitation_revoked`.

### 9.5 Join With a Link
`POST /v1/workspace/invitations/accept`  
- **Scope Required:** `workspaces:manage`. It needs a login, but not `X-Workspace-Id`.  
- **Request Body:** `{"token": "...", "display_name": "Nia"}`. Colleagues see the name; nothing is taken from the login.  
- **Response (`200 OK`):** `workspace_id`, `name` and `role`. Someone who left within 30 days finds what they kept private again.  
- **Errors:** `404 workspace_invitation_not_found`, the same for a wrong, used, expired or revoked link, one whose sender lost their role, and a suspended company; `409 workspace_already_member`, which leaves the link unused. Emits `workspace_invitation_used` or `workspace_invitation_refused`.

### 9.6 List My Companies
`GET /v1/me/workspaces`  
- **Scope Required:** `workspaces:read`. It needs no `X-Workspace-Id`.  
- **Response (`200 OK`):** `workspaces`, each with `workspace_id`, `name` and the caller's `role`. Suspended companies are left out, and the list is empty while workspaces are off.

### 9.7 Usage
`GET /v1/workspace/usage`  
- **Scope Required:** `workspaces:read`  
- **Access Required:** Company `owner` or `admin`.  
- **Response:** `200 OK` with `tokens`, `runs`, `documents` and `bytes`, each `{"used": 42, "limit": 1000000}`, and `token_window_seconds`. Totals only: no names, titles or content, and nobody's own share. Running work counts with the tokens it reserved, and a deleted document until its purge. `documents` and `bytes` are `null` while knowledge is off.  
- **Errors:** as in 9.1.

### 9.8 Delete the Company
`POST /v1/workspace/deletion`  
- **Scope Required:** `workspaces:manage`  
- **Access Required:** Company `owner`.  
- **Request Body:** `{"name": "Acme"}`, the company's name, to confirm.  
- **Response:** `202 Accepted` with `deletes_after`, 30 days ahead. The company closes at once: from then on every request in it, the owner's too, gets `404 workspace_not_found`. Until `deletes_after` an operator can undo it (`OPERATIONS.md`). Personal workspaces are untouched.  
- **Errors:** as in 9.1, and `409 workspace_name_mismatch`. Emits `workspace_deletion_requested`.

### 9.9 Export the Company
`GET /v1/workspace/export`  
- **Scope Required:** `workspaces:read`, and `knowledge:read` while knowledge is on.  
- **Access Required:** Company `owner`.  
- **Response (`200 OK`):** `workspace_id`, `exported_at`, `members` (as in 9.1) and `knowledge_bases`: the shared bases the owner can read, each with its documents' details. `data_sources` is the company's own databases with their settings, never a password, or null where that is off; it needs `data:connect`. File contents are not in it; each file downloads through its own route. `knowledge_bases_not_included` counts bases shared only with roles the owner does not have. Both are `null` while knowledge is off, although bases may be stored.  
- **Never included:** anyone's chats, memories or unshared bases.  
- **Errors:** as in 9.1, and `403 authorization_error`. Emits `workspace_exported`.
### 9.10 Your Own Data Source
Off by default and being built (`APP_WORKSPACE_DATA_SOURCES_ENABLED`, ADR 0024). Without `X-Workspace-Id` the routes manage a person's own source, which only they can see or ask.

| Route | Does |
| :--- | :--- |
| `GET /v1/workspace/data-sources` | Lists the sources. A member gets `title` and `state` only; who manages them also gets the settings, never the password |
| `POST /v1/workspace/data-sources` | Tests the login, then saves a draft (`201`). A failed test saves nothing. A draft is deleted after 24 hours without a change |
| `PATCH /v1/workspace/data-sources/{source_id}` | Changes `title`, `place` or `password`. Another place needs the password again; another database starts with no tables chosen |
| `GET /v1/workspace/data-sources/{source_id}/tables` | Lists the tables and columns the login may read. No row is read. `value_lists` says whether the operator allows value lists |
| `PUT /v1/workspace/data-sources/{source_id}/tables` | Replaces the tables and columns in use. `show` is `shown`, `listed` (shown, and its values go to the model that writes the SQL; text columns only, and only with `share_values: true`), `counted` or `hidden`; a column left out is hidden |
| `PUT /v1/workspace/data-sources/{source_id}/state` | Turns the source on or off |
| `DELETE /v1/workspace/data-sources/{source_id}` | Deletes the source, its password and its settings at once (`204`) |

- **Scope Required:** `data:connect`; `threads:read` to list. `can_manage` in the list says whether the caller may change them.  
- **Access Required:** Company `owner` or `admin`, or the person themselves.  
- **`version`:** each change sends the version it was based on and returns the next one.  
- **Errors:** `404 data_sources_disabled`; `404 data_source_not_found`, the same for another company's; `409 data_source_changed_meanwhile` (reload first) or `data_source_too_many_sources`; `422 data_source_wrong_login`, `_unreachable`, `_certificate_not_trusted`, `_login_can_write`, `_password_needed` or `_no_tables`; `429 data_source_too_many_tests` (10 an hour for each person); `503 data_sources_unavailable`. Emits `data_source_managed`.

