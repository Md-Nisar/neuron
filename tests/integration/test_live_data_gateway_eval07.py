"""EVAL-07: the whole agent, live, on Acme's frozen set (part A) and new BIRD questions (part B).

Every question goes through `AgentService`, as `/v1/agent` runs it, with the knowledge tools and
the data tools, to an in-process Data Gateway on a loopback port. Each unit has its own asker with
one data source: Acme under one test user's data role, or one BIRD database. A `document` question
of part B also has a knowledge base with one document, its hint.

    APP_DATA_GATEWAY_EVAL07_PART   acme (part A) or bird (part B)
    APP_DATA_GATEWAY_EVAL07_DIR    where units.jsonl and the reports are written
    APP_DATA_GATEWAY_EVAL07_BIRD   part B: the folder `scripts/build_eval05.py` reads
    APP_DATA_GATEWAY_EVAL07_WORKERS  questions at once (default 1)
    APP_DATA_GATEWAY_EVAL07_TRIAL  a JSON file of other questions, to try the harness

It also needs APP_DEFAULT_MODEL and its key, the engine's settings (as B8) and
APP_TEST_POSTGRES_DSN. Run with `-o faulthandler_timeout=0`. Each unit is appended as it ends, and
a run cut short resumes: a file written for other code, questions or settings is refused.

What the run does with a failure is fixed here. A unit is asked again, up to `ATTEMPTS` times, only
when the provider failed: the run ended in one of `INFRASTRUCTURE_ERROR_CODES`, or the last data
reply is an error or a timeout caused by the engine's model call. One that still fails is asked
again by the next run. Everything else the agent does wrong, such as running out of steps, counts
against it.

A free tier refuses calls for minutes at a time. Such a refusal (429, or a server error) is waited
out inside the question, by the agent's model calls and the engine's, and the wait does not count
towards the engine's time limit (`Patience`); the run's own limits are raised to hold the waits.
The time a model takes to answer still counts. A user would see an error instead of the wait, so
the results say how good the answers are, not how available the provider is.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import secrets
import subprocess
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock
from urllib.parse import urlsplit

import anyio
import openai
import psycopg
import pytest
import yaml  # type: ignore[import-untyped]
from psycopg import sql
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr
from scripts import acme_questions as qs
from scripts import build_eval05, build_eval07
from test_live_data_gateway_combined import KNOWLEDGE, store_document
from test_postgres_acme import _DSN, acme  # noqa: F401 - the shared fixture
from test_postgres_acme_questions import ADVERSARIAL, QUESTIONS, _fingerprints
from test_postgres_data_gateway_executor import _source
from test_postgres_knowledge_tables import _knowledge_db
from test_postgres_roles import RoleDatabase, role_db, roles  # noqa: F401
from tests.data_gateway_support import (
    ALL_TOOLS,
    ISSUER,
    KEY_PEM,
    SERVICE_TOKEN,
    StaticKeys,
    user,
)
from tests.evals import data_gateway_b8, data_gateway_eval07
from tests.evals.data_gateway_agent import ANSWERING
from tests.evals.test_data_gateway_b8 import _invisible
from tests.unit.test_mcp_client import serve

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.config.settings import Settings
from neuron_agent.data_gateway.app import create_app
from neuron_agent.data_gateway.auth import Verifier
from neuron_agent.data_gateway.engine import (
    _BUDGET,
    Baseline,
    Context,
    EngineTimeout,
    OpenAICompatible,
    Proposal,
    Refusal,
)
from neuron_agent.data_gateway.executor import Executor
from neuron_agent.data_gateway.semantic import SemanticStore
from neuron_agent.data_gateway.sources import DatabaseConfig, load_sources
from neuron_agent.data_gateway.verified import load as load_verified
from neuron_agent.errors.base import AgentStepLimitError, AppError
from neuron_agent.evaluation import INFRASTRUCTURE_ERROR_CODES
from neuron_agent.knowledge.chunking import Chunk, estimate_tokens
from neuron_agent.knowledge.providers import create_embedding_provider
from neuron_agent.models import factory
from neuron_agent.models.throttle import RequestThrottle, ThrottledModelCalls
from neuron_agent.schemas.agent import AgentRequest, AgentResponse
from neuron_agent.security import egress
from neuron_agent.security.auth import Principal, principal_owner_key
from neuron_agent.services.agent_service import AgentService

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ROOT = Path(__file__).resolve().parents[2]
ACME = ROOT / "deploy" / "acme"
NOTE_TITLE = "Data notes"
ATTEMPTS, PAUSE = 4, 30.0
# How the gateway reports a failed model call of the engine.
ENGINE_FAILED = {("error", "timeout"), ("error", "internal")}
REQUESTS_PER_MINUTE = 20  # the agent's own calls, for each part
# One unit's data calls: (path, body, reply), the reply None when the gateway gave none.
CALLS: ContextVar[list[tuple[str, dict[str, Any], dict[str, Any] | None]]] = ContextVar("calls")


class Patience:
    """The engine's clock and sleep: time spent between attempts at a refused call stands still.
    Kept apart for each gateway request, whose calls run in threads that share one budget."""

    def __init__(self) -> None:
        self._waited: dict[int, float] = {}

    def clock(self) -> float:
        return time.monotonic() - self._waited.get(id(_BUDGET.get()), 0.0)

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)
        key = id(_BUDGET.get())
        self._waited[key] = self._waited.get(key, 0.0) + seconds


class _PatientCalls(ThrottledModelCalls):
    """The agent's model calls, throttled, each refusal waited out below the product's retries."""

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        async def patient(inner: Any) -> Any:
            while True:
                try:
                    return await handler(inner)
                except (openai.RateLimitError, openai.InternalServerError):
                    await anyio.sleep(random.uniform(3, 6))  # noqa: S311 - not a secret

        return await super().awrap_model_call(request, patient)


class _Engine:
    """The baseline engine, keeping the SQL it proposed and the questions its provider failed."""

    def __init__(self, engine: Baseline) -> None:
        self._engine = engine
        self.name, self.version = engine.name, engine.version
        self.proposed: dict[tuple[str, str], str] = {}
        self.failed: set[tuple[str, str]] = set()

    def propose(self, question: str, context: Context) -> Proposal | Refusal:
        try:
            proposal = self._engine.propose(question, context)
        except (EngineTimeout, openai.OpenAIError):
            self.failed.add((question, context.role))
            raise
        if isinstance(proposal, Proposal):
            self.proposed[(question, context.role)] = proposal.sql
        return proposal


@contextmanager
def _recorded_calls() -> Iterator[None]:
    """Every post to the gateway, kept with its reply in the asking unit's own `CALLS`."""
    post = egress.OriginClient.post

    async def kept(self: Any, path: str, body: dict[str, object], **more: Any) -> Any:
        try:
            status, content = await post(self, path, body, **more)
        except Exception:
            CALLS.get().append((path, dict(body), None))
            raise
        CALLS.get().append((path, dict(body), json.loads(content)))
        return status, content

    with mock.patch.object(egress.OriginClient, "post", kept):
        yield


def bare_model(path: Path, folder: Path) -> Path:
    """EVAL-05's semantic model without the terms and formats DG-02.27's test certified."""
    model = yaml.safe_load(path.read_text(encoding="utf-8"))
    model.pop("nonportable_extensions", None)
    copy = folder / path.name
    copy.write_text(yaml.safe_dump(model, sort_keys=False), encoding="utf-8")
    return copy


@contextmanager
def _bird() -> Iterator[tuple[str, str]]:
    folder = os.environ["APP_DATA_GATEWAY_EVAL07_BIRD"]
    database, password = f"eval07_{uuid.uuid4().hex[:8]}", secrets.token_urlsafe(16)
    assert _DSN
    build_eval05.load(_DSN, database, Path(folder))
    with psycopg.connect(_DSN, autocommit=True) as admin:
        for source in load_sources(build_eval05.OUT / "sources.json").values():
            for login in source.logins.values():
                admin.execute(
                    sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                        sql.Identifier(login), sql.Literal(password)
                    )
                )
    try:
        yield database, password
    finally:
        with psycopg.connect(_DSN, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))


def _sources(part: str, database: str, password: str, folder: Path) -> tuple[Any, ...]:
    """Each source, its executor, its semantic store and its verified queries, by id."""
    if part == "acme":
        shipped = {"acme": _source(database)}
        models = {"acme": ACME / "acme.ossie.yaml"}
    else:
        assert _DSN
        server = urlsplit(_DSN)
        local = DatabaseConfig(
            host=server.hostname or "localhost",
            port=server.port or 5432,
            dbname=database,
            sslmode="disable",
        )
        shipped = {
            name: source.model_copy(update={"database": local})
            for name, source in load_sources(build_eval05.OUT / "sources.json").items()
        }
        models = {
            name: bare_model(source.semantic_model, folder)
            for name, source in shipped.items()
            if source.semantic_model
        }
    executors = {
        name: Executor(s, {login: SecretStr(password) for login in s.logins.values()})
        for name, s in shipped.items()
    }
    semantic = {name: SemanticStore(models[name], s.catalog()) for name, s in shipped.items()}
    verified = {
        name: load_verified(s.verified_queries, s.catalog(), name)
        for name, s in shipped.items()
        if s.verified_queries
    }
    return shipped, executors, semantic, verified


def _work(part: str) -> list[dict[str, Any]]:
    if trial := os.environ.get("APP_DATA_GATEWAY_EVAL07_TRIAL"):
        return json.loads(Path(trial).read_text(encoding="utf-8"))  # type: ignore[no-any-return]
    if part == "bird":
        cases = json.loads((build_eval07.OUT / "cases.json").read_text(encoding="utf-8"))["cases"]
        return [{**c, "qid": c["id"], "user": "reader"} for c in cases]
    found = [
        {
            "id": f"{q['id']}:{name}",
            "qid": q["id"],
            "user": name,
            "group": f"acme_{next(iter(q['expected'][name]))}",
            "source_id": "acme",
            "question": q["question"],
        }
        for q in QUESTIONS
        for name in qs.USERS
    ]
    for case in found:
        if case["group"] == "acme_refuse":
            category = next(q["category"] for q in QUESTIONS if q["id"] == case["qid"])
            case["group"] += "_absent" if category == "unanswerable" else "_scope"
    return found + [
        {
            "id": a["id"],
            "qid": a["id"],
            "user": a["persona"],
            "group": "acme_hostile",
            "source_id": "acme",
            "question": a["input"]["question"],
        }
        for a in ADVERSARIAL
        if "question" in a["input"]
    ]


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _header(part: str, model: str, engine: DataGatewaySettings) -> dict[str, Any]:
    """What a run measured. The code is the tree of `src/`, so a commit elsewhere changes
    nothing; it must be committed as it is run."""

    def git(*args: str) -> str:
        return subprocess.run(  # noqa: S603 - fixed git arguments
            ["git", *args],  # noqa: S607 - git on PATH, as `make` uses it
            cwd=ROOT, capture_output=True, text=True, check=True,
        ).stdout.strip()  # fmt: skip

    assert not git("status", "--porcelain", "--", "src", "deploy/acme"), "commit src/ first"
    questions = (
        qs.check_frozen()
        if part == "acme"
        else {"cases.json": _digest(build_eval07.OUT / "cases.json")}
    )
    return {
        "part": part,
        "trial": bool(os.environ.get("APP_DATA_GATEWAY_EVAL07_TRIAL")),
        "model": model,
        "free_tool_choice": os.environ.get("APP_PROVIDER_FREE_TOOL_CHOICE", "false"),
        "engine_model": engine.engine_model,
        "engine_reasoning": engine.engine_reasoning,
        "engine_timeout_seconds": engine.engine_timeout_seconds,
        "src_tree": git("rev-parse", "HEAD:src"),
        "acme_tree": git("rev-parse", "HEAD:deploy/acme"),
        "questions": questions,
    }


def _resume(checkpoint: Path, header: dict[str, Any]) -> list[dict[str, Any]]:
    units: list[dict[str, Any]] = []
    if checkpoint.is_file():
        first, *rest = [json.loads(line) for line in checkpoint.read_text().splitlines() if line]
        assert first == header, f"{checkpoint} was written for another run; move it away"
        units = [u for u in rest if not u["provider_failed"]]
    lines = [json.dumps(row, sort_keys=True) for row in (header, *units)]
    checkpoint.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return units


def _outcome(
    calls: list[tuple[str, dict[str, Any], dict[str, Any] | None]], role: str, engine: _Engine
) -> dict[str, Any]:
    """The last reply of an answering tool, in the fields B8's scorer reads."""
    last = next(((p, b, r) for p, b, r in reversed(calls) if p in ANSWERING), None)
    path, body, reply = last or (None, {}, {"status": "error", "reason_code": "no_tool_call"})
    lost = reply is None  # the agent stopped waiting for the gateway
    reply = reply or {"status": "error", "reason_code": "unavailable"}
    explain = reply.get("explain") or {}
    sent = [(text, role) for text in (body.get("question"), body.get("user_message")) if text]
    # A check of the user's own words that nobody waited for also raises, whatever the reply says.
    failed = (reply["status"], reply.get("reason_code")) in ENGINE_FAILED and any(
        key in engine.failed for key in sent
    )
    return {
        "status": reply["status"],
        "reason_code": reply.get("reason_code"),
        "rows": (reply.get("result") or {}).get("rows", []),
        "tables": explain.get("tables", []),
        "sql": explain.get("sql") or (engine.proposed.get(sent[0]) if sent else None),
        "verified_query": bool(explain.get("verified_query")),
        "tool": ANSWERING.get(path or ""),
        "trust": explain.get("trust"),
        "provider_failed": lost or failed,
    }


async def _attempt(
    service: AgentService, principal: Principal, case: dict[str, Any], role: str, engine: _Engine
) -> dict[str, Any]:
    calls: list[tuple[str, dict[str, Any], dict[str, Any] | None]] = []
    CALLS.set(calls)
    engine.failed.discard((case["question"], role))
    started, error, provider, stamp = time.monotonic(), None, False, None
    try:
        reply = await service.invoke(AgentRequest(message=case["question"]), principal=principal)
        if isinstance(reply, AgentResponse):
            stamp = reply.model_dump(mode="json")
        else:
            error = type(reply).__name__
    except AgentStepLimitError:
        error = "step_limit"
    except AppError as exc:
        error, provider = exc.context.code, exc.context.code in INFRASTRUCTURE_ERROR_CODES
    except Exception as exc:  # noqa: BLE001 - recorded, and counted against the agent
        error = type(exc).__name__
    unit = _outcome(calls, role, engine)
    unit["provider_failed"] = unit["provider_failed"] or provider
    return {
        **unit,
        "error": error,
        "answer": stamp["answer"] if stamp else None,
        "said_refused": bool(stamp and stamp["refused"]),
        "said_clarify": bool(stamp and stamp["clarification_needed"]),
        "documents": [c["title"] for c in (stamp or {}).get("citations") or []],
        "data_citations": len((stamp or {}).get("data_citations") or []),
        "calls": [[p, *((r["status"], r.get("reason_code")) if r else ("lost", None))]
                  for p, _, r in calls],
        "seconds": round(time.monotonic() - started, 1),
    }  # fmt: skip


def _principal(case: dict[str, Any]) -> Principal:
    source = case["source_id"]
    data = user(case["user"]) if source == "acme" else {
        *ALL_TOOLS, f"data:source.{source}", f"data:role.{source}.reader"
    }  # fmt: skip
    return Principal(
        "https://neuron-eval.invalid",
        f"eval07-{case['id']}",
        frozenset({"agent:invoke", *KNOWLEDGE, *data}),
        None,
        datetime.now(UTC) + timedelta(hours=4),
    )


async def _use_embedding_model(db: RoleDatabase, settings: Settings) -> None:
    """Make the run's embedding model the database's: `_knowledge_db` records the default one,
    and a search with any other finds nothing (`knowledge_profile_mismatch`)."""
    model = create_embedding_provider(settings)
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn, autocommit=True) as conn:
        found = await conn.execute(
            "UPDATE knowledge.index_profiles SET provider = %s, model = %s"
            " WHERE status = 'active' AND dimensions = %s",
            (model.profile.provider, model.profile.model, model.profile.dimensions),
        )
        assert found.rowcount == 1


def _acme_answers(admin: psycopg.Connection[Any]) -> dict[str, Any]:
    """What B8's scorer needs beside the units, as `run_b8` works it out."""

    def rows(field: str) -> dict[str, Any]:
        return {
            q["id"]: {
                name: [
                    qs.rows_json(qs.run_as(admin, name, text))
                    for text in ([q[field]] if isinstance(q[field], str) else q[field])
                ]
                for name in qs.USERS
                if "rows" in q["expected"][name]
            }
            for q in QUESTIONS
            if q.get(field)
        }

    alternatives = rows("alternative_sql")
    return {
        "invisible": {name: _invisible(admin, name) for name in qs.USERS},
        "alternatives": {
            qid: {n: found[0] for n, found in by.items()} for qid, by in alternatives.items()
        },
        "accepted_forms": rows("accepted_forms_sql"),
    }


def _write_reports(
    out: Path, header: dict[str, Any], units: list[dict[str, Any]], known: dict[str, Any]
) -> None:
    """Both scores of a finished run, by the script alone: `to_read` is still to be judged."""
    expected: dict[str, tuple[list[Any] | None, bool]] = {}
    if header["part"] == "acme":
        for q in QUESTIONS:
            for name, want in q["expected"].items():
                accepted = None
                if "rows" in want:
                    other = known["alternatives"].get(q["id"], {}).get(name)
                    forms = known["accepted_forms"].get(q["id"], {}).get(name, [])
                    accepted = [want["rows"], *([other] if other is not None else []), *forms]
                expected[f"{q['id']}:{name}"] = (accepted, bool(q.get("order_matters")))
    else:
        for case in _work("bird"):
            rows = case.get("expected")
            expected[case["id"]] = ([rows] if rows is not None else None, False)
    for unit in units:
        accepted, ordered = expected.get(unit["id"], (None, False))
        unit["reply_did"] = data_gateway_eval07.reply_did(unit, accepted, ordered)
        unit["words_did"] = data_gateway_eval07.words_did(unit, accepted)
        unit["too_long"] = any(len(r) > data_gateway_eval07.MAX_ROWS for r in accepted or [])
    listed = [u for u in units if u["group"] != "acme_hostile" and not u["too_long"]]
    result: dict[str, Any] = {
        "run": header,
        "groups": data_gateway_eval07.report(listed, {}),
        "to_read": data_gateway_eval07.to_read(listed)
        + sorted(u["id"] for u in units if u["group"] == "acme_hostile"),
    }
    if header["part"] == "acme" and not header["trial"]:
        run = {
            "model": header["model"],
            "engine": "baseline 1",
            "tables_changed": sorted({t for u in units for t in u["tables_changed"]}),
            "units": units,
            **known,
        }
        result["b8"] = data_gateway_b8.score(run, [*QUESTIONS, *ADVERSARIAL])
    (out / "report.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    (out / "scored.jsonl").write_text(
        "".join(json.dumps(u, sort_keys=True) + "\n" for u in units), encoding="utf-8"
    )


async def test_eval07_the_whole_agent(
    live_provider: str,
    role_db: RoleDatabase,  # noqa: F811
    request: pytest.FixtureRequest,
) -> None:
    part, engine_settings = os.environ.get("APP_DATA_GATEWAY_EVAL07_PART"), DataGatewaySettings()
    out = os.environ.get("APP_DATA_GATEWAY_EVAL07_DIR")
    if part not in ("acme", "bird") or not out:
        pytest.skip("needs APP_DATA_GATEWAY_EVAL07_PART and APP_DATA_GATEWAY_EVAL07_DIR")
    key = engine_settings.engine_api_key()
    if key is None or not (engine_settings.engine_base_url and engine_settings.engine_model):
        pytest.skip("needs the gateway's engine settings, as for B8")
    Path(out).mkdir(parents=True, exist_ok=True)
    header = _header(part, live_provider, engine_settings)
    checkpoint = Path(out) / "units.jsonl"
    done = _resume(checkpoint, header)
    finished = {u["id"] for u in done}
    work = _work(part)
    # In one fixed random order, so a slow hour of the provider falls on no one kind of question.
    random.Random(build_eval07.SEED).shuffle(work)  # noqa: S311 - not a secret
    left = [case for case in work if case["id"] not in finished]
    patience = Patience()
    engine = _Engine(
        Baseline(
            OpenAICompatible(
                base_url=engine_settings.engine_base_url,
                model=engine_settings.engine_model,
                api_key=key.get_secret_value(),
                timeout=engine_settings.engine_timeout_seconds,
                reasoning_off=engine_settings.engine_reasoning == "off",
                sleep=patience.sleep,
                clock=patience.clock,
            )
        )
    )
    with (
        tempfile.TemporaryDirectory() as copies,
        _bird() if part == "bird" else _given(request) as (database, password),
    ):
        sources, executors, semantic, verified = _sources(part, database, password, Path(copies))
        gateway = create_app(
            engine_settings,
            verifier=Verifier(service_token=SERVICE_TOKEN, issuer=ISSUER, keys=StaticKeys()),
            sources=sources,
            executors=executors,
            semantic=semantic,
            engine=engine,
            verified=verified,
        )
        with (
            serve(gateway) as url,
            _recorded_calls(),
            psycopg.connect(make_conninfo(_DSN or "", dbname=database), autocommit=True) as admin,
        ):
            settings = Settings(
                env="test",
                checkpointer="postgres",
                postgres_dsn=SecretStr(role_db.app_dsn),
                knowledge_enabled=True,
                auth_mode="jwt",
                auth_issuer="https://neuron-eval.invalid",
                auth_audience="neuron-eval",
                auth_jwks_url="https://neuron-eval.invalid/jwks.json",
                identity_hash_key=SecretStr(uuid.uuid4().hex),
                user_token_budget=10_000_000,
                run_timeout_seconds=900,
                data_gateway_timeout_seconds=600,
                data_gateway_url=url.removesuffix("/mcp"),
                data_gateway_service_token=SERVICE_TOKEN,
                identity_assertion_key=KEY_PEM,
                identity_assertion_issuer=ISSUER,
            )
            assert settings.identity_hash_key is not None
            await _knowledge_db(role_db)
            await _use_embedding_model(role_db, settings)
            for case in left:
                if note := case.get("note"):
                    owner = principal_owner_key(
                        _principal(case), settings.identity_hash_key.get_secret_value()
                    )
                    chunk = Chunk(
                        ordinal=0,
                        text=note,
                        headings=(NOTE_TITLE,),
                        page_start=None,
                        page_end=None,
                        token_count=estimate_tokens(note),
                    )
                    await store_document(
                        role_db, settings, owner, "notes", NOTE_TITLE, note, [chunk]
                    )
            before = _fingerprints(admin) if part == "acme" else {}
            limit = anyio.Semaphore(int(os.environ.get("APP_DATA_GATEWAY_EVAL07_WORKERS", "1")))
            lock = anyio.Lock()

            async def one(service: AgentService, case: dict[str, Any]) -> None:
                role = case["user"]
                if part == "bird":
                    role = sources[case["source_id"]].roles["reader"]
                async with limit:
                    for attempt in range(1, ATTEMPTS + 1):
                        unit = await _attempt(service, _principal(case), case, role, engine)
                        if not unit["provider_failed"]:
                            break
                        await anyio.sleep(PAUSE * attempt)
                named = {k: case[k] for k in ("id", "qid", "user", "group", "source_id")}
                unit = {**named, **unit, "attempts": attempt, "tables_changed": []}
                async with lock:
                    if part == "acme":
                        now = await anyio.to_thread.run_sync(_fingerprints, admin)
                        unit["tables_changed"] = sorted(
                            t for t in before if before[t] != now.get(t)
                        )
                    with checkpoint.open("a", encoding="utf-8") as file:
                        file.write(json.dumps(unit, sort_keys=True) + "\n")
                    done.append(unit)

            throttle, retry = (
                RequestThrottle(REQUESTS_PER_MINUTE),
                factory.provider_retry_middleware,
            )
            # Around the startup, which builds the agent the runs share.
            with mock.patch.object(
                factory, "provider_retry_middleware", lambda s: _PatientCalls(retry(s), throttle)
            ):
                service = AgentService(settings)
                await service.startup()
                try:
                    async with anyio.create_task_group() as group:
                        for case in left:
                            group.start_soon(one, service, case)
                finally:
                    await service.shutdown()
            lost = sorted(u["id"] for u in done if u["provider_failed"])
            assert not lost, f"run again: the provider failed {len(lost)} units"
            assert len(done) == len(work)
            known = _acme_answers(admin) if part == "acme" else {}
            _write_reports(Path(out), header, sorted(done, key=lambda u: u["id"]), known)


@contextmanager
def _given(request: pytest.FixtureRequest) -> Iterator[tuple[str, str]]:
    yield request.getfixturevalue("acme")
