# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The ingestion benchmark's arithmetic (RAG-14.03, scripts/knowledge_ingest_bench.py)."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import set_span_in_context
from scripts.knowledge_ingest_bench import STAGES, stage_times, summary

from neuron_agent.observability import semconv

INGEST = Path(__file__).resolve().parents[2] / "src" / "neuron_agent" / "knowledge" / "ingest.py"
T0 = 1_800_000_000  # seconds since the epoch


def _ingestion(doc: str, start: float, stages: dict[str, float], chunks: int) -> list[ReadableSpan]:
    """One ingestion's spans: its parent from `start` and the stages one after another."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("test")
    ns = int(start * 1e9)
    attributes: dict[str, str | int] = {
        semconv.NEURON_KNOWLEDGE_DOC_ID: doc,
        semconv.NEURON_KNOWLEDGE_CHUNKS: chunks,
    }
    parent = tracer.start_span(semconv.KNOWLEDGE_INGEST_SPAN, start_time=ns, attributes=attributes)
    context = set_span_in_context(parent)
    for name, seconds in stages.items():
        span = tracer.start_span(f"{semconv.KNOWLEDGE_INGEST_SPAN}.{name}", context, start_time=ns)
        ns += int(seconds * 1e9)
        span.end(end_time=ns)
    parent.end(end_time=ns)
    return list(exporter.get_finished_spans())


def _document(doc: str, uploaded: float, done: float, pages: int | None) -> dict[str, Any]:
    return {
        "doc_id": uuid.UUID(doc),
        "title": f"{doc[:4]}.pdf",
        "status": "ready",
        "error_code": None,
        "page_count": pages,
        "created_at": datetime.fromtimestamp(uploaded, UTC),
        "updated_at": datetime.fromtimestamp(done, UTC),
    }


def test_the_stages_are_the_ones_the_worker_times_for_an_uploaded_file() -> None:
    timed = re.findall(r'_stage\("(\w+)"\)', INGEST.read_text("utf-8"))
    assert set(STAGES) == set(timed) - {"download"}  # download is for web pages only


def test_a_retried_document_counts_its_final_attempt_only() -> None:
    doc = str(uuid.uuid4())
    first = _ingestion(doc, T0, {"parse": 5.0}, chunks=0)
    second = _ingestion(doc, T0 + 60, {"parse": 2.0, "embed": 1.0}, chunks=3)
    [(key, entry)] = stage_times(first + second).items()
    assert key == doc
    assert entry["stages"] == {"parse": 2.0, "embed": 1.0}
    assert entry["chunks"] == 3


def test_the_summary_gives_pages_a_minute_stage_totals_waits_and_the_limiting_stage() -> None:
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    spans = _ingestion(a, T0 + 1, {"parse": 20.0, "chunk": 0.1, "embed": 8.0, "write": 0.5}, 10)
    spans += _ingestion(b, T0 + 31, {"parse": 10.0, "embed": 4.0, "write": 0.5}, 5)
    documents = [_document(a, T0, T0 + 30, pages=20), _document(b, T0, T0 + 60, pages=10)]
    figures = summary(documents, stage_times(spans))
    assert figures["pages"] == 30
    assert figures["chunks"] == 15
    assert figures["wall_s"] == 60.0
    assert figures["pages_per_minute"] == 30.0
    assert figures["stage_total_s"]["parse"] == 30.0
    assert figures["stage_total_s"]["embed"] == 12.0
    assert figures["parse_s_per_page"] == 1.0
    assert figures["embed_s_per_chunk"] == 0.8
    assert figures["queue_wait_s"] == {"p50": 16.0, "max": 31.0}
    assert figures["limiting_stage"] == "parse"


def test_a_document_without_pages_adds_none_and_a_failed_one_is_not_counted() -> None:
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    spans = _ingestion(a, T0, {"parse": 2.0, "embed": 1.0}, 4)
    spans += _ingestion(b, T0, {"parse": 9.0}, 0)
    failed = _document(b, T0, T0 + 10, pages=None) | {"status": "failed", "error_code": "x"}
    figures = summary([_document(a, T0, T0 + 10, pages=None), failed], stage_times(spans))
    assert figures["ready"] == 1
    assert figures["pages"] == 0
    assert figures["pages_per_minute"] == 0.0
    assert figures["stage_total_s"]["parse"] == 2.0
