"""CPU-heavy ingestion work runs in a worker thread, not on the event loop."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import anyio
import pytest

from neuron_agent.config.settings import Settings
from neuron_agent.knowledge import blobs as blobs_module
from neuron_agent.knowledge import service as service_module
from neuron_agent.knowledge.blobs import LocalBlobStore
from neuron_agent.knowledge.chunking import chunk_document
from neuron_agent.knowledge.ingest import Ingestor
from neuron_agent.knowledge.parsing import Limits, PlainTextParser
from neuron_agent.knowledge.service import KnowledgeBases
from neuron_agent.knowledge.tables import extract_tables

pytestmark = pytest.mark.anyio


@pytest.fixture
def threaded(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Every function sent to a worker thread, in order."""
    sent: list[Any] = []
    run_sync = anyio.to_thread.run_sync

    async def recorded(fn: Any, *args: Any, **kwargs: Any) -> Any:
        sent.append(fn)
        return await run_sync(fn, *args, **kwargs)

    monkeypatch.setattr(anyio.to_thread, "run_sync", recorded)
    return sent


async def _one(data: bytes) -> AsyncIterator[bytes]:
    yield data


async def test_a_fetched_blob_is_hashed_in_a_thread(tmp_path: Path, threaded: list[Any]) -> None:
    store = LocalBlobStore(tmp_path)
    blob = await store.put(_one(b"some text"), max_bytes=1_000)
    threaded.clear()

    assert await store.get(blob.key, blob.sha256) == b"some text"

    assert len(threaded) == 1
    assert threaded[0].__module__ == blobs_module.__name__  # the hashing closure


async def test_chunking_and_table_extraction_run_in_a_thread(threaded: list[Any]) -> None:
    class _Blobs:
        async def get(self, key: str, sha256: str) -> bytes:
            return b"# Heading\n\n" + b"Some words. " * 200

    ingestor = Ingestor(
        connect=None,  # type: ignore[arg-type]
        blobs=_Blobs(),  # type: ignore[arg-type]
        parsers=(PlainTextParser(),),
        embeddings=None,  # type: ignore[arg-type]
        limits=Limits(100_000, 10, 50_000),
        chunk_max_tokens=100,
        policy="allow_hosted",
    )
    row = {"blob_key": "k", "sha256": "0" * 64, "mime_type": "text/plain"}

    chunks, _, _ = await ingestor._parse(row, uuid.uuid4())

    assert len(chunks) > 1
    assert chunk_document in threaded
    assert extract_tables in threaded


async def test_an_upload_is_hashed_in_a_thread(
    monkeypatch: pytest.MonkeyPatch, threaded: list[Any]
) -> None:
    class _Found(Exception):
        pass

    hashes: list[str] = []

    async def existing(_owner: Any, _roles: Any, _kb: Any, sha256: str, _key: Any) -> Any:
        hashes.append(sha256)
        raise _Found

    bases = KnowledgeBases(Settings(env="test"), lambda: None)
    monkeypatch.setattr(bases, "_existing", existing)
    data = b"plain text " * 100

    with pytest.raises(_Found):
        await bases.upload(
            "a" * 64, uuid.uuid4(), data=data, claimed_type="text/plain", title="t",
            idempotency_key=None,
        )  # fmt: skip

    assert hashes == [hashlib.sha256(data).hexdigest()]
    assert [fn.__module__ for fn in threaded][-1] == service_module.__name__
