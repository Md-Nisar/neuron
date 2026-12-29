# Reference: PostgreSQL Database Schema Data Dictionary

> **Document ID:** DOC-REF-004  
> **Diátaxis Mode:** Reference (Information-Oriented)  
> **Standard Alignment:** Structured in alignment with ISO/IEC/IEEE 26514:2022 §7.3 (Reference Information) and Diátaxis (Reference)  
> **Database Version:** PostgreSQL 16+ with `pgvector` 0.7+  
> **Code Traceability:** `src/neuron_agent/persistence/migrations.py`, `src/neuron_agent/knowledge/`

---

## 1. Schema Topology and Overview

Neuron Agent organizes its relational tables into two distinct PostgreSQL schemas:
1. **`public` schema:** Contains LangGraph conversation checkpoints, thread metadata, feedback ratings, user memory notes, and multi-instance concurrency guards.
2. **`knowledge` schema:** Contains isolated tables for knowledge bases, role grants, documents, parsed chunks, vector embeddings, and the Procrastinate task queue.

```mermaid
erDiagram
    checkpoints ||--o{ checkpoint_writes : "thread_id / checkpoint_id"
    checkpoints ||--o{ checkpoint_blobs : "thread_id / checkpoint_id"
    neuron_thread_meta ||--o{ neuron_feedback : "thread_id"

    knowledge_bases ||--o{ knowledge_documents : "kb_id"
    knowledge_bases ||--o{ knowledge_grants : "kb_id"
    knowledge_documents ||--o{ knowledge_chunks : "doc_id"
    knowledge_chunks ||--o{ knowledge_embeddings : "chunk_id"
    knowledge_index_profiles ||--o{ knowledge_bases : "profile_id"
```

---

## 2. Public Schema Tables

### 2.1 `neuron_migrations`
Maintains the forward-only migration log applied by `persistence.cli setup`.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `version` | `integer` | PRIMARY KEY | Sequential migration number (1–53). |
| `name` | `text` | NOT NULL | Human-readable migration identifier. |
| `applied_at` | `timestamptz` | NOT NULL DEFAULT `now()` | Timestamp when migration was executed. |

---

### 2.2 `neuron_run_leases`
Enforces distributed mutual exclusion per conversation thread across API replicas.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `thread_id` | `text` | PRIMARY KEY | UUID of the active conversation thread. |
| `owner_key` | `text` | NOT NULL | HMAC-SHA256 owner key of the caller. |
| `run_id` | `text` | NOT NULL | Unique run identifier holding the lease. |
| `claimed_at` | `timestamptz` | NOT NULL | Database timestamp when lease was claimed. |
| `expires_at` | `timestamptz` | NOT NULL | Expiration deadline (`claimed_at + run_timeout + 15s`). |

- **Indexes:**
  - `neuron_run_leases_owner_idx` ON `neuron_run_leases (owner_key)`
  - `neuron_run_leases_expires_idx` ON `neuron_run_leases (expires_at)`

---

### 2.3 `neuron_rate_buckets` (`UNLOGGED`)
Distributed token-bucket rate limiter. Declared as `UNLOGGED` for maximum IOPS performance.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `key` | `text` | PRIMARY KEY | Rate limit key (`owner:<hash>` or `ip:<hmac>`). |
| `tokens` | `float8` | NOT NULL | Current token count remaining in bucket. |
| `refilled_at` | `timestamptz` | NOT NULL | Database timestamp of last token refill. |
| `allowed` | `boolean` | NOT NULL | Whether the most recent request was permitted. |

- **Indexes:** the primary key only. Migration 38 dropped `neuron_rate_buckets_refilled_idx`, so a bucket update is HOT (fillfactor 70).

---

### 2.4 `neuron_token_ledger`
Sliding-window token usage accounting.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `owner_key` | `text` | NOT NULL | HMAC-SHA256 owner key. |
| `minute` | `timestamptz` | NOT NULL | Truncated UTC minute (`date_trunc('minute', clock_timestamp())`). |
| `tokens` | `integer` | NOT NULL | Total LLM tokens consumed during that minute. |

- **Primary Key:** `(owner_key, minute)`
- **Indexes:**
  - `neuron_token_ledger_minute_idx` ON `neuron_token_ledger (minute)`

---

### 2.5 `neuron_thread_meta`
Durable conversation titles for the web interface and thread discovery.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `owner_key` | `text` | NOT NULL | HMAC-SHA256 owner key. |
| `thread_id` | `text` | PRIMARY KEY | Thread UUID. |
| `title` | `text` | NOT NULL | Sanitized title (1–80 characters). |
| `updated_at` | `timestamptz` | NOT NULL DEFAULT `now()` | Timestamp of last title update. |

- **Indexes:**
  - `neuron_thread_meta_owner_idx` ON `neuron_thread_meta (owner_key, updated_at DESC)`

---

### 2.6 `neuron_feedback`
Answer ratings submitted by users via `POST /v1/threads/{id}/runs/{run_id}/feedback`.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `owner_key` | `text` | NOT NULL | HMAC-SHA256 owner key. |
| `thread_id` | `text` | NOT NULL | Associated thread UUID. |
| `run_id` | `text` | NOT NULL | Evaluated run UUID. |
| `rating` | `text` | NOT NULL | Rating value (`positive` or `negative`). |
| `created_at` | `timestamptz` | NOT NULL DEFAULT `now()` | Submission timestamp. |

- **Primary Key:** `(owner_key, run_id)`

---

### 2.7 Audit Log (`public.neuron_audit_log`, `public.neuron_audit_head`)
The hash-chained audit log (ADR 0021, migration 39). The app role has no right on either table; it appends through `neuron_audit_append(text[])`.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `seq` | `bigint` | PRIMARY KEY | Entry number, without gaps. |
| `recorded_at` | `timestamptz` | NOT NULL | The database's clock at the append. |
| `payload` | `text` | NOT NULL | The audit event as JSON; the hash covers its exact text. |
| `prev_hash` | `text` | NOT NULL | The previous entry's hash. |
| `hash` | `text` | NOT NULL | SHA-256 of the previous hash, number, time and payload. |

`neuron_audit_head` has one row: the newest entry (`seq`, `hash`) and the last pruned one (`base_seq`, `base_hash`).

---

### 2.8 Company Workspaces (ADR 0023)
Someone's personal workspace has no row. The app role can read all three tables; what it may write is limited by column rights and triggers.

**`neuron_workspaces`**, one row per company:

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `workspace_id` | `uuid` | PRIMARY KEY | The company, sent as `X-Workspace-Id`. |
| `name` | `text` | NOT NULL, 1–100 characters | Shown to its members; `deleted` once it is gone. |
| `status` | `text` | NOT NULL DEFAULT `'active'` | `active`, `suspended` or `deleting`. |
| `created_at`, `updated_at` | `timestamptz` | NOT NULL DEFAULT `now()` | |
| `deletion_requested_at`, `deleted_at` | `timestamptz` | NULL | When an owner asked, and when its data was gone. |

**`neuron_workspace_members`**, primary key `(workspace_id, owner_key)`:

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `workspace_id` | `uuid` | REFERENCES `neuron_workspaces` | |
| `owner_key` | `text` | NOT NULL, 64 hex | The person: their personal owner key. |
| `member_key` | `text` | NOT NULL UNIQUE, 64 hex | What their data in this company is filed under. |
| `member_id` | `uuid` | NOT NULL UNIQUE | Random; what the API calls them. |
| `role` | `text` | NOT NULL | `owner`, `admin` or `member`. A trigger keeps the last owner. |
| `display_name` | `text` | NOT NULL, 1–100 characters | |
| `joined_at`, `updated_at` | `timestamptz` | NOT NULL DEFAULT `now()` | |
| `removed_at` | `timestamptz` | NULL | Set when they leave or are removed. |

**`neuron_workspace_invitations`**, one row per link:

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `invitation_id` | `uuid` | PRIMARY KEY | |
| `workspace_id` | `uuid` | REFERENCES `neuron_workspaces` | |
| `token_hash` | `text` | NOT NULL UNIQUE, 64 hex | SHA-256 of the token; the token is not stored. |
| `role` | `text` | NOT NULL | `admin` or `member`. |
| `sent_by` | `text` | REFERENCES `neuron_workspace_members (member_key)` | |
| `created_at`, `expires_at` | `timestamptz` | NOT NULL | 24 hours apart. |
| `used_at`, `revoked_at` | `timestamptz` | NULL | |

**`neuron_workspace_source_passwords`** (migration 52, ADR 0024), one row each time a password for a company's own data
source is sent to the Data Gateway. The password is never stored here. Any row makes the company's deletion wait for the gateway:

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `entry_id` | `uuid` | PRIMARY KEY | |
| `workspace_id` | `uuid` | NOT NULL REFERENCES `neuron_workspaces` | |
| `member_key` | `text` | NOT NULL REFERENCES `neuron_workspace_members (member_key)` | Who typed it. |
| `source_id` | `text` | NULL | Set once the gateway accepted it. |
| `typed_at` | `timestamptz` | NOT NULL DEFAULT `clock_timestamp()` | |

**`neuron_personal_sources`** (migration 53, ADR 0024), one row for each data source of a person's own that the Data Gateway
may hold. While a row exists, the identity key cannot be rotated and erasing the person's data has to reach the gateway:

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `entry_id` | `uuid` | PRIMARY KEY | |
| `owner_key` | `text` | NOT NULL, 64 hex, indexed | The person's owner key, never their subject. |
| `source_id` | `text` | NULL | Set once the gateway has stored it. |
| `open_until` | `timestamptz` | NOT NULL | Until then the gateway may still be storing it, so an erase is not reported as complete. |

---

### 2.9 LangGraph Core Tables (`public`)
Managed by LangGraph's `AsyncPostgresSaver.setup()`:
- `checkpoints`: Thread checkpoint state metadata (thread_id, checkpoint_id, parent_id, checkpoint, metadata).
- `checkpoint_blobs`: Serialized state payloads.
- `checkpoint_writes`: Turn-by-turn node write operations.
- `store`: LangGraph long-term memory key-value document store (`APP_MEMORY_ENABLED=true`).

---

## 3. Knowledge Schema Tables (`knowledge.*`)

Created by migrations 17–37, 41, 42 and 46–48 when `APP_KNOWLEDGE_ENABLED=true`.

### 3.1 `knowledge.index_profiles`
Active, building, and retired embedding model configuration profiles (RAG-09.04).

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `profile_id` | `integer` | PRIMARY KEY | Unique profile number (Profile 1 is default). |
| `provider` | `text` | NOT NULL | Provider name (`nvidia`, `openai_compatible`). |
| `model` | `text` | NOT NULL | Embedding model identifier string. |
| `dimensions` | `integer` | NOT NULL | Vector dimensions (e.g. 1024). |
| `chunker` | `text` | NOT NULL | Chunking strategy identifier. |
| `status` | `text` | NOT NULL | Status (`building`, `active`, `retired`). |

- **Unique Partial Indexes (Migrations 28 & 29):**
  - `index_profiles_one_active` UNIQUE ON `knowledge.index_profiles ((true)) WHERE status = 'active'`
  - `index_profiles_one_building` UNIQUE ON `knowledge.index_profiles ((true)) WHERE status = 'building'`

---

### 3.2 `knowledge.bases`
Knowledge base containers owned by a creator or shared with verified roles.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `kb_id` | `uuid` | PRIMARY KEY DEFAULT `gen_random_uuid()` | Unique knowledge base UUID. |
| `owner_key` | `text` | NOT NULL CHECK (`owner_key ~ '^[0-9a-f]{64}$'`) | 64-hex HMAC owner key of creator. |
| `name` | `text` | NOT NULL CHECK (`char_length(name) BETWEEN 1 AND 80`) | User-provided name (1–80 characters). |
| `processing` | `text` | NOT NULL DEFAULT `'hosted'` | Locality rule (`hosted` or `self_hosted`). |
| `ts_config` | `regconfig` | NOT NULL DEFAULT `'simple'::regconfig` | PostgreSQL full-text search dictionary configuration (RAG-09.08). |
| `profile_id` | `smallint` | REFERENCES `knowledge.index_profiles` | Active embedding profile ID. |
| `created_at` | `timestamptz` | NOT NULL DEFAULT `now()` | Creation timestamp. |
| `deleted_at` | `timestamptz` | NULL | Tombstone timestamp when deleted. |
| `workspace_id` | `uuid` | NULL, REFERENCES `neuron_workspaces` | The company the base belongs to (ADR 0023); NULL is personal. |
| `workspace_access` | `text` | NULL, only with `workspace_id` | What everyone in that company may do: `read`, `write`, or NULL for not shared with everyone. |

- **Row-level security:** the app role sees personal bases and those of the company its transaction named in `neuron.workspace_id` (policy `workspace_scope`); the worker sees every base (`worker_all_rows`). Every query filters on the workspace as well.

---

### 3.3 `knowledge.grants`
Access control entries granting permissions to the creator or verified token roles (RAG-09.03).

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `kb_id` | `uuid` | REFERENCES `knowledge.bases` ON DELETE CASCADE | Parent knowledge base UUID. |
| `subject_type` | `text` | NOT NULL CHECK (`subject_type IN ('owner', 'role')`) | Subject type: creator (`owner`) or token role (`role`). |
| `subject` | `text` | NOT NULL CHECK (`char_length(subject) BETWEEN 1 AND 200 AND (subject_type <> 'owner' OR subject ~ '^[0-9a-f]{64}$')`) | Role identifier or 64-hex HMAC owner key. |
| `access` | `text` | NOT NULL CHECK (`access IN ('read', 'write', 'admin')`) | Granted access level. |
| `granted_by` | `text` | NOT NULL CHECK (`granted_by ~ '^[0-9a-f]{64}$'`) | HMAC owner key of the grantor. |
| `created_at` | `timestamptz` | NOT NULL DEFAULT `now()` | Grant timestamp. |

- **Primary Key:** `(kb_id, subject_type, subject)`

---

### 3.4 `knowledge.documents`
Metadata and status of uploaded files.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `doc_id` | `uuid` | PRIMARY KEY DEFAULT `gen_random_uuid()` | Document UUID. |
| `kb_id` | `uuid` | REFERENCES `knowledge.bases` ON DELETE CASCADE | Parent knowledge base. |
| `uploaded_by` | `text` | NOT NULL CHECK (`uploaded_by ~ '^[0-9a-f]{64}$'`) | HMAC owner key of uploader. |
| `title` | `text` | NOT NULL | User title or sanitized file name. |
| `mime_type` | `text` | NOT NULL | Validated MIME type (PDF, docx, etc.). |
| `size_bytes` | `bigint` | NOT NULL | Raw file byte size. |
| `sha256` | `bytea` | NOT NULL | SHA-256 digest of original file. |
| `blob_key` | `text` | NOT NULL | 32-character hex key in blob storage. |
| `page_count` | `integer` | NULL | Total parsed page count. |
| `status` | `text` | NOT NULL DEFAULT `'queued'` | Lifecycle stage (`queued`, `parsing`, `embedding`, `ready`, `failed`, `deleting`). |
| `error_code` | `text` | NULL | Stable failure code when `failed`. |
| `idempotency_key` | `text` | NULL | Optional idempotency key from header. |
| `embedding_tokens` | `bigint` | NOT NULL DEFAULT 0 | Cumulative embedding tokens spent. |
| `created_at` | `timestamptz` | NOT NULL DEFAULT `now()` | Upload timestamp. |
| `updated_at` | `timestamptz` | NOT NULL DEFAULT `now()` | Last status transition timestamp. |
| `deleted_at` | `timestamptz` | NULL | Tombstone timestamp. |

- **Unique Constraints & Indexes:**
  - `documents_live_sha_idx` UNIQUE ON `knowledge.documents (kb_id, sha256) WHERE deleted_at IS NULL`
  - `documents_idempotency_idx` UNIQUE ON `knowledge.documents (uploaded_by, idempotency_key) WHERE idempotency_key IS NOT NULL`
  - `documents_uploader_idx` ON `knowledge.documents (uploaded_by)`
  - `documents_live_url_idx` UNIQUE ON `knowledge.documents (kb_id, source_ref) WHERE source_type = 'web' AND deleted_at IS NULL` (migration 32: one live document per web page in a base)

---

### 3.5 `knowledge.chunks`
Extracted text passages generated by the chunker.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `chunk_id` | `uuid` | PRIMARY KEY DEFAULT `gen_random_uuid()` | Unique chunk UUID. |
| `doc_id` | `uuid` | NOT NULL | Parent document UUID. |
| `kb_id` | `uuid` | NOT NULL | Parent knowledge base UUID. |
| `ordinal` | `integer` | NOT NULL | Sequential chunk order in document (0-indexed). |
| `text` | `text` | NOT NULL | Extracted plain text content. |
| `headings` | `text[]` | NOT NULL | Array of hierarchical section heading paths. |
| `page_start` | `integer` | NULL | First page number containing passage. |
| `page_end` | `integer` | NULL | Last page number containing passage. |
| `token_count` | `integer` | NOT NULL | Approximate token length (UTF-8 bytes / 3). |
| `tsv` | `tsvector` | GENERATED ALWAYS AS tsvector | Generated full-text search vector. |

- **Foreign Key:** `(doc_id, kb_id) REFERENCES knowledge.documents (doc_id, kb_id) ON DELETE CASCADE`
- **Indexes:**
  - `chunks_tsv_idx` GIN ON `knowledge.chunks (tsv)`
  - `chunks_kb_idx` ON `knowledge.chunks (kb_id)`
  - `chunks_doc_idx` ON `knowledge.chunks (doc_id)`

---

### 3.6 `knowledge.embeddings`
Vector representations of chunk texts.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `chunk_id` | `uuid` | NOT NULL | Associated chunk UUID. |
| `kb_id` | `uuid` | NOT NULL | Parent knowledge base UUID. |
| `profile_id` | `integer` | REFERENCES `knowledge.index_profiles` | Embedding profile ID. |
| `embedding` | `halfvec` | NOT NULL, `STORAGE PLAIN` | Half-precision floating-point vector, kept in the row (migration 42). |

- **Primary Key:** `(chunk_id, profile_id)`
- **Foreign Key:** `(chunk_id, kb_id) REFERENCES knowledge.chunks (chunk_id, kb_id) ON DELETE CASCADE`
- **Indexes:**
  - `embeddings_profile_kb_idx` ON `knowledge.embeddings (profile_id, kb_id)`
  - Partial HNSW Indexes: `embeddings_p{profile_id}_hnsw` ON `knowledge.embeddings USING hnsw ((embedding::halfvec(dimensions)) halfvec_cosine_ops) WHERE profile_id = {profile_id}`. Created concurrently for active and building profiles; dropped when retired.

---

### 3.6 `knowledge.document_tables`
Typed tables of XLSX and CSV uploads, for `query_table` (migration 31, RAG-11.01). The worker stores at most 20 per document and `APP_KNOWLEDGE_TABLE_MAX_CELLS` cells in all; a table past a cap stays searchable as text only. A re-index does not touch them.

| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `doc_id` | `uuid` | NOT NULL | Parent document UUID. |
| `kb_id` | `uuid` | NOT NULL | Parent knowledge base UUID. |
| `position` | `smallint` | NOT NULL, 0–19 | Order of the table in the document. |
| `name` | `text` | NOT NULL, 1–300 chars | The heading above the table, else `Table <n>`. |
| `columns` | `jsonb` | NOT NULL, array | `[{"name", "type"}]`; type `integer`, `real` or `text` (dates stay text); an empty or repeated name becomes `column_<n>`. |
| `rows` | `jsonb` | NOT NULL, array | The rows after the header, as arrays of typed values (`null` for an empty cell). |
| `row_count` | `integer` | NOT NULL, >= 0 | Number of rows. |

- **Primary Key:** `(doc_id, position)`
- **Foreign Key:** `(doc_id, kb_id) REFERENCES knowledge.documents (doc_id, kb_id) ON DELETE CASCADE`

---

## 4. Row-Level Security (RLS) Architecture

To guarantee that no tenant can read chunks or vector embeddings belonging to another organization, Neuron enables PostgreSQL Row-Level Security on `knowledge.chunks`, `knowledge.embeddings` and `knowledge.document_tables` (the same `kb_scope` policy; the third shown below the first two):

```sql
ALTER TABLE knowledge.chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE knowledge.embeddings ENABLE ROW LEVEL SECURITY;

CREATE POLICY kb_scope ON knowledge.chunks
    USING (kb_id = ANY (string_to_array(current_setting('neuron.kb_ids', true), ',')::uuid[]))
    WITH CHECK (kb_id = ANY (string_to_array(current_setting('neuron.kb_ids', true), ',')::uuid[]));

CREATE POLICY kb_scope ON knowledge.embeddings
    USING (kb_id = ANY (string_to_array(current_setting('neuron.kb_ids', true), ',')::uuid[]))
    WITH CHECK (kb_id = ANY (string_to_array(current_setting('neuron.kb_ids', true), ',')::uuid[]));
```

### Transaction Execution Contract
Before querying or modifying `chunks`, `embeddings` or `document_tables`, the application evaluates `AllowedKbs` (owner grant and verified token roles) and sets:
```sql
SELECT set_config('neuron.kb_ids', 'uuid1,uuid2', true);
```
If `neuron.kb_ids` is not explicitly set in the active transaction, the RLS policy evaluates to an empty array, returning zero rows.

### Full-text candidates: `knowledge.search_text`
Under RLS, Postgres cannot use `chunks_tsv_idx` for `@@` (not leakproof). Search therefore takes its full-text candidates from `knowledge.search_text(kbs uuid[], cfg regconfig, q text, n integer)` (migration 33): a `SECURITY DEFINER` function owned by the migrator, with `search_path` pinned to `pg_catalog, pg_temp`. It filters on the bases it is given and on the `kb_scope` expression over `neuron.kb_ids`, ranks at most 10,000 matches and returns chunk ids only. Passages are then read under RLS. EXECUTE is revoked from PUBLIC and granted to the app role only; setup verifies both.

---

## 5. Worker Column Privilege Matrix

In accordance with least-privilege security design (ADR 0008 & ADR 0014), the `neuron_worker` database role is strictly partitioned from migration and application roles:

| Table | DML Privileges Granted to `neuron_worker` | Restricted Columns Granted for `UPDATE` |
| :--- | :--- | :--- |
| `knowledge.index_profiles` | `SELECT` | `status` (for re-index swap and locking) |
| `knowledge.bases` | `SELECT`, `DELETE` | `profile_id` (for re-index swap) |
| `knowledge.grants` | None | None |
| `knowledge.documents` | `SELECT`, `DELETE` | `status`, `error_code`, `parser_version`, `page_count`, `embedding_tokens`, `updated_at` |
| `knowledge.chunks` | `SELECT`, `INSERT`, `DELETE` | None (immutable once inserted) |
| `knowledge.embeddings` | `SELECT`, `INSERT`, `DELETE` | None (immutable once inserted; delete used for purge) |
| `knowledge.procrastinate_jobs` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` | Full job queue management |
