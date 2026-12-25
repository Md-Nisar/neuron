# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The `ingest_document` task: one document to one chunk set (ADR 0014 K4; RAG-02.04).

    queued -> parsing -> embedding -> ready | failed

A web page (RAG-10.02) is queued with its URL and no file. The worker fetches it once, during
`parsing`, through the public-only client (`security/egress.py`), stores it as the document's
blob and records its hash and fetch time; from then on it is ingested like an upload.

The job carries the document id only; the knowledge base, file and settings come from the
document's row. Each status change is guarded: it never touches a tombstoned document
(`deleted_at` set or `deleting`), which the purge job owns. The chunk set is written in one
transaction that first deletes the document's previous chunks, so a re-run or a retry after a
crash replaces the set and never adds a second one. A failure records a stable `error_code`
only; chunk text and exception messages are never logged or stored.
"""

from __future__ import annotations

import codecs
import contextlib
import re
import struct
import time
import uuid
from array import array
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from email.message import Message
from typing import Any

import anyio
import psycopg
import structlog
from opentelemetry.trace import Span
from psycopg.adapt import Dumper
from psycopg.pq import Format
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from neuron_agent.config.settings import ProcessingPolicy
from neuron_agent.knowledge.blobs import BlobStore, BlobStoreError
from neuron_agent.knowledge.chunking import Chunk, chunk_document, estimate_tokens
from neuron_agent.knowledge.parsing import DocumentParser, Limits, ParseError, parse_document
from neuron_agent.knowledge.providers import (
    EmbeddingError,
    EmbeddingProvider,
    ensure_processing_allowed,
    provider_for,
)
from neuron_agent.knowledge.tables import Table, extract_tables
from neuron_agent.observability import metrics, semconv, telemetry
from neuron_agent.persistence.migrations import KnowledgeProfile
from neuron_agent.security.egress import FetchedResponse, FetchError, fetch_public_https

_SKIPPED = "knowledge.ingest.skipped"

log = structlog.get_logger(__name__)

Connect = Callable[[], Awaitable[psycopg.AsyncConnection[dict[str, Any]]]]
# GET a page of at most `max_bytes` (the URL, the cap): `fetch_page`, or a fake in tests.
Fetch = Callable[[str, int], Awaitable[FetchedResponse]]
FETCH_TIMEOUT_SECONDS = 30.0
# What a fetched page may be: stored and parsed as HTML.
_PAGE_TYPES = frozenset({"text/html", "application/xhtml+xml"})
# The encodings web pages use, by Python's own name. Python knows others a page never needs, and one
# of them (`punycode`) takes hours on a large page.
_PAGE_ENCODINGS = re.compile(
    r"utf-8|utf-16(-[bl]e)?|ascii|iso8859-\d+|cp(125\d|866|874|932|949|950)|koi8-[ru]"
    r"|mac-(roman|cyrillic)|shift_jis|euc_(jp|kr)|iso2022_jp|gb2312|tis-620|gbk|gb18030|big5(hkscs)?"
)
# A server that may answer on a later attempt; every other fetch error is final.
_RETRYABLE_FETCH = frozenset({"fetch_timeout", "fetch_failed"})

_LOAD = (
    "SELECT d.kb_id, d.mime_type, d.blob_key, d.sha256, d.source_ref, b.processing,"
    " b.ts_config::text AS ts_config"
    " FROM knowledge.documents d JOIN knowledge.bases b USING (kb_id)"
    " WHERE d.doc_id = %s AND d.deleted_at IS NULL AND b.deleted_at IS NULL"
    # A job runs only while its document is being ingested: a duplicate that starts after the
    # document ended `ready` or `failed` (a slow worker swept as stalled) is skipped, so it
    # neither takes a ready document out of search nor pays for its embeddings again.
    " AND d.status IN ('queued', 'parsing', 'embedding')"
)
# The active profile, and during a re-index the building one: a document is embedded for both
# (RAG-09.04). The write locks them (`FOR SHARE`), so a swap cannot commit in between.
PROFILES = (
    "SELECT profile_id, status, provider, model, dimensions FROM knowledge.index_profiles"
    " WHERE status <> 'retired' ORDER BY profile_id"
)
_STATUS = (
    "UPDATE knowledge.documents SET status = %s, error_code = %s, updated_at = now()"
    " WHERE doc_id = %s AND deleted_at IS NULL AND status <> 'deleting'"
)
_LOCK = (
    "SELECT d.kb_id FROM knowledge.documents d JOIN knowledge.bases b USING (kb_id)"
    " WHERE d.doc_id = %s AND d.deleted_at IS NULL AND d.status <> 'deleting'"
    " AND b.deleted_at IS NULL FOR UPDATE OF d"
)
# Set once: a stored page is never replaced; fetching again would be a new document version.
_FETCHED = (
    "UPDATE knowledge.documents SET blob_key = %s, sha256 = %s, size_bytes = %s,"
    " fetched_at = now(), updated_at = now() WHERE doc_id = %s AND blob_key IS NULL"
)
_FILE = "SELECT blob_key, sha256 FROM knowledge.documents WHERE doc_id = %s"
# Embedding is paid per chunk and the set is written in one transaction: a cap, below what the
# page and character caps alone allow (about 250,000 chunks of 400 tokens).
MAX_CHUNKS = 20_000
# Passages sent per `embed_documents` call. Each slice's vectors are kept as float32 arrays (the
# column is `halfvec`), so a document at `MAX_CHUNKS` holds about 80 MB per 1,024-dimension
# profile instead of the 650 MB a list of Python floats takes.
EMBED_SLICE = 256
_INSERT_CHUNK = (
    "INSERT INTO knowledge.chunks (chunk_id, doc_id, kb_id, ordinal, text, headings, page_start,"
    " page_end, token_count, ts_config) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::regconfig)"
)
_INSERT_TABLE = (
    "INSERT INTO knowledge.document_tables (doc_id, kb_id, position, name, columns, rows,"
    " row_count) VALUES (%s, %s, %s, %s, %s, %s, %s)"
)
_INSERT_EMBEDDING = (
    "INSERT INTO knowledge.embeddings (chunk_id, profile_id, kb_id, embedding)"
    " VALUES (%s, %s, %s, %s)"
)
_DELETE_TABLES = "DELETE FROM knowledge.document_tables WHERE doc_id = %s"
# Each ingestion adds what it sent to the embedding provider, so a re-run is charged again.
_READY = (
    "UPDATE knowledge.documents SET status = 'ready', error_code = NULL, parser_version = %s,"
    " page_count = %s, embedding_tokens = embedding_tokens + %s, updated_at = now()"
    " WHERE doc_id = %s AND deleted_at IS NULL AND status <> 'deleting'"
)


class _RefusedError(Exception):
    """Control flow inside `ingest`: the document fails with `code`; never raised past it."""

    def __init__(self, code: str) -> None:
        self.code = code


_CODED = (ParseError, EmbeddingError, BlobStoreError, FetchError, _RefusedError)


async def fetch_page(url: str, max_bytes: int) -> FetchedResponse:
    return await fetch_public_https(url, max_bytes=max_bytes, timeout=FETCH_TIMEOUT_SECONDS)


@dataclass(frozen=True)
class Ingestor:
    connect: Connect
    blobs: BlobStore
    parsers: Sequence[DocumentParser]
    embeddings: EmbeddingProvider
    limits: Limits
    chunk_max_tokens: int
    policy: ProcessingPolicy
    # The re-index model (RAG-09.04), used for a base whose profile it embeds into.
    reindex: EmbeddingProvider | None = None
    fetch: Fetch = fetch_page
    table_max_cells: int = 200_000

    async def ingest(self, doc_id: uuid.UUID, *, last_attempt: bool = True) -> str:
        """Run the document's ingestion and return its final status, or `skipped`.

        A retryable failure (a parser or embedding service that is down) is raised for the
        queue to retry, except on the last attempt, which records it as the document's error.
        """
        started, outcome = time.perf_counter(), "retry"
        attributes = {semconv.NEURON_KNOWLEDGE_DOC_ID: str(doc_id)}
        with telemetry.start_span(semconv.KNOWLEDGE_INGEST_SPAN, attributes=attributes) as span:
            try:
                outcome = await self._ingest(doc_id, span, last_attempt=last_attempt)
            except Exception as exc:
                telemetry.record_error(span, _code(exc))
                raise
            finally:
                span.set_attribute(semconv.NEURON_OUTCOME, outcome)
                metrics.record_knowledge_ingest(time.perf_counter() - started, outcome=outcome)
        return outcome

    async def _ingest(self, doc_id: uuid.UUID, span: Span, *, last_attempt: bool) -> str:
        async with await self.connect() as conn:
            row = await self._start(conn, doc_id)
        if row is None:
            log.info(_SKIPPED, doc_id=str(doc_id))
            return "skipped"
        span.set_attribute(semconv.NEURON_KNOWLEDGE_KB_ID, str(row["kb_id"]))
        try:
            # Before anything is read: docling-serve is part of the deployment (internal, no
            # egress), so the setting governs the embedding provider, the only hosted step.
            with _stage("policy"):
                models = self._models(row)
            if row["blob_key"] is None and not await self._download(doc_id, row):
                log.info(_SKIPPED, doc_id=str(doc_id))
                return "skipped"
            chunks, parsed, tables = await self._parse(row, doc_id)
            span.set_attribute(semconv.NEURON_KNOWLEDGE_CHUNKS, len(chunks))
            async with await self.connect() as conn:
                if not await self._set(conn, doc_id, "embedding"):
                    log.info(_SKIPPED, doc_id=str(doc_id))  # deleted while it was parsed
                    return "skipped"
            with _stage("embed"):
                passages = [_passage(c) for c in chunks]
                vectors = {pid: await embed_passages(m, passages) for pid, m in models.items()}
            with _stage("write"):
                async with await self.connect() as conn:
                    written = await self._write(conn, doc_id, row, chunks, vectors, parsed, tables)
        except (ParseError, EmbeddingError) as exc:
            if exc.retryable and not last_attempt:
                raise
            return await self.fail(doc_id, exc.code)
        except BlobStoreError as exc:
            # An unreachable store may come back; a missing or altered file will not.
            if exc.code == "blob_backend_error" and not last_attempt:
                raise
            return await self.fail(doc_id, exc.code)
        except FetchError as exc:
            if exc.code in _RETRYABLE_FETCH and not last_attempt:
                raise
            return await self.fail(doc_id, exc.code)
        except _RefusedError as exc:
            return await self.fail(doc_id, exc.code)
        if not written:
            log.info(_SKIPPED, doc_id=str(doc_id))  # tombstoned meanwhile
            return "skipped"
        log.info("knowledge.ingest.ready", doc_id=str(doc_id), chunks=len(chunks))
        return "ready"

    def _models(self, row: dict[str, Any]) -> dict[int, EmbeddingProvider]:
        """The configured model for each profile the document is embedded for (RAG-09.04).

        None configured is retried: the operator may be moving settings. A building profile
        whose model the base's setting forbids is skipped; the re-index job then refuses that
        base, and the re-index fails rather than send its text where it may not go.
        """
        models: dict[int, EmbeddingProvider] = {}
        for profile in row["profiles"]:
            identity = KnowledgeProfile(
                profile["provider"], profile["model"], profile["dimensions"]
            )
            model = provider_for(identity, self.embeddings, self.reindex)
            if model is None:
                raise EmbeddingError("knowledge_profile_mismatch", retryable=True)
            try:
                ensure_processing_allowed(row["processing"], model.locality, self.policy)
            except EmbeddingError:
                if profile["status"] == "active":
                    raise
                continue
            models[profile["profile_id"]] = model
        return models

    async def _start(
        self, conn: psycopg.AsyncConnection[dict[str, Any]], doc_id: uuid.UUID
    ) -> dict[str, Any] | None:
        async with conn.transaction():
            cursor = await conn.execute(_LOAD, (doc_id,))
            row = await cursor.fetchone()
            if row is not None:
                await conn.execute(_STATUS, ("parsing", None, doc_id))
                row["profiles"] = await (await conn.execute(PROFILES)).fetchall()
        return row

    async def _download(self, doc_id: uuid.UUID, row: dict[str, Any]) -> bool:
        """Fetch a web page, store it and record its file on the row; False if tombstoned.

        Only a row without a file gets here, and the schema allows that for a web page with a
        URL only. A page already in the base is refused like a second upload of a file, and the
        file stored for it is deleted, since no quota would count it.
        """
        with _stage("download"):
            page = await self.fetch(row["source_ref"], self.limits.max_bytes)
            data = await anyio.to_thread.run_sync(_page_bytes, page)
            if len(data) > self.limits.max_bytes:  # re-encoding can grow a page
                raise _RefusedError("fetch_too_large")
            blob = await self.blobs.put(_once(data), max_bytes=self.limits.max_bytes)
            kept = False
            try:
                async with await self.connect() as conn, conn.transaction():
                    if not await lock_document(conn, doc_id):
                        return False
                    try:
                        async with conn.transaction():
                            cursor = await conn.execute(
                                _FETCHED, (blob.key, blob.sha256, blob.size, doc_id)
                            )
                    except psycopg.errors.UniqueViolation:
                        raise _RefusedError("duplicate_content") from None
                    if cursor.rowcount == 0:  # another run stored the page first: ingest its copy
                        stored = await (await conn.execute(_FILE, (doc_id,))).fetchone()
                        assert stored is not None  # nosec B101 - the row is locked
                        blob_key, sha256 = stored["blob_key"], stored["sha256"]
                    else:
                        blob_key, sha256, kept = blob.key, blob.sha256, True
            finally:
                if not kept:
                    with anyio.CancelScope(shield=True), contextlib.suppress(Exception):
                        await self.blobs.delete(blob.key)
        row.update(blob_key=blob_key, sha256=sha256)
        return True

    async def _parse(
        self, row: dict[str, Any], doc_id: uuid.UUID
    ) -> tuple[list[Chunk], tuple[str, int | None], list[Table]]:
        with _stage("fetch"):
            data = await self.blobs.get(row["blob_key"], row["sha256"])
        with _stage("parse"):
            parsed = await parse_document(data, row["mime_type"], self.limits, self.parsers)
        with _stage("chunk"):
            # CPU-bound on a large document: in a thread, so the worker's other jobs keep moving.
            chunks = await anyio.to_thread.run_sync(chunk_document, parsed, self.chunk_max_tokens)
            if not chunks:
                raise _RefusedError("no_text")
            if len(chunks) > MAX_CHUNKS:
                raise _RefusedError("too_many_chunks")
            tables, skipped = await anyio.to_thread.run_sync(
                extract_tables, parsed, row["mime_type"], self.table_max_cells
            )
        if skipped:
            log.info("knowledge.ingest.tables_skipped", doc_id=str(doc_id), skipped=skipped)
        return chunks, (parsed.parser_version, parsed.page_count), tables

    async def _set(
        self, conn: psycopg.AsyncConnection[dict[str, Any]], doc_id: uuid.UUID, status: str
    ) -> bool:
        """Set a live document's status; False if it is tombstoned."""
        async with conn.transaction():
            return (await conn.execute(_STATUS, (status, None, doc_id))).rowcount == 1

    async def fail(self, doc_id: uuid.UUID, code: str) -> str:
        """Record a failure the task could not classify (its last attempt raised)."""
        async with await self.connect() as conn:
            return await self._fail_on(conn, doc_id, code)

    async def _fail_on(
        self, conn: psycopg.AsyncConnection[dict[str, Any]], doc_id: uuid.UUID, code: str
    ) -> str:
        """`failed` with `code`, and no chunks or tables: a failed re-run leaves nothing stale."""
        async with conn.transaction():
            if not await lock_document(conn, doc_id):
                return "skipped"
            await conn.execute("DELETE FROM knowledge.chunks WHERE doc_id = %s", (doc_id,))
            await conn.execute(_DELETE_TABLES, (doc_id,))
            await conn.execute(_STATUS, ("failed", code, doc_id))
        log.warning("knowledge.ingest.failed", doc_id=str(doc_id), error_code=code)
        return "failed"

    async def _write(
        self,
        conn: psycopg.AsyncConnection[dict[str, Any]],
        doc_id: uuid.UUID,
        row: dict[str, Any],
        chunks: Sequence[Chunk],
        vectors: Mapping[int, Sequence[Sequence[float]]],
        parsed: tuple[str, int | None],
        tables: Sequence[Table],
    ) -> bool:
        """Replace the document's chunk set and tables and mark it ready, all or nothing.

        Retried if the profiles changed while it embedded (a re-index started, swapped or
        ended), so a document never keeps one profile's vectors only.
        """
        kb_id = row["kb_id"]
        async with conn.transaction():
            if not await lock_document(conn, doc_id):
                return False
            current = await (await conn.execute(PROFILES + " FOR SHARE")).fetchall()
            if current != row["profiles"]:
                raise EmbeddingError("knowledge_profile_changed", retryable=True)
            # Embeddings go with their chunks (ON DELETE CASCADE).
            await conn.execute("DELETE FROM knowledge.chunks WHERE doc_id = %s", (doc_id,))
            ids = [uuid.uuid4() for _ in chunks]
            async with conn.cursor() as cursor:
                await cursor.executemany(
                    _INSERT_CHUNK,
                    [
                        (
                            chunk_id,
                            doc_id,
                            kb_id,
                            chunk.ordinal,
                            chunk.text,
                            list(chunk.headings),
                            chunk.page_start,
                            chunk.page_end,
                            chunk.token_count,
                            row["ts_config"],
                        )
                        for chunk_id, chunk in zip(ids, chunks, strict=True)
                    ],
                )
                # A generator: each vector's text is built as its row is sent, not all at once.
                await cursor.executemany(
                    _INSERT_EMBEDDING,
                    (
                        (chunk_id, profile_id, kb_id, _vector(vector))
                        for profile_id, profile_vectors in vectors.items()
                        for chunk_id, vector in zip(ids, profile_vectors, strict=True)
                    ),
                )
            await conn.execute(_DELETE_TABLES, (doc_id,))
            if tables:
                async with conn.cursor() as cursor:
                    await cursor.executemany(
                        _INSERT_TABLE,
                        [
                            (doc_id, kb_id, position, t.name,
                             Jsonb([{"name": n, "type": k} for n, k in t.columns]),
                             Jsonb(t.rows), len(t.rows))
                            for position, t in enumerate(tables)
                        ],
                    )  # fmt: skip
            tokens = len(vectors) * sum(estimate_tokens(_passage(chunk)) for chunk in chunks)
            await conn.execute(_READY, (*parsed, tokens, doc_id))
        return True


# What a stage records for an error with no stable code; the worker stores the same code.
_UNEXPECTED = "ingest_failed"


def _code(exc: Exception) -> str:
    """The stable code of one of our errors; any other `.code` (a provider's) is not trusted."""
    return exc.code if isinstance(exc, _CODED) else _UNEXPECTED


@contextmanager
def _stage(name: str) -> Iterator[None]:
    """A child span for one ingestion stage; a failure counts by its stable code only."""
    span_name = f"{semconv.KNOWLEDGE_INGEST_SPAN}.{name}"
    with telemetry.start_span(span_name, attributes={semconv.NEURON_KNOWLEDGE_STAGE: name}) as span:
        try:
            yield
        except Exception as exc:
            code = _code(exc)
            telemetry.record_error(span, code)
            metrics.record_knowledge_stage_error(name, code)
            raise


async def lock_document(conn: psycopg.AsyncConnection[dict[str, Any]], doc_id: uuid.UUID) -> bool:
    """Lock a live document's row and scope the transaction to its knowledge base.

    False when it was tombstoned. RLS on chunks and embeddings then admits only that base, so
    every read, delete and insert after this sees this document's base and nothing else.
    """
    cursor = await conn.execute(_LOCK, (doc_id,))
    if (row := await cursor.fetchone()) is None:
        return False
    await conn.execute("SELECT set_config('neuron.kb_ids', %s, true)", (str(row["kb_id"]),))
    return True


def _page_bytes(page: FetchedResponse) -> bytes:
    """An HTML page as UTF-8 (what is stored and hashed), from its response's charset."""
    header = Message()
    header["content-type"] = page.content_type
    if header.get_content_type() not in _PAGE_TYPES:
        raise _RefusedError("unsupported_type")
    try:
        encoding = codecs.lookup(header.get_content_charset() or "utf-8").name
    except (LookupError, ValueError):
        raise _RefusedError("unsupported_encoding") from None
    if not _PAGE_ENCODINGS.fullmatch(encoding):
        raise _RefusedError("unsupported_encoding")
    text = page.body.decode(encoding, errors="replace")
    return text.encode("utf-8")


async def _once(data: bytes) -> AsyncIterator[bytes]:
    yield data


def _passage(chunk: Chunk) -> str:
    """What is embedded: the heading path, then the text, so a chunk keeps its context."""
    return "\n".join([*chunk.headings, chunk.text])


async def embed_passages(model: EmbeddingProvider, passages: Sequence[str]) -> list[array[float]]:
    """Embed `passages` `EMBED_SLICE` at a time, each vector kept as a float32 array."""
    vectors: list[array[float]] = []
    for start in range(0, len(passages), EMBED_SLICE):
        batch = await model.embed_documents(passages[start : start + EMBED_SLICE])
        vectors.extend(array("f", vector) for vector in batch)
    return vectors


class HalfVector:
    """A vector bound for a `halfvec` parameter, sent in pgvector's binary form (KI-03): about a
    tenth of the bytes and the client CPU of the decimal text it replaces."""

    __slots__ = ("values",)

    def __init__(self, values: Sequence[float]) -> None:
        self.values = values


class _HalfVectorDumper(Dumper):
    """`halfvec_recv`'s layout: the dimension and a reserved int16, then each element as a
    big-endian IEEE half, rounded to nearest even as `halfvec_in` rounds. The type OID is left
    to the server, which takes it from the target column or the statement's `::halfvec`, so no
    per-database OID lookup is needed. The server still refuses NaN and infinities."""

    format = Format.BINARY
    oid = 0

    def dump(self, obj: HalfVector) -> bytes:
        count = len(obj.values)
        return struct.pack(f">hh{count}e", count, 0, *obj.values)


psycopg.adapters.register_dumper(HalfVector, _HalfVectorDumper)


def _vector(values: Sequence[float]) -> HalfVector:
    return HalfVector(values)


def connector(dsn: str, options: str) -> Connect:
    async def connect() -> psycopg.AsyncConnection[dict[str, Any]]:
        return await psycopg.AsyncConnection.connect(dsn, row_factory=dict_row, options=options)

    return connect
