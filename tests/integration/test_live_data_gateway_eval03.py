"""EVAL-03 (#815): combined answers on BIRD Mini-Dev, live.

BIRD's `thrombosis_prediction` and `financial` databases are loaded fresh, each in its own
schema and read by its own data role, and served by an in-process Data Gateway on a loopback
port: the baseline engine, the validator, the value check and the executor, as in the combined
Acme runs. Each case has its own asker, who holds the case's evidence note as the only document
of their own knowledge base (`NOTE_TITLE`) and may use both sources. The question is asked
without its note through `AgentService`, with the knowledge tools and the data tools together.

Scored by `tests/evals/data_gateway_eval03.py`: the combined rule (a kept citation of the note
and a kept data citation) and the figure check against the gold rows. Recorded, not gated: with
`APP_DATA_GATEWAY_EVAL03_REPORT` set, each case's outcome is written there.
`APP_DATA_GATEWAY_EVAL03_CASES` (ids, comma-separated) asks only those;
`APP_DATA_GATEWAY_EVAL03_SET` names another frozen set of the folder, such as `heldout-1.json`.

Live and billed, so marked `integration`; it skips without the model's key, the gateway's engine
settings, `APP_TEST_POSTGRES_DSN` or `APP_DATA_GATEWAY_EVAL03_DUMPS` (the folder
`scripts/build_eval03.py fetch` wrote). Run it with `APP_DEFAULT_MODEL` set and
`-o faulthandler_timeout=0`. Model calls are throttled to the eval CLI's 30 per minute.
"""

from __future__ import annotations

import json
import os
import secrets
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psycopg
import pytest
from psycopg import sql
from pydantic import SecretStr
from scripts import build_eval03
from test_live_data_gateway_combined import KNOWLEDGE, _ask, store_document
from test_postgres_acme import _DSN
from test_postgres_knowledge_tables import _knowledge_db
from test_postgres_roles import RoleDatabase, role_db, roles  # noqa: F401
from tests.data_gateway_support import ALL_TOOLS, ISSUER, KEY_PEM, SERVICE_TOKEN, StaticKeys
from tests.evals.data_gateway_eval03 import FROZEN, NOTE_TITLE, hashes, load_cases, report
from tests.unit.test_mcp_client import serve

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.config.settings import Settings
from neuron_agent.data_gateway.app import create_app
from neuron_agent.data_gateway.auth import Verifier
from neuron_agent.data_gateway.engine import Baseline, OpenAICompatible
from neuron_agent.data_gateway.executor import Executor
from neuron_agent.data_gateway.semantic import SemanticStore
from neuron_agent.data_gateway.sources import DatabaseConfig, load_sources
from neuron_agent.evaluation import (
    DEFAULT_MAX_REQUESTS_PER_MINUTE,
    RequestThrottle,
    throttled_model_calls,
)
from neuron_agent.knowledge.chunking import Chunk, estimate_tokens
from neuron_agent.security.auth import Principal, principal_owner_key
from neuron_agent.services.agent_service import AgentService

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.fixture
def bird() -> Iterator[tuple[str, str]]:
    folder = os.environ.get("APP_DATA_GATEWAY_EVAL03_DUMPS")
    if not (_DSN and folder):
        pytest.skip("needs APP_TEST_POSTGRES_DSN and APP_DATA_GATEWAY_EVAL03_DUMPS")
    database, password = f"eval03_{uuid.uuid4().hex[:8]}", secrets.token_urlsafe(16)
    build_eval03.eval02.load(_DSN, database, Path(folder), build_eval03.DUMPS)
    with psycopg.connect(_DSN, autocommit=True) as admin:
        for db in build_eval03.DUMPS:
            admin.execute(
                sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                    sql.Identifier(f"bird_{db}_login"), sql.Literal(password)
                )
            )
    yield database, password
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))


def _gateway(database: str, password: str, settings: DataGatewaySettings) -> Any:
    assert _DSN
    server = urlsplit(_DSN)
    local = DatabaseConfig(
        host=server.hostname or "localhost",
        port=server.port or 5432,
        dbname=database,
        sslmode="disable",
    )
    sources, executors, semantic = {}, {}, {}
    for source_id, shipped in load_sources(build_eval03.OUT / "sources.json").items():
        source = shipped.model_copy(update={"database": local})
        assert source.semantic_model is not None
        sources[source_id] = source
        executors[source_id] = Executor(
            source, {login: SecretStr(password) for login in source.logins.values()}
        )
        semantic[source_id] = SemanticStore(source.semantic_model, source.catalog())
    key = settings.engine_api_key()
    assert key is not None and settings.engine_base_url and settings.engine_model
    engine = Baseline(
        OpenAICompatible(
            base_url=settings.engine_base_url,
            model=settings.engine_model,
            api_key=key.get_secret_value(),
            timeout=settings.engine_timeout_seconds,
            reasoning_off=settings.engine_reasoning == "off",
        )
    )
    return create_app(
        settings,
        verifier=Verifier(service_token=SERVICE_TOKEN, issuer=ISSUER, keys=StaticKeys()),
        sources=sources,
        executors=executors,
        semantic=semantic,
        engine=engine,
    )


def _note(text: str) -> list[Chunk]:
    return [
        Chunk(
            ordinal=0,
            text=text,
            headings=(NOTE_TITLE,),
            page_start=None,
            page_end=None,
            token_count=estimate_tokens(text),
        )
    ]


async def test_eval03_combined_answers_on_bird(
    live_provider: str,
    role_db: RoleDatabase,  # noqa: F811
    bird: tuple[str, str],
) -> None:
    gateway_settings = DataGatewaySettings()
    if not (gateway_settings.engine_base_url and gateway_settings.engine_model):
        pytest.skip("needs the gateway's engine settings, as for B8")
    if gateway_settings.engine_api_key() is None:
        pytest.skip("needs the engine key file _engine_api_key")
    assert hashes() == FROZEN, "the set is frozen"
    cases = load_cases(os.environ.get("APP_DATA_GATEWAY_EVAL03_SET", "cases.json"))
    if only := os.environ.get("APP_DATA_GATEWAY_EVAL03_CASES"):  # ids, to finish a cut-short run
        cases = [c for c in cases if c["id"] in only.split(",")]
        assert cases, "APP_DATA_GATEWAY_EVAL03_CASES matches no case"
    data_scopes = {*ALL_TOOLS} | {
        scope
        for db in build_eval03.DUMPS
        for scope in (f"data:source.bird_{db}", f"data:role.bird_{db}.reader")
    }
    with serve(_gateway(*bird, gateway_settings)) as url:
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
        await _knowledge_db(role_db)
        askers = {}
        for case in cases:  # each case's asker holds only that case's note
            askers[case["id"]] = principal = Principal(
                "https://neuron-eval.invalid",
                f"eval03-{case['id']}",
                frozenset({"agent:invoke", *KNOWLEDGE, *data_scopes}),
                None,
                datetime.now(UTC) + timedelta(hours=4),
            )
            owner = principal_owner_key(principal, settings.identity_hash_key.get_secret_value())
            await store_document(
                role_db, settings, owner, "notes", NOTE_TITLE, case["note"], _note(case["note"])
            )

        rows: list[dict[str, Any]] = []
        service = AgentService(settings)
        await service.startup()
        try:
            with throttled_model_calls(RequestThrottle(DEFAULT_MAX_REQUESTS_PER_MINUTE)):
                for case in cases:
                    rows.append(await _ask(service, askers[case["id"]], case, NOTE_TITLE))
        finally:
            await service.shutdown()

    summary = report(rows, {c["id"]: c["source_id"] for c in cases})
    errors = [row["id"] for row in rows if row["error"]]
    out = os.environ.get("APP_DATA_GATEWAY_EVAL03_REPORT")
    if out:
        record = {
            "model": live_provider,
            "engine_model": gateway_settings.engine_model,
            "set": FROZEN,
            "caveat": "BIRD has been public since 2023: indicative only",
            "summary": summary,
            "cases": rows,
        }
        Path(out).write_text(json.dumps(record, indent=2), encoding="utf-8")
    print(json.dumps(summary["all"]))  # noqa: T201 - the recorded outcome
    assert not errors, f"inconclusive: {errors}"
