"""`ingest_document` on Postgres as the worker role (RAG-02.04 AC1-AC4).

Fake embeddings and the plain-text parser, a local blob store; needs pgvector, as the other
knowledge tests do.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import anyio
import psycopg
import pytest
from pydantic import SecretStr
from test_postgres_knowledge_api import _Connections
from test_postgres_knowledge_tables import _knowledge_db, worker  # noqa: F401
from test_postgres_roles import RoleDatabase, _rows, role_db, roles  # noqa: F401

from neuron_agent.config.settings import Settings
from neuron_agent.errors.base import KnowledgeDocumentNotFoundError
from neuron_agent.knowledge import ingest
from neuron_agent.knowledge.blobs import LocalBlobStore
from neuron_agent.knowledge.chunking import estimate_tokens
from neuron_agent.knowledge.ingest import Ingestor, connector
from neuron_agent.knowledge.parsing import (
    CSV,
    MARKDOWN,
    TEXT,
    CsvParser,
    Limits,
    ParsedDocument,
    ParseError,
    PlainTextParser,
)
from neuron_agent.knowledge.providers import EmbeddingProvider, FakeEmbeddings
from neuron_agent.knowledge.service import SAMPLE_CHARS, KnowledgeBases

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]

_OWNER = "c" * 64
_TEXT = "Greenhouse log\n\n" + "\n\n".join(
    f"Day {i}: the tomatoes were watered." for i in range(40)
)


class _Flaky:
    """A parser whose service is down: a retryable error."""

    media_types = frozenset({TEXT})

    async def parse(self, data: bytes, media_type: str, limits: Limits) -> ParsedDocument:
        raise ParseError("parser_unavailable", retryable=True)


def _embeddings(locality: Any = "self_hosted") -> EmbeddingProvider:
    fake = FakeEmbeddings(1024)
    return EmbeddingProvider(
        fake, fake, dimensions=1024, locality=locality, batch_size=8, max_retries=0
    )


@pytest.fixture
async def setup(
    role_db: RoleDatabase,  # noqa: F811
    worker: tuple[str, str],  # noqa: F811
    tmp_path: Path,
) -> tuple[RoleDatabase, Ingestor]:
    dsn = await _knowledge_db(role_db, worker)
    assert dsn is not None
    return (
        role_db,
        Ingestor(
            connect=connector(dsn, "-c search_path=knowledge"),
            blobs=LocalBlobStore(tmp_path / "blobs"),
            parsers=(PlainTextParser(),),
            embeddings=_embeddings(),
            limits=Limits(1_000_000, 100, 50_000),
            chunk_max_tokens=50,
            policy="allow_hosted",
        ),
    )


async def _document(
    db: RoleDatabase,
    ingestor: Ingestor,
    text: str = _TEXT,
    processing: str = "hosted",
    mime_type: str = TEXT,
) -> uuid.UUID:
    """An uploaded document as RAG-03.02 will leave it: blob stored, row `queued`."""

    async def body() -> AsyncIterator[bytes]:
        yield text.encode()

    blob = await ingestor.blobs.put(body(), max_bytes=1_000_000)
    kb, doc = uuid.uuid4(), uuid.uuid4()
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn, autocommit=True) as conn:
        await conn.execute(
            "INSERT INTO knowledge.bases (kb_id, owner_key, name, profile_id, processing)"
            " VALUES (%s, %s, 'kb', 1, %s)",
            (kb, _OWNER, processing),
        )
        await conn.execute(
            "INSERT INTO knowledge.documents (doc_id, kb_id, uploaded_by, title, mime_type,"
            " size_bytes, sha256, blob_key, status) VALUES (%s, %s, %s, 't', %s, %s,"
            " %s, %s, 'queued')",
            (doc, kb, _OWNER, mime_type, blob.size, blob.sha256, blob.key),
        )
    return doc


async def _state(db: RoleDatabase, doc: uuid.UUID) -> dict[str, Any]:
    (row,) = await _rows(
        db.migrator_dsn,
        "SELECT status, error_code, parser_version FROM knowledge.documents WHERE doc_id = %s",
        (doc,),
    )
    chunks = await _rows(
        db.migrator_dsn,
        "SELECT ordinal, text, headings, page_start, token_count FROM knowledge.chunks"
        " WHERE doc_id = %s ORDER BY ordinal",
        (doc,),
    )
    (embedded,) = await _rows(
        db.migrator_dsn,
        "SELECT count(*) FROM knowledge.embeddings e JOIN knowledge.chunks c USING (chunk_id)"
        " WHERE c.doc_id = %s AND e.profile_id = 1",
        (doc,),
    )
    return {"document": row, "chunks": chunks, "embedded": embedded[0]}


async def test_a_second_run_leaves_exactly_one_chunk_set(
    setup: tuple[RoleDatabase, Ingestor],
) -> None:
    db, ingestor = setup
    doc = await _document(db, ingestor)
    assert await ingestor.ingest(doc) == "ready"
    first = await _state(db, doc)
    assert first["document"] == ("ready", None, "plain-text/1")
    assert len(first["chunks"]) > 1
    assert first["embedded"] == len(first["chunks"])
    # A duplicate job that starts after the document is ready changes nothing.
    assert await ingestor.ingest(doc) == "skipped"
    assert await _state(db, doc) == first
    # One that started while the first run was still in progress replaces its chunks.
    await _reopen(db, doc)
    assert await ingestor.ingest(doc) == "ready"
    assert await _state(db, doc) == first


async def _reopen(db: RoleDatabase, doc: uuid.UUID) -> None:
    """Put a document back in progress, as a second run that started meanwhile finds it."""
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn, autocommit=True) as conn:
        await conn.execute(
            "UPDATE knowledge.documents SET status = 'parsing' WHERE doc_id = %s", (doc,)
        )


async def _embedding_tokens(db: RoleDatabase) -> int:
    ((total,),) = await _rows(
        db.migrator_dsn,
        "SELECT coalesce(sum(embedding_tokens), 0) FROM knowledge.documents WHERE uploaded_by = %s",
        (_OWNER,),
    )
    return int(total)


async def test_embedding_tokens_are_recorded_for_the_uploader_on_every_ingestion(
    setup: tuple[RoleDatabase, Ingestor],
) -> None:
    db, ingestor = setup
    doc = await _document(db, ingestor)
    assert await ingestor.ingest(doc) == "ready"
    chunks = await _rows(
        db.migrator_dsn,
        "SELECT headings, text FROM knowledge.chunks WHERE doc_id = %s",
        (doc,),
    )
    # The estimate of what was sent: each chunk's heading path, then its text.
    sent = sum(estimate_tokens("\n".join([*headings, text])) for headings, text in chunks)
    assert sent > 0
    assert await _embedding_tokens(db) == sent
    # A re-run of a document still in progress embeds it again and is charged again.
    await _reopen(db, doc)
    assert await ingestor.ingest(doc) == "ready"
    assert await _embedding_tokens(db) == 2 * sent
    # Not the chat budget: the token ledger is untouched.
    assert await _rows(db.migrator_dsn, "SELECT count(*) FROM neuron_token_ledger") == [(0,)]


async def test_a_crash_before_commit_then_a_retry_equals_a_clean_run(
    setup: tuple[RoleDatabase, Ingestor], monkeypatch: pytest.MonkeyPatch
) -> None:
    db, ingestor = setup
    clean = await _document(db, ingestor)
    await ingestor.ingest(clean)
    doc = await _document(db, ingestor)
    # The last statement of the chunk-set transaction fails: everything in it is rolled back.
    with monkeypatch.context() as patch:
        patch.setattr(ingest, "_READY", "SELECT 1 / 0, %s::text, %s::text, %s::int, %s::uuid")
        with pytest.raises(psycopg.errors.DivisionByZero):
            await ingestor.ingest(doc)
    crashed = await _state(db, doc)
    assert (crashed["document"][0], crashed["chunks"], crashed["embedded"]) == ("embedding", [], 0)
    assert await ingestor.ingest(doc) == "ready"
    assert await _state(db, doc) == await _state(db, clean)


async def test_a_parser_error_fails_the_document_and_leaves_no_chunks(
    setup: tuple[RoleDatabase, Ingestor],
) -> None:
    db, ingestor = setup
    doc = await _document(db, ingestor)
    await ingestor.ingest(doc)

    # The file is replaced by bytes that are not text (as a corrupt re-upload would be).
    async def body() -> AsyncIterator[bytes]:
        yield b"\x00\x01binary"

    blob = await ingestor.blobs.put(body(), max_bytes=1_000)
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn, autocommit=True) as conn:
        # A file is set once (RAG-10.02): the table's owner lifts that to simulate the swap.
        await conn.execute(
            "ALTER TABLE knowledge.documents DISABLE TRIGGER documents_file_set_once"
        )
        await conn.execute(
            "UPDATE knowledge.documents SET blob_key = %s, sha256 = %s, status = 'queued'"
            " WHERE doc_id = %s",
            (blob.key, blob.sha256, doc),
        )
    assert await ingestor.ingest(doc) == "failed"
    state = await _state(db, doc)
    assert state["document"][:2] == ("failed", "media_type_mismatch")
    assert (state["chunks"], state["embedded"]) == ([], 0)


async def test_a_csv_keeps_one_typed_table_until_it_fails(
    setup: tuple[RoleDatabase, Ingestor],
) -> None:
    """RAG-11.01: written as the worker, under `kb_scope`, beside the chunks."""
    db, ingestor = setup
    with_csv = Ingestor(**{**ingestor.__dict__, "parsers": (CsvParser(),)})
    doc = await _document(db, with_csv, "region,units\nNorth,3\nWest,\n", mime_type=CSV)
    assert await with_csv.ingest(doc) == "ready"
    await _reopen(db, doc)
    assert await with_csv.ingest(doc) == "ready"  # replaced, not added
    query = (
        "SELECT position, name, columns, rows, row_count FROM knowledge.document_tables"
        " WHERE doc_id = %s"
    )
    columns = [{"name": "region", "type": "text"}, {"name": "units", "type": "integer"}]
    rows = [["North", 3], ["West", None]]
    assert await _rows(db.migrator_dsn, query, (doc,)) == [(0, "Table 1", columns, rows, 2)]
    assert await with_csv.fail(doc, "ingest_failed") == "failed"
    assert await _rows(db.migrator_dsn, query, (doc,)) == []


async def test_only_readers_of_its_base_find_or_load_a_stored_table(
    setup: tuple[RoleDatabase, Ingestor], monkeypatch: pytest.MonkeyPatch
) -> None:
    """RAG-11.01: the same `allowed_kbs` rule as search, read under `kb_scope`, and nothing of
    a tombstoned document."""
    db, ingestor = setup
    service = KnowledgeBases(
        Settings(
            env="test",
            knowledge_enabled=True,
            checkpointer="postgres",
            postgres_dsn=SecretStr(db.app_dsn),
        ),
        lambda: _Connections(db.app_dsn),  # type: ignore[arg-type,return-value]
    )
    base = await service.create(_OWNER, "Sales", "hosted")
    with_csv = Ingestor(**{**ingestor.__dict__, "parsers": (CsvParser(),)})
    doc = await _document(db, with_csv, "region,units\nNorth,3\nWest,5\n", mime_type=CSV)
    long = await _document(db, with_csv, "note\n" + "é" * 500 + "\n", mime_type=CSV)
    move = "UPDATE knowledge.documents SET kb_id = %s WHERE doc_id = %s"
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn, autocommit=True) as conn:
        await conn.execute(move, (base.kb_id, doc))
        await conn.execute(move, (base.kb_id, long))
    assert [await with_csv.ingest(d) for d in (doc, long)] == ["ready", "ready"]

    [cut] = await service.find_tables(_OWNER, ["note"])
    assert cut.sample == [["é" * SAMPLE_CHARS]]  # a cell may be long: cut before it is read
    [found] = await service.find_tables(_OWNER, ["units"])
    assert (found.doc_id, found.position, found.name, found.row_count) == (doc, 0, "Table 1", 2)
    assert found.sample == [["North", 3], ["West", 5]]
    threaded: list[Any] = []
    run_sync = anyio.to_thread.run_sync

    async def recorded(fn: Any, *args: Any, **kwargs: Any) -> Any:
        threaded.append(fn)
        return await run_sync(fn, *args, **kwargs)

    monkeypatch.setattr(anyio.to_thread, "run_sync", recorded)
    assert (await service.table(_OWNER, doc, 0)).rows == [["North", 3], ["West", 5]]
    assert json.loads in threaded  # the rows are decoded off the event loop
    monkeypatch.undo()
    assert await service.find_tables(_OWNER, ["UNITS", "", "\x00"], kb_ids={base.kb_id})
    # Another user, or a request narrowed to the owner's other base, finds and loads nothing.
    other = await service.create(_OWNER, "Empty", "hosted")
    for owner, kb_ids in (("d" * 64, None), (_OWNER, {other.kb_id})):
        assert await service.find_tables(owner, [], kb_ids=kb_ids) == []
        with pytest.raises(KnowledgeDocumentNotFoundError):
            await service.table(owner, doc, 0, kb_ids=kb_ids)
    # Each of these hides the table on its own: a document not ready, a tombstoned document,
    # a deleted base.
    documents = "UPDATE knowledge.documents SET {} WHERE doc_id = %s"
    bases = "UPDATE knowledge.bases SET deleted_at = {} WHERE kb_id = %s"
    for change, undo, key in (
        (documents.format("status = 'embedding'"), documents.format("status = 'ready'"), doc),
        (documents.format("deleted_at = now()"), documents.format("deleted_at = NULL"), doc),
        (bases.format("now()"), bases.format("NULL"), base.kb_id),
    ):
        async with await psycopg.AsyncConnection.connect(db.migrator_dsn, autocommit=True) as c:
            await c.execute(change, (key,))
            assert await service.find_tables(_OWNER, ["units"]) == []
            with pytest.raises(KnowledgeDocumentNotFoundError):
                await service.table(_OWNER, doc, 0)
            await c.execute(undo, (key,))
    assert await service.find_tables(_OWNER, [])  # each change was undone


async def test_a_tombstoned_document_is_left_to_the_purge_job(
    setup: tuple[RoleDatabase, Ingestor],
) -> None:
    db, ingestor = setup
    doc = await _document(db, ingestor)
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn, autocommit=True) as conn:
        await conn.execute(
            "UPDATE knowledge.documents SET status = 'deleting', deleted_at = now()"
            " WHERE doc_id = %s",
            (doc,),
        )
    assert await ingestor.ingest(doc) == "skipped"
    state = await _state(db, doc)
    assert (state["document"][0], state["chunks"]) == ("deleting", [])


async def test_an_unavailable_parser_is_retried_until_the_last_attempt(
    setup: tuple[RoleDatabase, Ingestor],
) -> None:
    db, ingestor = setup
    doc = await _document(db, ingestor)
    flaky = Ingestor(**{**ingestor.__dict__, "parsers": (_Flaky(),)})
    with pytest.raises(ParseError):
        await flaky.ingest(doc, last_attempt=False)
    assert (await _state(db, doc))["document"][0] == "parsing"
    assert await flaky.ingest(doc, last_attempt=True) == "failed"
    assert (await _state(db, doc))["document"][:2] == ("failed", "parser_unavailable")


async def test_a_self_hosted_base_is_never_sent_to_a_hosted_provider(
    setup: tuple[RoleDatabase, Ingestor],
) -> None:
    db, ingestor = setup
    doc = await _document(db, ingestor, processing="self_hosted")
    hosted = Ingestor(**{**ingestor.__dict__, "embeddings": _embeddings("hosted")})
    assert await hosted.ingest(doc) == "failed"
    state = await _state(db, doc)
    assert state["document"][:2] == ("failed", "processing_locality_forbidden")
    assert state["chunks"] == []


async def test_a_document_without_text_fails(setup: tuple[RoleDatabase, Ingestor]) -> None:
    db, ingestor = setup
    doc = await _document(db, ingestor, text="# Only a heading\n", mime_type=MARKDOWN)
    assert await ingestor.ingest(doc) == "failed"
    assert (await _state(db, doc))["document"][:2] == ("failed", "no_text")


async def test_a_document_over_the_chunk_cap_fails(
    setup: tuple[RoleDatabase, Ingestor], monkeypatch: pytest.MonkeyPatch
) -> None:
    db, ingestor = setup
    doc = await _document(db, ingestor)
    monkeypatch.setattr(ingest, "MAX_CHUNKS", 2)
    assert await ingestor.ingest(doc) == "failed"
    state = await _state(db, doc)
    assert (state["document"][:2], state["chunks"]) == (("failed", "too_many_chunks"), [])


async def test_a_base_deleted_during_ingestion_gets_no_chunks(
    setup: tuple[RoleDatabase, Ingestor],
) -> None:
    db, ingestor = setup
    doc = await _document(db, ingestor)

    class _Deleting:
        """The base is deleted while the worker reads the file (the purge job owns the rest)."""

        async def get(self, key: str, sha256: str) -> bytes:
            async with await psycopg.AsyncConnection.connect(
                db.migrator_dsn, autocommit=True
            ) as conn:
                await conn.execute(
                    "UPDATE knowledge.bases SET deleted_at = now()"
                    " WHERE kb_id = (SELECT kb_id FROM knowledge.documents WHERE doc_id = %s)",
                    (doc,),
                )
            return await ingestor.blobs.get(key, sha256)

    racing = Ingestor(**{**ingestor.__dict__, "blobs": _Deleting()})
    assert await racing.ingest(doc) == "skipped"
    state = await _state(db, doc)
    assert (state["document"][0], state["chunks"], state["embedded"]) == ("embedding", [], 0)


async def test_a_base_language_sets_the_text_search_config_of_its_chunks(
    setup: tuple[RoleDatabase, Ingestor],
) -> None:
    """RAG-09.08 AC1: the base's language, chosen at creation, is its chunks' FTS config."""
    db, ingestor = setup
    service = KnowledgeBases(
        Settings(
            env="test",
            knowledge_enabled=True,
            checkpointer="postgres",
            postgres_dsn=SecretStr(db.app_dsn),
        ),
        lambda: _Connections(db.app_dsn),  # type: ignore[arg-type,return-value]
        lambda: ingestor.blobs,
    )
    docs = {}
    for language in ("german", "simple"):
        base = await service.create(_OWNER, language, "hosted", language)
        assert base.language == language
        doc = await _document(db, ingestor, "Die Häuser am Hafen wurden gestrichen.")
        async with await psycopg.AsyncConnection.connect(db.migrator_dsn, autocommit=True) as c:
            await c.execute(
                "UPDATE knowledge.documents SET kb_id = %s WHERE doc_id = %s", (base.kb_id, doc)
            )
        assert await ingestor.ingest(doc) == "ready"
        docs[language] = doc

    # Retrieval's text channel matches `tsv` with the base's config: only German stems
    # "Häuser" to the "Haus" of the query.
    rows = await _rows(
        db.migrator_dsn,
        "SELECT d.doc_id, c.ts_config::text,"
        " c.tsv @@ websearch_to_tsquery(b.ts_config, 'Haus') FROM knowledge.chunks c"
        " JOIN knowledge.documents d USING (doc_id) JOIN knowledge.bases b ON b.kb_id = c.kb_id",
    )
    found = {row[0]: row[1:] for row in rows}
    assert found[docs["german"]] == ("german", True)
    assert found[docs["simple"]] == ("simple", False)


async def test_a_document_deleted_while_it_is_parsed_is_not_embedded(
    setup: tuple[RoleDatabase, Ingestor], monkeypatch: pytest.MonkeyPatch
) -> None:
    db, ingestor = setup
    doc = await _document(db, ingestor)
    parse = Ingestor._parse

    async def deleted_meanwhile(self: Ingestor, *args: Any) -> Any:
        parsed = await parse(self, *args)
        async with await psycopg.AsyncConnection.connect(db.migrator_dsn, autocommit=True) as conn:
            await conn.execute("UPDATE knowledge.documents SET deleted_at = now()")
        return parsed

    monkeypatch.setattr(Ingestor, "_parse", deleted_meanwhile)
    embedded: list[Any] = []

    async def embed(*args: Any) -> list[list[float]]:
        embedded.append(args)
        return []

    monkeypatch.setattr("neuron_agent.knowledge.ingest.embed_passages", embed)
    assert await ingestor.ingest(doc) == "skipped"
    assert embedded == []
