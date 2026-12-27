# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Knowledge base management for the API (ADR 0014; RAG-03.01, RAG-09.03).

Every statement filters on the bases the caller may read or write (`allowed_kbs`: their own and
those shared with their verified roles; ADR 0014 requirement 2), so a base they cannot see, a
deleted one and an unknown id are the same `knowledge_base_not_found`. A base they can see but
not change that way is `knowledge_access_denied` (403). Delete is a
tombstone: `deleted_at` hides the base and its documents from every query at once, and the purge
job, queued in the same transaction, removes them with their chunks and files (RAG-03.03).
"""

from __future__ import annotations

import builtins
import contextlib
import hashlib
import json
import uuid
from collections.abc import AsyncIterator, Callable, Collection, Sequence
from contextlib import asynccontextmanager
from typing import Any, Literal

import anyio
import psycopg
import structlog
from psycopg_pool import AsyncConnectionPool

from neuron_agent.config.settings import Settings
from neuron_agent.errors.base import (
    AppError,
    IdempotencyKeyReusedError,
    IngestionConcurrencyError,
    KnowledgeAccessDeniedError,
    KnowledgeBaseLimitError,
    KnowledgeBaseNotFoundError,
    KnowledgeDisabledError,
    KnowledgeDocumentNotFoundError,
    KnowledgePersonalRolesOffError,
    KnowledgeReindexRunningError,
    KnowledgeRoleNotShareableError,
    PersistenceError,
    UploadRefusedError,
    WorkspaceRequiredError,
)
from neuron_agent.knowledge import jobs
from neuron_agent.knowledge.authorization import (
    AllowedKbs,
    KnowledgeAuthorization,
    enter_workspace,
    hold_membership,
)
from neuron_agent.knowledge.blobs import BlobStore
from neuron_agent.knowledge.parsing import HTML, Limits, ParseError, accepted_type
from neuron_agent.knowledge.tables import FoundTable, StoredTable
from neuron_agent.observability import semconv, telemetry
from neuron_agent.observability.audit import audit
from neuron_agent.schemas.knowledge import (
    ChunkPassage,
    DocumentAccepted,
    ExportedKnowledgeBase,
    KnowledgeBase,
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeErasureResponse,
    KnowledgeGrant,
    KnowledgeLanguage,
    KnowledgeSharing,
)
from neuron_agent.security.workspaces import ENTER_WORKSPACE

_ADVISORY_LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))"

_DOCUMENT_NOT_FOUND = "knowledge document not found"

_BASE_NOT_FOUND = "knowledge base not found"

log = structlog.get_logger(__name__)

_READ, _WRITE, _ADMIN = "knowledge:read", "knowledge:write", "knowledge:admin"

_LIST = (
    "SELECT b.kb_id, b.name, b.processing, b.ts_config::text AS language, b.created_at,"
    " (SELECT count(*) FROM knowledge.documents d WHERE d.kb_id = b.kb_id"
    " AND d.deleted_at IS NULL AND d.status <> 'deleting') AS document_count,"
    # As `_ALLOWED` counts them: a personal base's roles give nobody access once a company exists.
    " b.workspace_access IS NOT NULL OR (EXISTS (SELECT 1 FROM knowledge.grants g"
    " WHERE g.kb_id = b.kb_id AND g.subject_type = 'role') AND (b.workspace_id IS NOT NULL"
    " OR NOT EXISTS (SELECT 1 FROM neuron_workspaces))) AS shared"
    " FROM knowledge.bases b"
    " WHERE b.kb_id = ANY(%s) AND b.deleted_at IS NULL ORDER BY b.created_at, b.kb_id"
)
_COUNT = "SELECT count(*) AS n FROM knowledge.bases WHERE owner_key = %s AND deleted_at IS NULL"
# A new base takes the active index profile (RAG-09.04): setup seeds one, so there is a row.
_CREATE = (
    "INSERT INTO knowledge.bases (kb_id, owner_key, name, processing, ts_config, profile_id,"
    " workspace_id) SELECT %s, %s, %s, %s, %s::regconfig, profile_id,"
    " nullif(current_setting('neuron.workspace_id', true), '')::uuid"
    " FROM knowledge.index_profiles WHERE status = 'active'"
    " RETURNING kb_id, name, processing, ts_config::text AS language, created_at"
)
_BUILDING = "SELECT 1 FROM knowledge.index_profiles WHERE status = 'building'"
_OWNER_GRANT = (
    "INSERT INTO knowledge.grants (kb_id, subject_type, subject, access, granted_by)"
    " VALUES (%s, 'owner', %s, 'admin', %s)"
)
_RENAME = (
    "UPDATE knowledge.bases SET name = %s WHERE kb_id = %s AND deleted_at IS NULL"
    " RETURNING kb_id, name, processing, ts_config::text AS language, created_at"
)
_TOMBSTONE = (
    "UPDATE knowledge.bases SET deleted_at = now()"
    " WHERE kb_id = %s AND owner_key = %s AND deleted_at IS NULL RETURNING kb_id"
)
# A base's role grants (RAG-09.03); the owner grant is not one of them.
_ROLE_GRANTS = (
    "SELECT subject AS role, access FROM knowledge.grants"
    " WHERE kb_id = %s AND subject_type = 'role' ORDER BY subject"
)
_WORKSPACE_ACCESS = "SELECT workspace_id, workspace_access FROM knowledge.bases WHERE kb_id = %s"
_ANY_COMPANY = "SELECT 1 FROM neuron_workspaces LIMIT 1"
_SHARE_WITH_WORKSPACE = "UPDATE knowledge.bases SET workspace_access = %s WHERE kb_id = %s"
# False without the knowledge tables, or while setup skips their migrations (knowledge off since
# before companies existed). Only an unreleased build could have made company bases before this
# column; they wait until knowledge is on again.
_HOLDS_COMPANIES = (
    "SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass('knowledge.bases')"
    " AND attname = 'workspace_access' AND NOT attisdropped"
)
# NO KEY: serialises grant edits and the base's delete without holding off uploads to it.
_LOCK_BASE = (
    "SELECT 1 FROM knowledge.bases WHERE kb_id = %s AND deleted_at IS NULL FOR NO KEY UPDATE"
)
_REVOKE = "DELETE FROM knowledge.grants WHERE kb_id = %s AND subject_type = 'role' AND subject = %s"
_UPSERT_GRANT = (
    "INSERT INTO knowledge.grants (kb_id, subject_type, subject, access, granted_by)"
    " VALUES (%s, 'role', %s, %s, %s) ON CONFLICT (kb_id, subject_type, subject)"
    " DO UPDATE SET access = excluded.access, granted_by = excluded.granted_by,"
    " created_at = now()"
)
_TOMBSTONE_DOCUMENTS = (
    "UPDATE knowledge.documents SET deleted_at = now(), status = 'deleting', updated_at = now()"
    " WHERE kb_id = %s AND deleted_at IS NULL"
)

# Documents are found through the bases the caller may read (`allowed_kbs`; ADR 0014
# requirement 2); a tombstoned document or base is never shown.
_DOCUMENT_FILTER = (
    " FROM knowledge.documents d JOIN knowledge.bases b USING (kb_id)"
    " WHERE d.kb_id = ANY(%(kbs)s) AND b.deleted_at IS NULL"
    " AND d.deleted_at IS NULL AND d.status <> 'deleting'"
)
_DOCUMENT_COLUMNS = (
    "SELECT d.doc_id, d.kb_id, d.title, d.mime_type, d.size_bytes, d.page_count, d.status,"
    " d.error_code, d.created_at, d.updated_at,"
    " CASE WHEN d.source_type = 'web' THEN split_part(d.source_ref, '?', 1) END AS source_url,"
    " d.fetched_at"
)
_DOCUMENT = _DOCUMENT_COLUMNS + _DOCUMENT_FILTER + " AND d.doc_id = %(doc)s"
_READABLE_DOCUMENTS = "SELECT d.doc_id" + _DOCUMENT_FILTER + " AND d.doc_id = ANY(%(docs)s)"
_FILE = (
    "SELECT d.title, d.mime_type, d.blob_key, d.sha256"
    + _DOCUMENT_FILTER
    + " AND d.doc_id = %(doc)s AND d.blob_key IS NOT NULL"  # a web page not fetched yet: 404
)
# The base's live document for a URL (RAG-10.02): adding the same page again returns it.
_BY_URL = (
    "SELECT d.doc_id, d.kb_id, d.status"
    " FROM knowledge.documents d JOIN knowledge.bases b USING (kb_id)"
    " WHERE d.kb_id = %(kb)s AND d.kb_id = ANY(%(kbs)s) AND d.source_type = 'web'"
    " AND d.source_ref = %(ref)s AND d.deleted_at IS NULL AND b.deleted_at IS NULL"
)
# Chunks are read under RLS (`neuron.kb_ids`, set to the readable bases) and only through a live,
# ready document of a readable base; a chunk id from another document is not found (RAG-03.04).
_PASSAGE = "SELECT c.chunk_id, c.ordinal, c.text, c.headings, c.page_start, c.page_end"
_CHUNK = _PASSAGE + (
    ", d.doc_id, d.kb_id FROM knowledge.chunks c JOIN knowledge.documents d ON d.doc_id = c.doc_id"
    " AND d.kb_id = c.kb_id JOIN knowledge.bases b ON b.kb_id = d.kb_id"
    " WHERE d.kb_id = ANY(%(kbs)s) AND b.deleted_at IS NULL"
    " AND d.deleted_at IS NULL AND d.status = 'ready' AND d.doc_id = %(doc)s"
    " AND c.chunk_id = %(chunk)s"
)
_NEIGHBOURS = _PASSAGE + (
    " FROM knowledge.chunks c WHERE c.doc_id = %(doc)s AND c.kb_id = %(kb)s"
    " AND c.ordinal BETWEEN %(ordinal)s - %(n)s AND %(ordinal)s + %(n)s"
    " AND c.chunk_id <> %(chunk)s ORDER BY c.ordinal"
)
_SCOPE = "SELECT set_config('neuron.kb_ids', %s, true)"
# Stored tables (RAG-11.01) are read under RLS too, and only of a live, ready document of a
# readable base: a tombstoned document's rows stay until the purge but are never shown.
_TABLE_FILTER = (
    " FROM knowledge.document_tables t JOIN knowledge.documents d ON d.doc_id = t.doc_id"
    " AND d.kb_id = t.kb_id JOIN knowledge.bases b ON b.kb_id = d.kb_id"
    " WHERE d.kb_id = ANY(%(kbs)s) AND b.deleted_at IS NULL"
    " AND d.deleted_at IS NULL AND d.status = 'ready'"
)
# Up to 10 tables, the most query words in their title, name or column names first, then newest.
# The sample decompresses a table's rows, so only the 10 chosen tables are sampled.
SAMPLE_CHARS = 60  # of a sample cell in `find_tables`
_FIND_TABLES = (
    "WITH ranked AS ("  # noqa: S608  # nosec B608 - constants only
    " SELECT t.doc_id, t.position, d.title, t.name, t.columns, t.row_count, d.updated_at,"
    " t.rows, (SELECT count(*) FROM unnest(%(words)s::text[]) w"
    " WHERE strpos(lower(d.title || ' ' || t.name || ' ' || coalesce("
    "(SELECT string_agg(elem->>'name', ' ') FROM jsonb_array_elements(t.columns) elem), '')),"
    " w) > 0) AS hits" + _TABLE_FILTER + "), chosen AS (SELECT * FROM ranked"
    " WHERE coalesce(array_length(%(words)s::text[], 1), 0) = 0 OR hits > 0"
    " ORDER BY hits DESC, updated_at DESC, doc_id, position LIMIT 10)"
    " SELECT doc_id, position, title, name, columns, row_count,"
    # Cut here: a cell may hold 128 KiB, and up to 3,000 are decoded on the event loop.
    " coalesce((SELECT jsonb_agg((SELECT jsonb_agg(CASE WHEN jsonb_typeof(c) = 'string'"
    " THEN to_jsonb(left(c #>> '{}', %(chars)s)) ELSE c END ORDER BY i)"
    " FROM jsonb_array_elements(r) WITH ORDINALITY cells(c, i)) ORDER BY n)"
    " FROM jsonb_array_elements(jsonb_path_query_array(rows, '$[0 to 2]'))"
    " WITH ORDINALITY sampled(r, n)), '[]') AS sample FROM chosen"
    " ORDER BY hits DESC, updated_at DESC, doc_id, position"
)
# The rows come as text and are decoded in a worker thread: up to 200k cells, too slow for the loop.
_TABLE = (
    "SELECT d.title, t.name, t.columns, t.rows::text AS rows"
    + _TABLE_FILTER
    + " AND t.doc_id = %(doc)s AND t.position = %(position)s"
)
# Hidden from every read path at once; the purge job, queued in the same transaction, removes it.
_TOMBSTONE_DOCUMENT = (
    "UPDATE knowledge.documents d SET deleted_at = now(), status = 'deleting', updated_at = now()"
    " FROM knowledge.bases b WHERE b.kb_id = d.kb_id AND d.kb_id = ANY(%(kbs)s)"
    " AND b.deleted_at IS NULL AND d.deleted_at IS NULL"
    " AND d.status <> 'deleting' AND d.doc_id = %(doc)s RETURNING d.doc_id"
)
# A page of one base's documents: an optional title match (`ILIKE`, the caller's text escaped)
# and status group, in one of the fixed orders below. Only these literal fragments reach the SQL.
DocumentSort = Literal["oldest", "newest", "name", "updated", "size"]
DocumentStatusGroup = Literal["processing", "ready", "failed"]
_DOCUMENT_ORDER: dict[str, str] = {
    "oldest": "d.created_at, d.doc_id",
    "newest": "d.created_at DESC, d.doc_id",
    "name": "lower(d.title), d.doc_id",
    "updated": "d.updated_at DESC, d.doc_id",
    "size": "d.size_bytes DESC, d.doc_id",
}
_STATUS_GROUP: dict[str, tuple[str, ...]] = {
    "processing": ("queued", "parsing", "embedding"),
    "ready": ("ready",),
    "failed": ("failed",),
}
_DOCUMENTS_WHERE = (
    _DOCUMENT_FILTER
    + " AND d.kb_id = %(kb)s"
    + " AND (%(title)s::text IS NULL OR d.title ILIKE %(title)s ESCAPE '\\')"
    + " AND (%(statuses)s::text[] IS NULL OR d.status = ANY(%(statuses)s))"
)
_DOCUMENT_COUNT = "SELECT count(*) AS n" + _DOCUMENTS_WHERE


def _title_pattern(query: str | None) -> str | None:
    """`ILIKE` text that matches `query` anywhere in a title, its wildcards taken literally."""
    text = (query or "").strip()
    if not text:
        return None
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


# An `Idempotency-Key` is the caller's, across bases (the index is per uploader): a replay is
# honoured only for the same base while the document and base are live. The caller's write access
# to the base is checked first.
_BY_KEY = (
    "SELECT d.doc_id, d.kb_id, d.status, d.kb_id = %(kb)s AND d.deleted_at IS NULL"
    " AND b.deleted_at IS NULL AS replayable"
    " FROM knowledge.documents d JOIN knowledge.bases b USING (kb_id)"
    " WHERE d.uploaded_by = %(owner)s AND d.idempotency_key = %(key)s"
)
_BY_SHA = (
    "SELECT d.doc_id, d.kb_id, d.status"
    " FROM knowledge.documents d JOIN knowledge.bases b USING (kb_id)"
    " WHERE d.kb_id = %(kb)s AND d.kb_id = ANY(%(kbs)s) AND d.sha256 = %(sha)s"
    " AND d.deleted_at IS NULL AND b.deleted_at IS NULL"
)
# Into a live base the caller may write only. A concurrent upload of the same content or key
# loses on the unique indexes and returns the winner's document. FOR SHARE holds off the base's
# delete until this commits, so the delete tombstones this document too, and its purge finds it.
_INSERT_DOCUMENT = (
    "INSERT INTO knowledge.documents (doc_id, kb_id, uploaded_by, title, mime_type, size_bytes,"
    " sha256, blob_key, idempotency_key, source_type, source_ref, status)"
    " SELECT %(doc)s, kb_id, %(owner)s, %(title)s, %(mime)s, %(size)s, %(sha)s, %(blob)s,"
    " %(key)s, %(source)s, %(ref)s, 'queued' FROM knowledge.bases"
    " WHERE kb_id = %(kb)s AND kb_id = ANY(%(kbs)s) AND deleted_at IS NULL FOR SHARE"
    " ON CONFLICT DO NOTHING RETURNING doc_id"
)
# Stored bytes, and the largest size (`page`) for each web page the worker has yet to store.
_BYTES = (
    " coalesce(sum(CASE WHEN d.blob_key IS NULL AND d.deleted_at IS NULL"
    " AND d.status IN ('queued', 'parsing') THEN %(page)s ELSE d.size_bytes END), 0) AS bytes"
)
_INGESTING = (
    " count(*) FILTER (WHERE d.status IN ('queued', 'parsing', 'embedding')"
    " AND d.deleted_at IS NULL AND b.deleted_at IS NULL) AS ingesting"
)
# What the uploader holds (ADR 0014 requirement 7; RAG-02.05). Bytes, documents and pages count
# every row until the purge deletes it, since its file is still stored; documents being ingested
# count while their base is live, as the worker skips the rest.
_USAGE = (
    "SELECT count(*) AS documents,"  # noqa: S608  # nosec B608 - constants only
    + _BYTES
    + ","
    " coalesce(sum(d.page_count), 0) AS pages,"
    + _INGESTING
    + " FROM knowledge.documents d JOIN knowledge.bases b USING (kb_id)"
    " WHERE d.uploaded_by = %(owner)s"
)
# The same for the company the transaction is in, whoever uploaded (ADR 0023; WS-04.01).
# With no company set, or '' left by an earlier transaction, it is NULL and takes no lock.
_COMPANY_LOCK = (
    "SELECT pg_advisory_xact_lock(hashtextextended("
    "'knowledge.workspace:' || nullif(current_setting('neuron.workspace_id', true), ''), 0))"
)
_COMPANY_USAGE = (
    "SELECT count(*) AS documents,"  # noqa: S608  # nosec B608 - constants only
    + _BYTES
    + ","
    + _INGESTING
    + " FROM knowledge.documents d JOIN knowledge.bases b USING (kb_id)"
    " WHERE b.workspace_id = nullif(current_setting('neuron.workspace_id', true), '')::uuid"
)
_UPLOAD_STATUS = {"file_too_large": 413, "empty_file": 422}

_HAND_OVER = (
    "UPDATE knowledge.bases b SET owner_key = %s"
    " WHERE b.workspace_id = %s AND b.owner_key = %s AND b.deleted_at IS NULL"
    " AND (b.workspace_access IS NOT NULL OR EXISTS (SELECT 1 FROM knowledge.grants g"
    " WHERE g.kb_id = b.kb_id AND g.subject_type = 'role'))"
    " RETURNING b.kb_id"
)
_HAND_OVER_GRANT = (
    "UPDATE knowledge.grants SET subject = %s"
    " WHERE kb_id = ANY(%s) AND subject_type = 'owner' AND subject = %s"
)
# Its own statement, so the next one sees the grants an edit it waited for committed.
_LOCK_OWNED = (
    "SELECT kb_id FROM knowledge.bases WHERE owner_key = %s AND deleted_at IS NULL"
    " ORDER BY kb_id FOR NO KEY UPDATE"
)
# Erasure (RAG-07.01): every live base of the owner and its documents are tombstoned, as one
# delete does; the purge queued for each removes rows, chunks, embeddings, grants and files.
# In a company, bases shared with others and uploads to colleagues' bases are the company's: an
# erase keeps them (ADR 0023 decision 10).
_ERASE_BASES = (
    "UPDATE knowledge.bases b SET deleted_at = now()"
    " WHERE owner_key = %s AND deleted_at IS NULL AND (workspace_id IS NULL OR"
    " (workspace_access IS NULL AND NOT EXISTS (SELECT 1 FROM knowledge.grants g"
    " WHERE g.kb_id = b.kb_id AND g.subject_type = 'role')))"
    " RETURNING kb_id"
)
_ERASE_DOCUMENTS = (
    "UPDATE knowledge.documents SET deleted_at = now(), status = 'deleting', updated_at = now()"
    " WHERE kb_id = ANY(%s) AND deleted_at IS NULL"
)
# The caller's uploads to bases shared with them (RAG-09.03): their own bases' documents are
# tombstoned with the bases just before, so these are the rest.
_ERASE_UPLOADS = (
    "UPDATE knowledge.documents d SET deleted_at = now(), status = 'deleting', updated_at = now()"
    " FROM knowledge.bases b WHERE b.kb_id = d.kb_id AND b.workspace_id IS NULL"
    " AND d.uploaded_by = %s AND d.deleted_at IS NULL"
)
# Every tombstoned upload of the caller in a live base with no purge waiting or running: those
# just erased, and any whose purge used all its attempts. A deleted base's purge removes the rest.
_UNPURGED_UPLOADS = (
    "SELECT d.doc_id FROM knowledge.documents d JOIN knowledge.bases b USING (kb_id)"
    " WHERE d.uploaded_by = %s AND d.deleted_at IS NOT NULL AND b.deleted_at IS NULL"
    " AND NOT EXISTS (SELECT 1 FROM knowledge.procrastinate_jobs j"
    " WHERE j.task_name = 'purge_document' AND j.args->>'doc_id' = d.doc_id::text"
    " AND j.status IN ('todo', 'doing'))"
)
# Every tombstoned base of the owner with no purge waiting or running: those just erased, and
# any whose earlier purge used all its attempts, so a repeated erase finishes what one left.
_UNPURGED_BASES = (
    "SELECT b.kb_id FROM knowledge.bases b WHERE b.owner_key = %s AND b.deleted_at IS NOT NULL"
    " AND NOT EXISTS (SELECT 1 FROM knowledge.procrastinate_jobs j"
    " WHERE j.task_name = 'purge_knowledge_base' AND j.args->>'kb_id' = b.kb_id::text"
    " AND j.status IN ('todo', 'doing'))"
)
# Anything of the owner's still to purge. In a company, what the erase left live is what it keeps.
_STORED = (
    "SELECT EXISTS (SELECT 1 FROM knowledge.bases WHERE owner_key = %(owner)s"
    " AND (workspace_id IS NULL OR deleted_at IS NOT NULL))"
    " OR EXISTS (SELECT 1 FROM knowledge.documents d JOIN knowledge.bases b USING (kb_id)"
    " WHERE d.uploaded_by = %(owner)s"
    " AND (b.workspace_id IS NULL OR d.deleted_at IS NOT NULL)) AS stored"
)
# The company's bases that are shared: everyone else's stay out of its export.
_SHARED = (
    "SELECT b.kb_id FROM knowledge.bases b WHERE b.deleted_at IS NULL"
    " AND b.workspace_id = nullif(current_setting('neuron.workspace_id', true), '')::uuid"
    " AND (b.workspace_access IS NOT NULL OR EXISTS (SELECT 1 FROM knowledge.grants g"
    " WHERE g.kb_id = b.kb_id AND g.subject_type = 'role'))"
)
_EXPORT_DOCUMENTS = _DOCUMENT_COLUMNS + _DOCUMENT_FILTER + " ORDER BY d.created_at, d.doc_id"


def _require(allowed: AllowedKbs, kb_id: uuid.UUID, needed: frozenset[uuid.UUID]) -> None:
    """`404` for a base the caller cannot see; `403` for one they see without this access."""
    if kb_id not in allowed.read:
        raise KnowledgeBaseNotFoundError(_BASE_NOT_FOUND)
    if kb_id not in needed:
        raise KnowledgeAccessDeniedError("knowledge base access denied")


def _access(allowed: AllowedKbs, kb_id: uuid.UUID) -> Literal["owner", "admin", "write", "read"]:
    """The caller's strongest access to a base they can see."""
    if kb_id in allowed.owned:
        return "owner"
    if kb_id in allowed.admin:
        return "admin"
    return "write" if kb_id in allowed.write else "read"


async def _workspace_access(
    conn: psycopg.AsyncConnection[Any], kb_id: uuid.UUID
) -> tuple[uuid.UUID | None, Literal["read", "write"] | None]:
    """The base's company, and what everyone there may do with it."""
    [row] = await (await conn.execute(_WORKSPACE_ACCESS, (kb_id,))).fetchall()
    return row["workspace_id"], row["workspace_access"]


async def _roles_count(conn: psycopg.AsyncConnection[Any], place: uuid.UUID | None) -> bool:
    """Whether role grants on a base of this company, or a personal one, give anyone access
    (`_ALLOWED` in `authorization.py`)."""
    return place is not None or await (await conn.execute(_ANY_COMPANY)).fetchone() is None


def _accepted(row: dict[str, Any]) -> DocumentAccepted:
    return DocumentAccepted(
        doc_id=row["doc_id"],
        kb_id=row["kb_id"],
        status=row["status"],
        status_url=f"/v1/knowledge/documents/{row['doc_id']}",
    )


async def _once(data: bytes) -> AsyncIterator[bytes]:
    yield data


class KnowledgeBases:
    def __init__(
        self,
        settings: Settings,
        pool: Callable[[], AsyncConnectionPool[Any] | None],
        blobs: Callable[[], BlobStore] | None = None,
    ) -> None:
        self._settings = settings
        self._pool = pool
        self._blobs = blobs

    @asynccontextmanager
    async def _transaction(self, owner_key: str) -> AsyncIterator[psycopg.AsyncConnection[Any]]:
        if not self._settings.knowledge_enabled:
            raise KnowledgeDisabledError("knowledge is not enabled")
        pool = self._pool()
        if pool is None:
            raise PersistenceError("knowledge needs the Postgres pool")
        try:
            async with pool.connection() as conn, conn.transaction():
                if self._settings.workspaces_enabled:
                    await enter_workspace(conn, owner_key)
                yield conn
        except psycopg.Error as exc:
            log.warning("knowledge_operation_failed", error_type=type(exc).__name__)
            raise PersistenceError("knowledge persistence failed") from exc

    async def list(
        self, owner_key: str, roles: frozenset[str] = frozenset()
    ) -> list[KnowledgeBase]:
        async with self._transaction(owner_key) as conn:
            allowed = await KnowledgeAuthorization.allowed_kbs(conn, owner_key, roles)
            cursor = await conn.execute(_LIST, (list(allowed.read),))
            bases = [
                KnowledgeBase(**row, access=_access(allowed, row["kb_id"]))
                for row in await cursor.fetchall()
            ]
        self._audit("knowledge_bases_read", owner_key, _READ, count=len(bases))
        return bases

    async def any_readable(self, owner_key: str, roles: frozenset[str] = frozenset()) -> bool:
        """Whether the caller can read any base, their own or shared with them."""
        async with self._transaction(owner_key) as conn:
            return bool((await KnowledgeAuthorization.allowed_kbs(conn, owner_key, roles)).read)

    async def create(
        self, owner_key: str, name: str, processing: str, language: KnowledgeLanguage = "simple"
    ) -> KnowledgeBase:
        async with self._transaction(owner_key) as conn:
            # Serialises one owner's creates, so concurrent requests cannot pass the limit.
            await conn.execute(
                _ADVISORY_LOCK_SQL,
                (f"knowledge.bases:{owner_key}",),
            )
            cursor = await conn.execute(_COUNT, (owner_key,))
            row = await cursor.fetchone()
            if row is not None and row["n"] >= self._settings.knowledge_max_bases_per_user:
                raise KnowledgeBaseLimitError("knowledge base limit reached")
            cursor = await conn.execute(
                _CREATE, (uuid.uuid4(), owner_key, name, processing, language)
            )
            created = await cursor.fetchone()
            assert created is not None  # nosec B101
            await conn.execute(_OWNER_GRANT, (created["kb_id"], owner_key, owner_key))
            # After the insert, which waits for a `reindex start` that has the table locked.
            if processing == "self_hosted" and await self._hosted_reindex(conn):
                raise KnowledgeReindexRunningError("a re-index to a hosted model is running")
        base = KnowledgeBase(**created, access="owner")
        self._audit("knowledge_base_created", owner_key, _WRITE, base.kb_id)
        return base

    async def _hosted_reindex(self, conn: psycopg.AsyncConnection[Any]) -> bool:
        """Whether every base is being re-indexed for a hosted model. A self-hosted base added
        meanwhile may not go there, which would end the re-index for everyone."""
        target = self._settings.knowledge_reindex_settings()
        if target and target.knowledge_embedding_locality_effective == "self_hosted":
            return False
        return await (await conn.execute(_BUILDING)).fetchone() is not None

    async def rename(
        self, owner_key: str, kb_id: uuid.UUID, name: str, roles: frozenset[str] = frozenset()
    ) -> KnowledgeBase:
        """Rename a base the caller administers (its owner, or an `admin` role grant)."""
        async with self._transaction(owner_key) as conn:
            allowed = await KnowledgeAuthorization.allowed_kbs(conn, owner_key, roles)
            _require(allowed, kb_id, allowed.admin)
            cursor = await conn.execute(_RENAME, (name, kb_id))
            row = await cursor.fetchone()
        if row is None:
            raise KnowledgeBaseNotFoundError(_BASE_NOT_FOUND)
        self._audit("knowledge_base_renamed", owner_key, _WRITE, kb_id)
        return KnowledgeBase(**row, access=_access(allowed, kb_id))

    async def grants(
        self, owner_key: str, kb_id: uuid.UUID, roles: frozenset[str] = frozenset()
    ) -> KnowledgeSharing:
        """Who a base is shared with, for those who administer it."""
        async with self._transaction(owner_key) as conn:
            allowed = await KnowledgeAuthorization.allowed_kbs(conn, owner_key, roles)
            _require(allowed, kb_id, allowed.admin)
            cursor = await conn.execute(_ROLE_GRANTS, (kb_id,))
            grants = [KnowledgeGrant(**row) for row in await cursor.fetchall()]
            place, everyone = await _workspace_access(conn, kb_id)
            active = await _roles_count(conn, place)
        return KnowledgeSharing(grants=grants, workspace=everyone, roles_active=active)

    async def set_grants(
        self,
        owner_key: str,
        kb_id: uuid.UUID,
        grants: Sequence[KnowledgeGrant],
        roles: frozenset[str] = frozenset(),
        workspace: Literal["read", "write", "none"] | None = None,
    ) -> KnowledgeSharing:
        """Replace a base's role grants, and what everyone in its company may do unless
        `workspace` is None. Each change is audited with its role and access level (`none` for a
        revoke) and counts from the next request (`allowed_kbs`)."""
        async with self._transaction(owner_key) as conn:
            if self._settings.workspaces_enabled:
                # Else a member being removed could share a base `hand_over` has passed by.
                await hold_membership(conn, owner_key)
            # Locked before the access check, so an edit that revoked the caller's admin access
            # while this one waited is seen.
            await conn.execute(_LOCK_BASE, (kb_id,))
            allowed = await KnowledgeAuthorization.allowed_kbs(conn, owner_key, roles)
            _require(allowed, kb_id, allowed.admin)
            if any(g.role not in self._settings.knowledge_sharing_roles for g in grants):
                raise KnowledgeRoleNotShareableError("the role is not in the sharing list")
            place, everyone = await _workspace_access(conn, kb_id)
            if workspace in ("read", "write") and place is None:
                raise WorkspaceRequiredError("a personal base has no company to share with")
            shared = workspace is not None and workspace != (everyone or "none")
            if shared:
                everyone = None if workspace == "none" else workspace
                await conn.execute(_SHARE_WITH_WORKSPACE, (everyone, kb_id))
            cursor = await conn.execute(_ROLE_GRANTS, (kb_id,))
            before = {row["role"]: row["access"] for row in await cursor.fetchall()}
            after = {grant.role: grant.access for grant in grants}
            changes = [(role, "none") for role in sorted(before.keys() - after.keys())]
            changes += [(r, a) for r, a in sorted(after.items()) if before.get(r) != a]
            active = await _roles_count(conn, place)
            if not active and any(access != "none" for _, access in changes):
                raise KnowledgePersonalRolesOffError("roles of a personal base do not count")
            for role, access in changes:
                if access == "none":
                    await conn.execute(_REVOKE, (kb_id, role))
                else:
                    await conn.execute(_UPSERT_GRANT, (kb_id, role, access, owner_key))
        for role, access in changes:
            self._audit(
                "knowledge_grant_changed", owner_key, _ADMIN, kb_id, role=role, access=access
            )
        if shared:
            self._audit(
                "knowledge_workspace_access_changed", owner_key, _ADMIN, kb_id, access=workspace
            )
        return KnowledgeSharing(
            grants=[KnowledgeGrant(role=r, access=a) for r, a in sorted(after.items())],
            workspace=everyone,
            roles_active=active,
        )

    async def delete(
        self, owner_key: str, kb_id: uuid.UUID, roles: frozenset[str] = frozenset()
    ) -> None:
        """Tombstone the base and its documents and queue its purge; a second delete finds
        nothing to delete. Only the owner may delete a base, even with an `admin` role grant."""
        async with self._transaction(owner_key) as conn:
            allowed = await KnowledgeAuthorization.allowed_kbs(conn, owner_key, roles)
            _require(allowed, kb_id, allowed.owned)
            cursor = await conn.execute(_TOMBSTONE, (kb_id, owner_key))
            if await cursor.fetchone() is None:
                raise KnowledgeBaseNotFoundError(_BASE_NOT_FOUND)
            await conn.execute(_TOMBSTONE_DOCUMENTS, (kb_id,))
            await jobs.defer(conn, jobs.Task.PURGE_KNOWLEDGE_BASE, kb_id=kb_id)
        self._audit("knowledge_base_deleted", owner_key, _WRITE, kb_id)

    async def check_upload(
        self,
        owner_key: str,
        kb_id: uuid.UUID,
        idempotency_key: str | None,
        roles: frozenset[str] = frozenset(),
    ) -> DocumentAccepted | None:
        """Before the body is read: the first document of a repeated `Idempotency-Key`, or None
        when the upload may go ahead. `404` unless the caller can see the live base, `403` unless
        they may write to it."""
        async with self._transaction(owner_key) as conn:
            allowed = await KnowledgeAuthorization.allowed_kbs(conn, owner_key, roles)
            _require(allowed, kb_id, allowed.write)
            if idempotency_key is not None:
                cursor = await conn.execute(
                    _BY_KEY, {"kb": kb_id, "owner": owner_key, "key": idempotency_key}
                )
                if (row := await cursor.fetchone()) is not None:
                    if not row["replayable"]:
                        raise IdempotencyKeyReusedError("idempotency key reused")
                    return _accepted(row)
        return None

    async def upload(
        self,
        owner_key: str,
        kb_id: uuid.UUID,
        *,
        data: bytes,
        claimed_type: str,
        title: str,
        idempotency_key: str | None,
        roles: frozenset[str] = frozenset(),
    ) -> DocumentAccepted:
        """Check the file, store it and queue its ingestion, or return the base's existing copy.

        A refused file stores nothing. The document row and its job commit together; if they do
        not, the stored file is deleted.
        """
        attributes: dict[str, str | int] = {
            semconv.NEURON_KNOWLEDGE_KB_ID: str(kb_id),
            semconv.NEURON_KNOWLEDGE_BYTES: len(data),
        }
        # Ids, the size and the outcome: never the title (the file name) or the content.
        with telemetry.start_span(semconv.KNOWLEDGE_UPLOAD_SPAN, attributes=attributes) as span:
            try:
                accepted = await self._upload(
                    owner_key, roles, kb_id, data, claimed_type, title, idempotency_key
                )
            except Exception as exc:
                code = exc.context.code if isinstance(exc, AppError) else "upload_failed"
                telemetry.record_error(span, code)
                raise
            span.set_attribute(semconv.NEURON_KNOWLEDGE_DOC_ID, str(accepted.doc_id))
            span.set_attribute(semconv.NEURON_OUTCOME, accepted.status)
        return accepted

    async def _upload(
        self,
        owner_key: str,
        roles: frozenset[str],
        kb_id: uuid.UUID,
        data: bytes,
        claimed_type: str,
        title: str,
        idempotency_key: str | None,
    ) -> DocumentAccepted:
        limits = Limits.from_settings(self._settings)
        try:
            media_type = await anyio.to_thread.run_sync(accepted_type, data, claimed_type, limits)
        except ParseError as exc:
            raise UploadRefusedError(exc.code, _UPLOAD_STATUS.get(exc.code, 415)) from None
        # Off the event loop: hashing a large upload would stall every stream on the process.
        sha256 = await anyio.to_thread.run_sync(lambda: hashlib.sha256(data).hexdigest())
        if (
            existing := await self._existing(owner_key, roles, kb_id, sha256, idempotency_key)
        ) is not None:
            return existing
        async with self._transaction(owner_key) as conn:
            await self._check_quota(conn, owner_key, len(data), final=False)
        assert self._blobs is not None  # nosec B101 - wired with knowledge on
        blobs = self._blobs()
        blob = await blobs.put(_once(data), max_bytes=limits.max_bytes)
        doc_id, queued = uuid.uuid4(), False
        try:
            async with self._transaction(owner_key) as conn:
                # Again under the owner's lock, so concurrent uploads cannot pass a quota together.
                await conn.execute(
                    _ADVISORY_LOCK_SQL,
                    (f"knowledge.documents:{owner_key}",),
                )
                waiting = await self._check_quota(conn, owner_key, blob.size, final=True)
                allowed = await KnowledgeAuthorization.allowed_kbs(conn, owner_key, roles)
                cursor = await conn.execute(
                    _INSERT_DOCUMENT,
                    {
                        "doc": doc_id,
                        "owner": owner_key,
                        "title": title,
                        "mime": media_type,
                        "size": blob.size,
                        "sha": blob.sha256,
                        "blob": blob.key,
                        "key": idempotency_key,
                        "source": "upload",
                        "ref": None,
                        "kb": kb_id,
                        "kbs": [*allowed.write],
                    },
                )
                if await cursor.fetchone() is not None:
                    await jobs.defer(
                        conn, jobs.Task.INGEST_DOCUMENT, waiting=waiting, doc_id=doc_id
                    )
                    queued = True
        finally:
            if not queued:
                # Also when the request is cancelled: an orphan blob, never a lost error.
                with anyio.CancelScope(shield=True), contextlib.suppress(Exception):
                    await blobs.delete(blob.key)
        if not queued:
            # Lost a race on the same content or key, or the base was deleted meanwhile.
            log.info("knowledge_upload_not_inserted", kb_id=str(kb_id))
            existing = await self._existing(owner_key, roles, kb_id, sha256, idempotency_key)
            if existing is None:
                raise KnowledgeBaseNotFoundError(_BASE_NOT_FOUND)
            return existing
        self._audit(
            "knowledge_document_uploaded", owner_key, _WRITE, doc_id, resource="knowledge_document"
        )
        return _accepted({"doc_id": doc_id, "kb_id": kb_id, "status": "queued"})

    async def add_web_page(
        self,
        owner_key: str,
        kb_id: uuid.UUID,
        *,
        url: str,
        title: str,
        idempotency_key: str | None,
        roles: frozenset[str] = frozenset(),
    ) -> DocumentAccepted:
        """Queue a public web page for the worker to fetch and ingest (RAG-10.02); `202`.

        `url` has passed `validate_safe_url`. A repeated `Idempotency-Key` returns the first
        document, and a URL already in the base returns that document. Nothing is fetched here:
        until the page is stored it counts as the largest one, so it cannot pass a quota later.
        """
        if (
            replay := await self.check_upload(owner_key, kb_id, idempotency_key, roles)
        ) is not None:
            return replay
        doc_id = uuid.uuid4()
        async with self._transaction(owner_key) as conn:
            await conn.execute(
                _ADVISORY_LOCK_SQL,
                (f"knowledge.documents:{owner_key}",),
            )
            allowed = await KnowledgeAuthorization.allowed_kbs(conn, owner_key, roles)
            params = {"kb": kb_id, "kbs": [*allowed.write], "ref": url}
            if (row := await (await conn.execute(_BY_URL, params)).fetchone()) is not None:
                return _accepted(row)
            waiting = await self._check_quota(
                conn, owner_key, self._settings.knowledge_parse_max_bytes, final=True
            )
            cursor = await conn.execute(
                _INSERT_DOCUMENT,
                {
                    **params,
                    "doc": doc_id,
                    "owner": owner_key,
                    "title": title,
                    "mime": HTML,
                    "size": 0,
                    "sha": None,
                    "blob": None,
                    "key": idempotency_key,
                    "source": "web",
                },
            )
            inserted = await cursor.fetchone() is not None
            if inserted:
                await jobs.defer(conn, jobs.Task.INGEST_DOCUMENT, waiting=waiting, doc_id=doc_id)
        if not inserted:  # lost a race on the same key or URL, or the base was deleted meanwhile
            if (
                replay := await self.check_upload(owner_key, kb_id, idempotency_key, roles)
            ) is not None:
                return replay
            async with self._transaction(owner_key) as conn:
                allowed = await KnowledgeAuthorization.allowed_kbs(conn, owner_key, roles)
                params = {"kb": kb_id, "kbs": [*allowed.write], "ref": url}
                row = await (await conn.execute(_BY_URL, params)).fetchone()
            if row is None:
                raise KnowledgeBaseNotFoundError(_BASE_NOT_FOUND)
            return _accepted(row)
        self._audit(
            "knowledge_web_page_added", owner_key, _WRITE, doc_id, resource="knowledge_document"
        )
        return _accepted({"doc_id": doc_id, "kb_id": kb_id, "status": "queued"})

    async def company_usage(self, member_key: str) -> tuple[int, int]:
        """The documents and stored bytes that count against the member's company."""
        async with self._transaction(member_key) as conn:
            usage = await (await conn.execute(_COMPANY_USAGE, {"page": 0})).fetchone()
        assert usage is not None  # nosec B101 - an aggregate always returns a row
        return int(usage["documents"]), int(usage["bytes"])

    async def _check_quota(
        self, conn: psycopg.AsyncConnection[Any], owner_key: str, size: int, *, final: bool
    ) -> int:
        """Refuse an upload of `size` bytes that would take them, or their company, past a quota.

        Returns how many documents they, or their company, have being ingested already.
        """
        settings = self._settings
        page = settings.knowledge_parse_max_bytes
        cursor = await conn.execute(_USAGE, {"owner": owner_key, "page": page})
        usage = await cursor.fetchone()
        assert usage is not None  # nosec B101 - an aggregate always returns a row
        if usage["documents"] >= settings.knowledge_max_documents_per_user:
            raise UploadRefusedError("document_quota_exceeded", 413)
        if usage["bytes"] + size > settings.knowledge_max_bytes_per_user:
            raise UploadRefusedError("byte_quota_exceeded", 413)
        if usage["pages"] >= settings.knowledge_max_pages_per_user:
            raise UploadRefusedError("page_quota_exceeded", 413)
        if usage["ingesting"] >= settings.knowledge_max_ingesting_per_user:
            raise IngestionConcurrencyError("too many documents being ingested")
        waiting = int(usage["ingesting"])
        if not settings.workspaces_enabled:
            return waiting
        if final:  # until the transaction ends, so colleagues cannot pass a limit together
            await conn.execute(_COMPANY_LOCK)
        # Counts nothing in a personal workspace.
        usage = await (await conn.execute(_COMPANY_USAGE, {"page": page})).fetchone()
        assert usage is not None  # nosec B101 - as above
        if usage["documents"] >= settings.workspace_max_documents:
            raise UploadRefusedError("workspace_document_quota_exceeded", 413)
        if usage["bytes"] + size > settings.workspace_max_bytes:
            raise UploadRefusedError("workspace_byte_quota_exceeded", 413)
        return max(waiting, int(usage["ingesting"]))

    async def _existing(
        self,
        owner_key: str,
        roles: frozenset[str],
        kb_id: uuid.UUID,
        sha256: str,
        idempotency_key: str | None,
    ) -> DocumentAccepted | None:
        replay = await self.check_upload(owner_key, kb_id, idempotency_key, roles)
        if replay is not None:
            return replay
        async with self._transaction(owner_key) as conn:
            allowed = await KnowledgeAuthorization.allowed_kbs(conn, owner_key, roles)
            cursor = await conn.execute(
                _BY_SHA, {"kb": kb_id, "kbs": [*allowed.write], "sha": sha256}
            )
            row = await cursor.fetchone()
        return _accepted(row) if row is not None else None

    async def documents(
        self,
        owner_key: str,
        kb_id: uuid.UUID,
        *,
        limit: int,
        offset: int,
        roles: frozenset[str] = frozenset(),
        query: str | None = None,
        status: DocumentStatusGroup | None = None,
        sort: DocumentSort = "oldest",
    ) -> tuple[Sequence[KnowledgeDocument], int]:
        """A page of a readable base's documents and the total that match; any other base is
        `404`. `query` matches titles, `status` a status group, and `sort` picks the order."""
        page = (
            _DOCUMENT_COLUMNS
            + _DOCUMENTS_WHERE
            + f" ORDER BY {_DOCUMENT_ORDER[sort]} LIMIT %(limit)s OFFSET %(offset)s"
        )
        async with self._transaction(owner_key) as conn:
            kbs = await self._readable(conn, owner_key, roles)
            if kb_id not in kbs:
                raise KnowledgeBaseNotFoundError(_BASE_NOT_FOUND)
            params = {
                "kbs": kbs,
                "kb": kb_id,
                "title": _title_pattern(query),
                "statuses": list(_STATUS_GROUP[status]) if status else None,
            }
            cursor = await conn.execute(
                page,  # nosec B608 - the order is one of the fixed fragments above
                {**params, "limit": limit, "offset": offset},
            )
            documents = [KnowledgeDocument(**row) for row in await cursor.fetchall()]
            cursor = await conn.execute(_DOCUMENT_COUNT, params)
            total = await cursor.fetchone()
        self._audit("knowledge_documents_read", owner_key, _READ, kb_id, count=len(documents))
        return documents, int(total["n"]) if total else 0

    async def document(
        self, owner_key: str, doc_id: uuid.UUID, roles: frozenset[str] = frozenset()
    ) -> KnowledgeDocument:
        """One document of a readable base; any other id is `404`."""
        async with self._transaction(owner_key) as conn:
            kbs = await self._readable(conn, owner_key, roles)
            cursor = await conn.execute(_DOCUMENT, {"kbs": kbs, "doc": doc_id})
            row = await cursor.fetchone()
        if row is None:
            raise KnowledgeDocumentNotFoundError(_DOCUMENT_NOT_FOUND)
        return KnowledgeDocument(**row)

    async def chunk(
        self,
        owner_key: str,
        doc_id: uuid.UUID,
        chunk_id: uuid.UUID,
        *,
        neighbours: int = 0,
        roles: frozenset[str] = frozenset(),
    ) -> KnowledgeChunk:
        """A chunk of a ready document of a readable base, with up to `neighbours` chunks on
        each side; access is checked on every call, and any other id is `404`."""
        async with self._transaction(owner_key) as conn:
            kbs = await self._readable(conn, owner_key, roles)
            await conn.execute(_SCOPE, (",".join(map(str, kbs)),))
            params = {"kbs": kbs, "doc": doc_id, "chunk": chunk_id}
            row = await (await conn.execute(_CHUNK, params)).fetchone()
            if row is None:
                raise KnowledgeDocumentNotFoundError("knowledge chunk not found")
            nearby: list[dict[str, Any]] = []
            if neighbours:
                params.update(kb=row["kb_id"], ordinal=row["ordinal"], n=neighbours)
                nearby = await (await conn.execute(_NEIGHBOURS, params)).fetchall()
        self._audit("knowledge_chunk_read", owner_key, _READ, doc_id, resource="knowledge_document")
        return KnowledgeChunk(**row, neighbours=[ChunkPassage(**n) for n in nearby])

    async def file(
        self, owner_key: str, doc_id: uuid.UUID, roles: frozenset[str] = frozenset()
    ) -> tuple[str, str, bytes]:
        """A readable document's title, stored media type and original bytes; any other id is
        `404`. The bytes are checked against the SHA-256 recorded at upload."""
        async with self._transaction(owner_key) as conn:
            kbs = await self._readable(conn, owner_key, roles)
            row = await (await conn.execute(_FILE, {"kbs": kbs, "doc": doc_id})).fetchone()
        if row is None:
            raise KnowledgeDocumentNotFoundError(_DOCUMENT_NOT_FOUND)
        assert self._blobs is not None  # nosec B101 - wired with knowledge on
        data = await self._blobs().get(row["blob_key"], row["sha256"])
        self._audit(
            "knowledge_document_downloaded", owner_key, _READ, doc_id, resource="knowledge_document"
        )
        return row["title"], row["mime_type"], data

    async def delete_document(
        self, owner_key: str, doc_id: uuid.UUID, roles: frozenset[str] = frozenset()
    ) -> None:
        """Tombstone a document of a writable base and queue its purge; a second delete finds
        nothing to delete (`404`) and queues nothing. A document the caller may only read is
        `403`."""
        async with self._transaction(owner_key) as conn:
            allowed = await KnowledgeAuthorization.allowed_kbs(conn, owner_key, roles)
            cursor = await conn.execute(
                _TOMBSTONE_DOCUMENT, {"kbs": [*allowed.write], "doc": doc_id}
            )
            if await cursor.fetchone() is None:
                cursor = await conn.execute(_DOCUMENT, {"kbs": [*allowed.read], "doc": doc_id})
                if await cursor.fetchone() is not None:
                    raise KnowledgeAccessDeniedError("knowledge base access denied")
                raise KnowledgeDocumentNotFoundError(_DOCUMENT_NOT_FOUND)
            await jobs.defer(conn, jobs.Task.PURGE_DOCUMENT, doc_id=doc_id)
        self._audit(
            "knowledge_document_deleted", owner_key, _WRITE, doc_id, resource="knowledge_document"
        )

    async def export(self, owner_key: str) -> builtins.list[ExportedKnowledgeBase]:
        """The owner's live bases with their live documents' metadata, oldest first (RAG-07.01).

        Bounded by the per-user base and document limits; no file contents.
        """
        async with self._transaction(owner_key) as conn:
            allowed = await KnowledgeAuthorization.allowed_kbs(conn, owner_key)
            return await self._exported(conn, allowed, allowed.owned)

    async def export_company(
        self, member_key: str, roles: frozenset[str]
    ) -> tuple[builtins.list[ExportedKnowledgeBase], int]:
        """The company's shared bases the caller can read, as in `export`, and how many are shared
        only with roles they do not have. Nobody's unshared base counts (ADR 0023 decision 7)."""
        async with self._transaction(member_key) as conn:
            allowed = await KnowledgeAuthorization.allowed_kbs(conn, member_key, roles)
            cursor = await conn.execute(_SHARED)
            shared = {row["kb_id"] for row in await cursor.fetchall()}
            bases = await self._exported(conn, allowed, allowed.read & shared)
        return bases, len(shared - allowed.read)

    @staticmethod
    async def _exported(
        conn: psycopg.AsyncConnection[Any], allowed: AllowedKbs, chosen: frozenset[uuid.UUID]
    ) -> builtins.list[ExportedKnowledgeBase]:
        kbs = [*chosen]
        cursor = await conn.execute(_LIST, (kbs,))
        bases = await cursor.fetchall()
        cursor = await conn.execute(_EXPORT_DOCUMENTS, {"kbs": kbs})
        documents: dict[uuid.UUID, builtins.list[KnowledgeDocument]] = {kb: [] for kb in kbs}
        for row in await cursor.fetchall():
            documents[row["kb_id"]].append(KnowledgeDocument(**row))
        return [
            ExportedKnowledgeBase(
                **base, access=_access(allowed, base["kb_id"]), documents=documents[base["kb_id"]]
            )
            for base in bases
        ]

    async def erase(self, owner_key: str) -> KnowledgeErasureResponse:
        """Tombstone all of the owner's bases and documents, and their uploads to bases shared
        with them, and queue their purge (RAG-07.01, RAG-09.03). Members' uploads to the owner's
        bases go with those bases. In a company, the owner's shared bases and uploads to
        colleagues' bases stay.

        Idempotent: a repeat tombstones nothing new, re-queues the purge of any base or upload
        whose purge is no longer waiting or running, and reports `purge_pending` until nothing is
        stored.
        Queued ingest jobs stay in the queue: they carry ids only, and the worker skips a
        tombstoned or purged document.
        """
        async with self._transaction(owner_key) as conn:
            # Serialises with the owner's creates and uploads (also to shared bases), so none
            # lands between tombstone and check. Create takes only the first lock, upload only
            # the second, so the order cannot deadlock.
            for lock in ("knowledge.bases", "knowledge.documents"):
                await conn.execute(
                    _ADVISORY_LOCK_SQL,
                    (f"{lock}:{owner_key}",),
                )
            await conn.execute(_LOCK_OWNED, (owner_key,))
            cursor = await conn.execute(_ERASE_BASES, (owner_key,))
            erased = [row["kb_id"] for row in await cursor.fetchall()]
            cursor = await conn.execute(_ERASE_DOCUMENTS, (erased,))
            documents = cursor.rowcount
            cursor = await conn.execute(_ERASE_UPLOADS, (owner_key,))
            documents += cursor.rowcount
            cursor = await conn.execute(_UNPURGED_UPLOADS, (owner_key,))
            for row in await cursor.fetchall():
                await jobs.defer(conn, jobs.Task.PURGE_DOCUMENT, doc_id=row["doc_id"])
            cursor = await conn.execute(_UNPURGED_BASES, (owner_key,))
            for row in await cursor.fetchall():
                await jobs.defer(conn, jobs.Task.PURGE_KNOWLEDGE_BASE, kb_id=row["kb_id"])
            cursor = await conn.execute(_STORED, {"owner": owner_key})
            stored = await cursor.fetchone()
        self._audit("knowledge_erased", owner_key, "data:erase", count=len(erased))
        return KnowledgeErasureResponse(
            erased_base_count=len(erased),
            erased_document_count=documents,
            purge_pending=stored is not None and bool(stored["stored"]),
        )

    @staticmethod
    async def hand_over(
        conn: psycopg.AsyncConnection[Any], workspace_id: uuid.UUID, leaver: str, heir: str
    ) -> builtins.list[uuid.UUID]:
        """Pass a leaving member's shared bases, with the owner grant, to `heir`; both are member
        keys (ADR 0023 decision 9). Runs in the transaction that removes the member. Unshared
        bases stay theirs until the clean-up. Also done while knowledge is switched off, as the
        bases are still stored; tables that never had companies' bases have nothing to pass on."""
        if await (await conn.execute(_HOLDS_COMPANIES)).fetchone() is None:
            return []
        await conn.execute(ENTER_WORKSPACE, (str(workspace_id),))
        # Every base of theirs is locked before the grants are read, so a grant being made is seen.
        await conn.execute(_LOCK_OWNED, (leaver,))
        rows = await (await conn.execute(_HAND_OVER, (heir, workspace_id, leaver))).fetchall()
        bases = [row["kb_id"] for row in rows]
        await conn.execute(_HAND_OVER_GRANT, (heir, bases, leaver))
        return bases

    async def find_tables(
        self,
        owner_key: str,
        words: Sequence[str],
        *,
        kb_ids: Collection[uuid.UUID] | None = None,
        roles: frozenset[str] = frozenset(),
    ) -> builtins.list[FoundTable]:
        """Up to 10 tables of the readable bases (narrowed to `kb_ids`), best match first."""
        words = [w.lower()[:50] for w in words if w.strip() and "\x00" not in w][:10]
        async with self._transaction(owner_key) as conn:
            kbs = await self._readable(conn, owner_key, roles, kb_ids)
            await conn.execute(_SCOPE, (",".join(map(str, kbs)),))
            rows = await (
                await conn.execute(
                    _FIND_TABLES, {"kbs": kbs, "words": [*words], "chars": SAMPLE_CHARS}
                )
            ).fetchall()
        return [FoundTable(**row) for row in rows]

    async def table(
        self,
        owner_key: str,
        doc_id: uuid.UUID,
        position: int,
        *,
        kb_ids: Collection[uuid.UUID] | None = None,
        roles: frozenset[str] = frozenset(),
    ) -> StoredTable:
        """One table of a readable base; access is checked on every call, and else `404`."""
        async with self._transaction(owner_key) as conn:
            kbs = await self._readable(conn, owner_key, roles, kb_ids)
            await conn.execute(_SCOPE, (",".join(map(str, kbs)),))
            params = {"kbs": kbs, "doc": doc_id, "position": position}
            row = await (await conn.execute(_TABLE, params)).fetchone()
        if row is None:
            raise KnowledgeDocumentNotFoundError("knowledge table not found")
        self._audit("knowledge_table_read", owner_key, _READ, doc_id, resource="knowledge_document")
        return StoredTable(
            **{**row, "rows": await anyio.to_thread.run_sync(json.loads, row["rows"])}
        )

    async def readable_documents(
        self,
        owner_key: str,
        doc_ids: Collection[uuid.UUID],
        roles: frozenset[str] = frozenset(),
    ) -> frozenset[uuid.UUID]:
        """Those of `doc_ids` that are live documents of a base the caller may read now."""
        async with self._transaction(owner_key) as conn:
            kbs = await self._readable(conn, owner_key, roles)
            params = {"kbs": kbs, "docs": [*doc_ids]}
            rows = await (await conn.execute(_READABLE_DOCUMENTS, params)).fetchall()
        return frozenset(row["doc_id"] for row in rows)

    @staticmethod
    async def _readable(
        conn: psycopg.AsyncConnection[Any],
        owner_key: str,
        roles: frozenset[str],
        kb_ids: Collection[uuid.UUID] | None = None,
    ) -> Sequence[uuid.UUID]:
        """The bases the caller may read, narrowed to `kb_ids` (never widened)."""
        allowed = await KnowledgeAuthorization.allowed_kbs(conn, owner_key, roles)
        return [kb for kb in allowed.read if kb_ids is None or kb in kb_ids]

    def _audit(
        self,
        event: str,
        owner_key: str,
        action: str,
        kb_id: uuid.UUID | None = None,
        *,
        count: int | None = None,
        resource: str = "knowledge_base",
        role: str | None = None,
        access: str | None = None,
    ) -> None:
        audit(
            event,
            outcome="allowed",
            actor=owner_key[:12] if self._settings.auth_mode == "jwt" else None,
            issuer_id=self._settings.auth_issuer_id,
            action=action,
            resource_type=resource,
            resource_id=str(kb_id) if kb_id else None,
            count=count,
            role=role,
            access=access,
        )
