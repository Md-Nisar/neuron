"""EVAL-01 (#813): the live system on TAT-QA and CUAD documents, each in a base of its own.

Every case's document is uploaded as the API uploads it (`KnowledgeBases.upload`, which stores
the file and queues its job) into a knowledge base owned by that case's own user, and the
ingestion worker (`neuron-worker`'s app, on the worker role) parses, chunks and embeds it with
the configured provider. Then each case is asked through `AgentService` by its user, who can
use only that base, and graded by `tests/evals/knowledge_eval01.py` against the benchmark's own
answer; a CUAD clause is graded on the passages the answer cites.

Not a gate: the outcome goes to `APP_KNOWLEDGE_EVAL_REPORT` (labels and rates with Wilson 95%
intervals, per source and type, no text), and each answer's text to `APP_KNOWLEDGE_EVAL_ANSWERS`
(JSON Lines), to check the grading by hand. `APP_KNOWLEDGE_EVAL01_CASES` (ids, comma-separated)
runs only those cases. Live and billed (`integration`): run it with `APP_DEFAULT_MODEL` set and
`-o faulthandler_timeout=36000`.
"""

from __future__ import annotations

import gzip
import json
import os
import time
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import anyio
import psycopg
import pytest
from pydantic import SecretStr
from test_postgres_knowledge_api import _Connections
from test_postgres_knowledge_tables import _knowledge_db, worker  # noqa: F401
from test_postgres_roles import RoleDatabase, role_db, roles  # noqa: F401
from tests.evals.knowledge_eval01 import grade_cuad, grade_tatqa, wilson

from neuron_agent.config.settings import Settings
from neuron_agent.errors.base import AgentStepLimitError, RateLimitError
from neuron_agent.evaluation import RequestThrottle, throttled_model_calls
from neuron_agent.knowledge import jobs
from neuron_agent.knowledge import worker as neuron_worker
from neuron_agent.knowledge.blobs import build_blob_store
from neuron_agent.knowledge.parsing import MARKDOWN
from neuron_agent.knowledge.service import KnowledgeBases
from neuron_agent.schemas.agent import AgentRequest, AgentResponse
from neuron_agent.security.auth import Principal, principal_owner_key
from neuron_agent.services.agent_service import AgentService

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

EVAL01 = Path("tests/fixtures/knowledge/eval01")
ISSUER = "https://neuron-eval.invalid"
PERMISSIONS = frozenset(
    {"agent:invoke", "tools:list_knowledge_bases", "tools:search_knowledge",
     "tools:get_document_excerpt", "tools:query_table"}
)  # fmt: skip
# As the hard set's run: the free tier's limit is shared with embeddings and reranks.
MODEL_CALLS_PER_MINUTE = 20
RATE_LIMIT_PAUSE_SECONDS = 300
INGEST_WAIT_SECONDS = 1_800
LABELS = ("correct", "partial", "incorrect", "false_refusal", "hallucination")


def _settings(db: RoleDatabase, worker_dsn: str, nvidia_key: str, blobs: Path) -> Settings:
    return Settings(
        env="test",
        checkpointer="postgres",
        postgres_dsn=SecretStr(db.app_dsn),
        postgres_worker_dsn=SecretStr(worker_dsn),
        knowledge_enabled=True,
        knowledge_embedding_provider="nvidia",
        knowledge_reranker_timeout_seconds=15,
        knowledge_blob_root=str(blobs),
        knowledge_blob_local_allowed=True,
        nvidia_api_key=SecretStr(nvidia_key),
        auth_mode="jwt",
        auth_issuer=ISSUER,
        auth_audience="neuron-eval",
        auth_jwks_url=f"{ISSUER}/jwks.json",
        identity_hash_key=SecretStr(uuid.uuid4().hex),
        user_token_budget=10_000_000,
    )


def _principal(case_id: str) -> Principal:
    expires = datetime.now(UTC) + timedelta(hours=12)
    return Principal(ISSUER, f"eval01-{case_id}", PERMISSIONS, None, expires)


async def _ingest(
    db: RoleDatabase, settings: Settings, cases: list[dict[str, Any]], docs: dict[str, Any]
) -> None:
    """Each case's document uploaded into its user's own base, then ingested by the worker."""
    bases = KnowledgeBases(
        settings,
        lambda: _Connections(db.app_dsn),  # type: ignore[arg-type,return-value]
        lambda: build_blob_store(settings),
    )
    key = settings.identity_hash_key
    assert key is not None
    for case in cases:
        owner = principal_owner_key(_principal(case["id"]), key.get_secret_value())
        base = await bases.create(owner, f"EVAL-01 {case['id']}", "hosted")
        doc = docs[case["document"]]
        await bases.upload(
            owner,
            base.kb_id,
            data=f"# {doc['title']}\n\n{doc['text']}".encode(),
            claimed_type=MARKDOWN,
            title=f"{doc['title']}.md",
            idempotency_key=None,
        )
    app = neuron_worker.build_app(settings)
    deadline = time.monotonic() + INGEST_WAIT_SECONDS
    async with app.open_async():
        while time.monotonic() < deadline:
            await app.run_worker_async(
                queues=[jobs.QUEUE], wait=False, install_signal_handlers=False
            )
            states = Counter(await _statuses(db))
            if set(states) <= {"ready", "failed"}:
                break
            await anyio.sleep(10)  # a retried job waits out its backoff
    assert states == {"ready": len(cases)}, f"ingestion did not finish: {states}"


async def _statuses(db: RoleDatabase) -> list[str]:
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn) as conn:
        cursor = await conn.execute("SELECT status::text FROM knowledge.documents")
        return [row[0] for row in await cursor.fetchall()]


async def _chunk_texts(db: RoleDatabase, ids: list[uuid.UUID]) -> list[str]:
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn) as conn:
        cursor = await conn.execute(
            "SELECT text FROM knowledge.chunks WHERE chunk_id = ANY(%s)", (ids,)
        )
        return [row[0] for row in await cursor.fetchall()]


async def _ask(service: AgentService, case: dict[str, Any]) -> AgentResponse | None:
    """The reply, or None at the step limit; a rate limit is waited out once."""
    request = AgentRequest(message=case["question"])
    for attempt in range(2):
        try:
            reply = await service.invoke(request, principal=_principal(case["id"]))
        except AgentStepLimitError:
            return None
        except RateLimitError:
            if attempt:
                raise
            await anyio.sleep(RATE_LIMIT_PAUSE_SECONDS)
            continue
        assert isinstance(reply, AgentResponse)
        return reply
    raise AssertionError("unreachable")


def _report(dataset: dict[str, Any], runs: list[dict[str, Any]]) -> dict[str, Any]:
    def rates(rows: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(rows)
        counts = Counter(r["label"] for r in rows)
        out: dict[str, Any] = {"cases": n}
        for label in LABELS:
            out[label] = {"n": counts[label], "rate": round(counts[label] / n, 3) if n else None,
                          "wilson_95": wilson(counts[label], n)}  # fmt: skip
        # an absent clause has no span a citation could hold, so its citations are not counted
        cited = [r for r in rows if r.get("cited") and r["type"] != "absent"]
        hit = sum(r["cited_hits"] for r in cited)
        total = sum(r["cited"] for r in cited)
        out["citation_precision"] = round(hit / total, 3) if total else None
        return out

    groups: dict[str, list[dict[str, Any]]] = {"all": runs}
    for r in runs:
        groups.setdefault(r["source"], []).append(r)
        groups.setdefault(f"{r['source']}:{r['type']}", []).append(r)
    return {
        "set": dataset["version"],
        "model": os.environ.get("APP_DEFAULT_MODEL"),
        "caveat": "public benchmarks may be in the model's training data: indicative only",
        "results": {name: rates(rows) for name, rows in sorted(groups.items())},
        "cases": [{k: v for k, v in r.items() if k != "answer"} for r in runs],
    }


async def test_the_eval01_baseline(
    live_provider: str,
    live_nvidia_key: str,
    role_db: RoleDatabase,  # noqa: F811
    worker: tuple[str, str],  # noqa: F811
    tmp_path: Path,
) -> None:
    dataset = json.loads((EVAL01 / "cases.json").read_text(encoding="utf-8"))
    raw = gzip.decompress((EVAL01 / dataset["documents_file"]).read_bytes())
    docs = {d["id"]: d for d in json.loads(raw)["documents"]}
    cases = dataset["cases"]
    if only := os.environ.get("APP_KNOWLEDGE_EVAL01_CASES"):
        cases = [c for c in cases if c["id"] in only.split(",")]
    worker_dsn = await _knowledge_db(role_db, worker)
    assert worker_dsn is not None
    settings = _settings(role_db, worker_dsn, str(live_nvidia_key), tmp_path / "blobs")
    await _ingest(role_db, settings, cases, docs)

    answers = Path(p) if (p := os.environ.get("APP_KNOWLEDGE_EVAL_ANSWERS")) else None
    runs: list[dict[str, Any]] = []
    errors: list[str] = []
    service = AgentService(settings)
    await service.startup()
    try:
        with throttled_model_calls(RequestThrottle(MODEL_CALLS_PER_MINUTE)):
            for case in cases:
                started = time.monotonic()
                try:
                    reply = await _ask(service, case)
                except Exception as exc:  # an infrastructure error: recorded, not scored
                    errors.append(f"{case['id']}: {type(exc).__name__}")
                    continue
                text = reply.answer if reply else ""
                abstained = (
                    reply is None
                    or reply.refused
                    or (reply.grounded is False and not reply.citations)
                )
                ids = [c.chunk_id for c in (reply.citations or []) if c.chunk_id] if reply else []
                cited = await _chunk_texts(role_db, ids) if ids else []
                if case["source"] == "tatqa":
                    label = grade_tatqa(case, text, abstained)
                    hits = len(cited)  # one document per base: any citation is of it
                else:
                    label = grade_cuad(case, text, abstained, cited)
                    hits = sum(grade_cuad(case, "", False, [c]) == "correct" for c in cited)
                runs.append({
                    "case": case["id"], "source": case["source"], "type": case["type"],
                    "label": label, "abstained": abstained, "step_limit": reply is None,
                    "cited": len(cited), "cited_hits": hits,
                    "seconds": round(time.monotonic() - started, 1),
                })  # fmt: skip
                if answers is not None:
                    with answers.open("a", encoding="utf-8") as out:
                        out.write(json.dumps({"case": case["id"], "answer": text}) + "\n")
    finally:
        await service.shutdown()

    report = _report(dataset, runs) | {"infrastructure_errors": errors}
    if path := os.environ.get("APP_KNOWLEDGE_EVAL_REPORT"):
        Path(path).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["results"]["all"]))  # noqa: T201 - the recorded outcome
    assert len(runs) + len(errors) == len(cases)
