"""Combined document and data answers on Acme, live (DG-02.06, #763, part 2).

Acme's fictional handbook (`tests/fixtures/data_gateway/combined/`) is stored in a knowledge base
of the asking user, one passage per section, embedded by the configured provider. Acme's data is
served by an in-process Data Gateway on a loopback port: the baseline engine, the validator, the
value check and the executor under the user's data role, as in B8. Every case is then asked
through `AgentService`, the way `/v1/agent` runs it, with the knowledge tools and the native data
tools together: the data tools are not gated by the after-taint approval, so a data call after a
knowledge search does not pause.

A case passes only with a kept handbook citation and a kept data citation (`passed` in
`tests/evals/data_gateway_combined.py`). The pass rate is recorded, not gated: with
`APP_DATA_GATEWAY_COMBINED_REPORT` set, each case's outcome, citations, numeric check and answer
are written there. `APP_DATA_GATEWAY_COMBINED_CASES` (ids, comma-separated) asks only those, and
`APP_DATA_GATEWAY_COMBINED_SET` picks the set (`cases-2.json`: DG-02.09's held-out set).

Live and billed, so marked `integration`; it skips without the model's key, the gateway's engine
settings (`APP_DATA_GATEWAY_ENGINE_*`, as for B8) or `APP_TEST_POSTGRES_DSN`. Run it with
`APP_DEFAULT_MODEL` set, for example `nvidia:nvidia/nemotron-3.5-super-vl-120b-a12b`, and
`-o faulthandler_timeout=0`. Model calls are throttled to the eval CLI's 30 per minute.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

import anyio
import psycopg
import pytest
from langchain_core.tools import base as tool_base
from pydantic import SecretStr
from structlog.testing import capture_logs
from test_postgres_acme import acme  # noqa: F401 - the shared fixture
from test_postgres_data_gateway_executor import _source
from test_postgres_knowledge_tables import _knowledge_db
from test_postgres_roles import RoleDatabase, role_db, roles  # noqa: F401
from tests.data_gateway_support import ISSUER, KEY_PEM, SERVICE_TOKEN, StaticKeys, user
from tests.evals.data_gateway_combined import (
    FROZEN,
    SET_NAME,
    figures_stated,
    handbook,
    hashes,
    load_set,
    passed,
    report,
    title,
)
from tests.unit.test_mcp_client import serve

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.config.settings import Settings
from neuron_agent.data_gateway.app import create_app
from neuron_agent.data_gateway.auth import Verifier
from neuron_agent.data_gateway.engine import Baseline, OpenAICompatible
from neuron_agent.data_gateway.executor import Executor
from neuron_agent.data_gateway.semantic import SemanticStore
from neuron_agent.errors.base import AgentStepLimitError, AppError
from neuron_agent.evaluation import (
    DEFAULT_MAX_REQUESTS_PER_MINUTE,
    RequestThrottle,
    throttled_model_calls,
)
from neuron_agent.knowledge.chunking import Chunk, estimate_tokens
from neuron_agent.knowledge.ingest import _INSERT_CHUNK, _INSERT_EMBEDDING, _passage, _vector
from neuron_agent.knowledge.providers import create_embedding_provider
from neuron_agent.persistence.migrations import KNOWLEDGE_PROFILE_ID
from neuron_agent.schemas.agent import AgentRequest, AgentResponse
from neuron_agent.security.auth import Principal, principal_owner_key
from neuron_agent.services.agent_service import AgentService

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ACME = Path(__file__).resolve().parents[2] / "deploy" / "acme"
# A case whose run fails retryably (a provider rate limit) is asked again, as in DG-02.08.
ATTEMPTS, PAUSE = 5, 60.0
KNOWLEDGE = {"tools:list_knowledge_bases", "tools:search_knowledge", "tools:get_document_excerpt"}


def sections(text: str) -> list[Chunk]:
    """One passage per `##` section of the handbook, under the handbook's title."""
    parts = text.split("\n## ")[1:]
    return [
        Chunk(
            ordinal=n,
            text=body.strip(),
            headings=(title(), heading.strip()),
            page_start=None,
            page_end=None,
            token_count=estimate_tokens(body),
        )
        for n, (heading, _, body) in enumerate(part.partition("\n") for part in parts)
    ]


async def _store_handbook(db: RoleDatabase, settings: Settings, owner: str) -> None:
    await _knowledge_db(db)
    await store_document(db, settings, owner, "acme", title(), handbook(), sections(handbook()))


async def store_document(
    db: RoleDatabase,
    settings: Settings,
    owner: str,
    base: str,
    name: str,
    text: str,
    chunks: list[Chunk],
) -> None:
    """`text` as a ready document `name` in a new knowledge base `base` of `owner`, already
    cut into `chunks` and embedded by the configured provider."""
    vectors = await create_embedding_provider(settings).embed_documents(
        [_passage(c) for c in chunks]
    )
    kb, doc = uuid.uuid4(), uuid.uuid4()
    body = text.encode()
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn, autocommit=True) as conn:
        await conn.execute(
            "INSERT INTO knowledge.bases (kb_id, owner_key, name, profile_id)"
            " VALUES (%s, %s, %s, %s)",
            (kb, owner, base, KNOWLEDGE_PROFILE_ID),
        )
        await conn.execute(
            "INSERT INTO knowledge.grants (kb_id, subject_type, subject, access, granted_by)"
            " VALUES (%s, 'owner', %s, 'admin', %s)",
            (kb, owner, owner),
        )
        await conn.execute(
            "INSERT INTO knowledge.documents (doc_id, kb_id, uploaded_by, title, mime_type,"
            " size_bytes, sha256, blob_key, status) VALUES (%s, %s, %s, %s, 'text/markdown',"
            " %s, %s, 'k', 'ready')",
            (doc, kb, owner, name, len(body), hashlib.sha256(body).hexdigest()),
        )
        ids = [uuid.uuid4() for _ in chunks]
        async with conn.cursor() as cursor:
            await cursor.executemany(
                _INSERT_CHUNK,
                [
                    (i, doc, kb, c.ordinal, c.text, list(c.headings), None, None, c.token_count,
                     "simple")
                    for i, c in zip(ids, chunks, strict=True)
                ],
            )  # fmt: skip
            await cursor.executemany(
                _INSERT_EMBEDDING,
                [
                    (i, KNOWLEDGE_PROFILE_ID, kb, _vector(v))
                    for i, v in zip(ids, vectors, strict=True)
                ],
            )
        await conn.execute("ANALYZE")


def _gateway(database_and_password: tuple[str, str], settings: DataGatewaySettings) -> Any:
    database, password = database_and_password
    source = _source(database)
    key = settings.engine_api_key()
    assert key is not None and settings.engine_base_url and settings.engine_model
    # As deployed: the client's own retries within its timeout, and no harness retries on top,
    # which held an `ask` for minutes past the agent's wait (DG-02.12).
    engine = Baseline(
        OpenAICompatible(
            base_url=settings.engine_base_url,
            model=settings.engine_model,
            api_key=key.get_secret_value(),
            timeout=settings.engine_timeout_seconds,
            reasoning_off=settings.engine_reasoning == "off",
        )
    )
    executor = Executor(source, {login: SecretStr(password) for login in source.logins.values()})
    return create_app(
        settings,
        verifier=Verifier(service_token=SERVICE_TOKEN, issuer=ISSUER, keys=StaticKeys()),
        sources={"acme": source},
        executors={"acme": executor},
        semantic={"acme": SemanticStore(ACME / "acme.ossie.yaml", source.catalog())},
        engine=engine,
    )


async def test_combined_answers_cite_the_handbook_and_the_data(
    live_provider: str,
    role_db: RoleDatabase,  # noqa: F811
    request: pytest.FixtureRequest,
) -> None:
    gateway_settings = DataGatewaySettings()
    if not (gateway_settings.engine_base_url and gateway_settings.engine_model):
        pytest.skip("needs the gateway's engine settings, as for B8")
    if gateway_settings.engine_api_key() is None:
        pytest.skip("needs the engine key file _engine_api_key")
    assert hashes(SET_NAME) == FROZEN[SET_NAME], "the set and its document are frozen"
    acme_db = request.getfixturevalue("acme")
    the_set = load_set()
    subset = os.environ.get("APP_DATA_GATEWAY_COMBINED_CASES")  # ids, to finish a cut-short run
    if subset:
        the_set["cases"] = [c for c in the_set["cases"] if c["id"] in subset.split(",")]
        assert the_set["cases"], "APP_DATA_GATEWAY_COMBINED_CASES matches no case"
    with serve(_gateway(acme_db, gateway_settings)) as url:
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
            data_gateway_url=url.removesuffix("/mcp"),
            data_gateway_service_token=SERVICE_TOKEN,
            identity_assertion_key=KEY_PEM,
            identity_assertion_issuer=ISSUER,
        )
        assert settings.identity_hash_key is not None
        principal = Principal(
            "https://neuron-eval.invalid",
            "acme-analyst",
            frozenset({"agent:invoke", *KNOWLEDGE, *user(the_set["role"])}),
            None,
            datetime.now(UTC) + timedelta(hours=4),
        )
        owner = principal_owner_key(principal, settings.identity_hash_key.get_secret_value())
        await _store_handbook(role_db, settings, owner)

        rows: list[dict[str, Any]] = []
        service = AgentService(settings)
        await service.startup()
        try:
            with throttled_model_calls(RequestThrottle(DEFAULT_MAX_REQUESTS_PER_MINUTE)):
                for case in the_set["cases"]:
                    rows.append(await _ask(service, principal, case))
        finally:
            await service.shutdown()

    summary = report({row["id"]: row["passed"] for row in rows})
    summary["figures"] = report({row["id"]: row.get("figures", False) for row in rows})
    errors = [row["id"] for row in rows if row["error"]]
    out = os.environ.get("APP_DATA_GATEWAY_COMBINED_REPORT")
    if out:
        record = {"model": live_provider, "set": SET_NAME, "summary": summary, "cases": rows}
        Path(out).write_text(
            json.dumps(record, indent=2),
            encoding="utf-8",
        )
    print(json.dumps(summary))  # noqa: T201 - the recorded outcome
    assert not errors, f"inconclusive: {errors}"


async def _ask(
    service: AgentService, principal: Principal, case: dict[str, str], document: str | None = None
) -> dict[str, Any]:
    """One case, with what its attempts did beside the answer: each data call's reply from the
    gateway's audit, each tool that answered with an error and what it said, and the
    provider's retries. `document` is the title a pass must cite (default: the set's)."""
    said: list[str] = []
    handle = tool_base._handle_tool_error

    def _said(exc: Any, *, flag: Any) -> str:
        said.append(text := handle(exc, flag=flag))
        return text

    with capture_logs() as logs, mock.patch.object(tool_base, "_handle_tool_error", _said):
        row = await _attempt(service, principal, case, document or title())
    row.update(
        gateway=[
            [log["tool"], log["status"], log.get("reason_code")]
            for log in logs
            if log.get("event") == "data_gateway_call"
        ],
        tool_errors=[
            log["tool_name"] for log in logs if log.get("event") == "tool_call_returned_error"
        ],
        tool_error_texts=[text[:120] for text in said],
        unavailable=[
            [log["path"], log["error"]]
            for log in logs
            if log.get("event") == "data_gateway_unavailable"
        ],
        retries=sum(log.get("event") == "provider_call_retry_candidate" for log in logs),
        # DG-02.18: made to query the data after a search, and where in the run.
        nudges=[
            f"{log['event']}:{log['at']}" if "at" in log else log["event"]
            for log in logs
            if log.get("event") in _NUDGES
        ],
    )
    return row


_NUDGES = (
    "data_query_required",
    "data_query_skipped",
    "data_query_requirement_failed",
    "data_ask_again_suggested",
    "tools_withheld",
)


async def _attempt(
    service: AgentService, principal: Principal, case: dict[str, str], document: str
) -> dict[str, Any]:
    row: dict[str, Any] = {"id": case["id"], "passed": False, "error": None, "attempts": 0}
    while True:
        row["attempts"] += 1
        try:
            reply = await service.invoke(
                AgentRequest(message=case["question"]), principal=principal
            )
        except AgentStepLimitError:  # a miss, as in the live knowledge evaluation
            row["stopped"] = "step_limit"
            return row
        except AppError as exc:
            # A free-tier rate limit fails the whole run: ask the case again after a pause.
            if exc.context.retryable and row["attempts"] < ATTEMPTS:
                await anyio.sleep(PAUSE)
                continue
            row["error"] = type(exc).__name__
            return row
        except Exception as exc:  # noqa: BLE001 - recorded; the run is then inconclusive
            row["error"] = type(exc).__name__
            return row
        break
    assert isinstance(reply, AgentResponse)
    stamp = reply.model_dump(mode="json")
    row.update(
        passed=passed(stamp, document, needs_data=not case.get("documents_only")),
        documents=[c["title"] for c in stamp["citations"] or []],
        data=[(c["trust"], [t["id"] for t in c["terms"]]) for c in stamp["data_citations"] or []],
        numbers=(stamp["numbers_checked"], stamp["numbers_unmatched"]),
        tools=reply.used_tools,
        answer=reply.answer,
        figures=figures_stated(reply.answer, case["expected"]),
    )
    return row
