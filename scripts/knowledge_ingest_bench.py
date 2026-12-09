# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Ingestion throughput with the real parser and embeddings (RAG-14.03). Local use only.

Uploads PDF and DOCX files through `KnowledgeBases.upload`, as the API does, and runs the real
`neuron-worker` (`worker.run`) in this process until every document is ready or failed. Each
ingestion's stage spans (`neuron.knowledge.ingest.<stage>`) give the time per stage; a
document's queue wait is from its upload to the start of its ingestion span. Never point it at a
database or a provider account holding real documents.

    # as the superuser: roles bench_migrator, bench_app and bench_worker, a database owned by
    # the migrator, CREATE EXTENSION vector, CREATE SCHEMA knowledge AUTHORIZATION bench_migrator
    export BENCH_MIGRATOR_DSN=...           # the migrator, for `setup`
    export APP_POSTGRES_DSN=... APP_POSTGRES_WORKER_DSN=... APP_POSTGRES_APP_ROLE=bench_app
    export APP_POSTGRES_WORKER_ROLE=bench_worker
    export APP_KNOWLEDGE_ENABLED=true APP_KNOWLEDGE_PARSER_URL=http://127.0.0.1:5001
    export APP_KNOWLEDGE_BLOB_ROOT=... APP_KNOWLEDGE_BLOB_LOCAL_ALLOWED=true NVIDIA_API_KEY=...
    uv run python -m scripts.knowledge_ingest_bench setup
    uv run python -m scripts.knowledge_ingest_bench run CORPUS_DIR > figures.json

`run` uploads every `.pdf` and `.docx` in CORPUS_DIR into one new base, all at once, so the
per-user cap on documents in flight (`APP_KNOWLEDGE_MAX_INGESTING_PER_USER`) must be at least
their number; the worker takes `APP_WORKER_CONCURRENCY` at a time.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import statistics
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import structlog
from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from neuron_agent.config.settings import Settings
from neuron_agent.knowledge import worker
from neuron_agent.knowledge.blobs import build_blob_store
from neuron_agent.knowledge.service import KnowledgeBases
from neuron_agent.observability import semconv
from neuron_agent.persistence.migrations import KnowledgeProfile, run_setup

MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
STAGES = ("policy", "fetch", "parse", "chunk", "embed", "write")
OWNER = hashlib.sha256(b"rag-14.03-bench").hexdigest()  # the shape of an owner key
POLL_SECONDS = 5.0
_DOCUMENTS = (
    "SELECT doc_id, title, status, error_code, page_count, created_at, updated_at"
    " FROM knowledge.documents WHERE kb_id = %s"
)


async def setup(settings: Settings) -> None:
    await run_setup(
        os.environ["BENCH_MIGRATOR_DSN"],
        app_role=settings.postgres_app_role,
        worker_role=settings.postgres_worker_role,
        knowledge=True,
        knowledge_profile=KnowledgeProfile(
            settings.knowledge_embedding_provider,
            settings.knowledge_embedding_model,
            settings.knowledge_embedding_dimensions,
        ),
    )


def _secret(value: Any) -> str:
    assert value is not None  # nosec B101 - local use; the settings must be given
    return str(value.get_secret_value())


def stage_times(spans: list[ReadableSpan]) -> dict[str, dict[str, Any]]:
    """Per document (by the ingestion span's doc id): its start and each stage's seconds."""
    by_trace: dict[int, dict[str, Any]] = {}
    for span in spans:
        assert span.start_time is not None and span.end_time is not None  # nosec B101
        entry = by_trace.setdefault(span.context.trace_id, {"stages": {}})
        seconds = (span.end_time - span.start_time) / 1e9
        if span.name == semconv.KNOWLEDGE_INGEST_SPAN:
            attributes = span.attributes or {}
            entry["doc_id"] = attributes.get(semconv.NEURON_KNOWLEDGE_DOC_ID)
            entry["chunks"] = attributes.get(semconv.NEURON_KNOWLEDGE_CHUNKS, 0)
            entry["start_ns"], entry["seconds"] = span.start_time, seconds
        elif span.name.startswith(semconv.KNOWLEDGE_INGEST_SPAN + "."):
            stage = span.name.removeprefix(semconv.KNOWLEDGE_INGEST_SPAN + ".")
            entry["stages"][stage] = entry["stages"].get(stage, 0.0) + seconds
    # A retried document has one trace per attempt; keep the attempt that finished it.
    final: dict[str, dict[str, Any]] = {}
    for entry in by_trace.values():
        doc = entry.get("doc_id")
        if doc is not None and (doc not in final or entry["start_ns"] > final[doc]["start_ns"]):
            final[str(doc)] = entry
    return final


def summary(documents: list[dict[str, Any]], stages: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Pages a minute over the whole run, time per stage, the queue wait and the slowest stage."""
    rows = []
    for doc in documents:
        timing = stages.get(str(doc["doc_id"]), {"stages": {}})
        uploaded = doc["created_at"].timestamp()
        started = timing.get("start_ns", 0) / 1e9
        rows.append(
            {
                "title": doc["title"],
                "status": doc["status"],
                "error_code": doc["error_code"],
                "pages": doc["page_count"],
                "chunks": timing.get("chunks", 0),
                "queue_wait_s": round(started - uploaded, 1) if started else None,
                "ingest_s": round(timing.get("seconds", 0.0), 1),
                "stages_s": {s: round(timing["stages"].get(s, 0.0), 2) for s in STAGES},
            }
        )
    ready = [r for r in rows if r["status"] == "ready"]
    first = min(d["created_at"] for d in documents).timestamp()
    last = max(d["updated_at"] for d in documents).timestamp()
    wall = last - first
    pages = sum(r["pages"] or 0 for r in ready)
    chunks = sum(r["chunks"] for r in ready)
    totals = {s: round(sum(r["stages_s"][s] for r in ready), 1) for s in STAGES}
    busy = sum(totals.values()) or 1.0
    waits = [r["queue_wait_s"] for r in rows if r["queue_wait_s"] is not None]
    return {
        "documents": len(rows),
        "ready": len(ready),
        "pages": pages,
        "chunks": chunks,
        "wall_s": round(wall, 1),
        "pages_per_minute": round(pages / (wall / 60), 1) if wall else None,
        "stage_total_s": totals,
        "stage_share": {s: round(totals[s] / busy, 3) for s in STAGES},
        "parse_s_per_page": round(totals["parse"] / pages, 2) if pages else None,
        "embed_s_per_chunk": round(totals["embed"] / chunks, 3) if chunks else None,
        "queue_wait_s": {
            "p50": round(statistics.median(waits), 1) if waits else None,
            "max": max(waits, default=None),
        },
        "limiting_stage": max(STAGES, key=lambda s: totals[s]),
        "per_document": rows,
    }


async def run(settings: Settings, corpus: Path) -> dict[str, Any]:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    files = sorted(p for p in corpus.iterdir() if p.suffix in MEDIA_TYPES)
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        _secret(settings.postgres_dsn),
        kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0},
        open=False,
    )
    await pool.open()
    try:
        blobs = build_blob_store(settings)
        service = KnowledgeBases(settings, lambda: pool, lambda: blobs)
        base = await service.create(OWNER, f"ingest-bench-{uuid.uuid4().hex[:8]}", "hosted")
        started = time.perf_counter()
        for path in files:
            await service.upload(
                OWNER,
                base.kb_id,
                data=path.read_bytes(),
                claimed_type=MEDIA_TYPES[path.suffix],
                title=path.name,
                idempotency_key=None,
            )
        upload_s = time.perf_counter() - started
        running = asyncio.create_task(worker.run(settings))
        try:
            while True:
                await asyncio.sleep(POLL_SECONDS)
                if running.done():
                    running.result()  # the worker stopped: raise its error
                async with pool.connection() as conn:
                    documents = await (await conn.execute(_DOCUMENTS, (base.kb_id,))).fetchall()
                if all(d["status"] in {"ready", "failed"} for d in documents):
                    break
        finally:
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)
    finally:
        await pool.close()
    figures = summary(documents, stage_times(list(exporter.get_finished_spans())))
    figures["upload_s"] = round(upload_s, 1)
    figures["settings"] = {
        "worker_concurrency": settings.worker_concurrency,
        "embedding_provider": settings.knowledge_embedding_provider,
        "embedding_model": settings.knowledge_embedding_model,
        "embedding_dimensions": settings.knowledge_embedding_dimensions,
        "embedding_batch_size": settings.knowledge_embedding_batch_size_effective,
        "chunk_max_tokens": settings.knowledge_chunk_max_tokens,
        "cpus": os.cpu_count(),
    }
    return figures


def main(argv: list[str]) -> None:
    structlog.configure(logger_factory=structlog.PrintLoggerFactory(sys.stderr))
    settings = Settings()
    if argv[:1] == ["setup"]:
        asyncio.run(setup(settings))
    elif argv[:1] == ["run"] and len(argv) == 2:
        print(json.dumps(asyncio.run(run(settings, Path(argv[1]))), indent=2, default=str))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
