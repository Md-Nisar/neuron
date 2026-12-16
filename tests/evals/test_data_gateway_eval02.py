"""`make eval`: EVAL-02 (#814), the Data Gateway's `ask` on 74 BIRD Mini-Dev questions.

Needs `APP_TEST_POSTGRES_DSN` (a superuser on a Postgres 16 server), the gateway's engine
settings as for B8 (`APP_DATA_GATEWAY_ENGINE_BASE_URL`, `_ENGINE_MODEL`, the key file
`_engine_api_key` in `APP_DATA_GATEWAY_SECRETS_DIR`) and `APP_DATA_GATEWAY_EVAL02_DUMPS`, the
folder `scripts/build_eval02.py fetch` wrote. Without them it is skipped.

The three BIRD databases are loaded fresh into one database, each in its own schema and read by
its own data role, and registered as three sources from `tests/fixtures/data_gateway/eval02/`.
Each question goes once through `ask` itself, as B8's do: the baseline engine with the source's
semantic model, the value check, the validator and the executor under the data role. BIRD's
evidence, where a question has it, is sent as part of the question, as the user's own words.
A rate limit or provider error is retried (P0's D26). The units (with each statement) and the
report are written to `APP_DATA_GATEWAY_EVAL_DIR` (a temporary directory if unset).
`APP_DATA_GATEWAY_EVAL02_SET=heldout-1.json` asks the held-out set instead, and
`eval03/gateway-1.json` EVAL-03's gateway set, with EVAL-03's dumps (DG-02.22).
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psycopg
import pytest
from psycopg import sql
from pydantic import SecretStr, ValidationError
from scripts import build_eval02, build_eval03
from tests.evals.data_gateway_eval02 import label, report, without_repair
from tests.evals.test_data_gateway_b8 import _Recording, _retrying
from tests.integration.test_postgres_acme import _DSN

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway.ask import ask
from neuron_agent.data_gateway.audit import Record
from neuron_agent.data_gateway.contract import AskRequest
from neuron_agent.data_gateway.engine import Baseline, OpenAICompatible
from neuron_agent.data_gateway.executor import Executor
from neuron_agent.data_gateway.semantic import SemanticStore
from neuron_agent.data_gateway.sources import DatabaseConfig, load_sources

pytestmark = [pytest.mark.eval, pytest.mark.postgres]

SET_DIR = build_eval02.OUT
FROZEN = {  # the held-out sets are DG-02.22's
    "cases.json": "9927a209529261d6dda7bc9c7205e365dd15cb1f2b1cc97eca1769f519615c45",
    build_eval02.HELDOUT: "1aa7fe64daf4e7f23822a0ff1f6343fb3a78f67d6a42f6f5ba7d114790813d6c",
    f"eval03/{build_eval03.GATEWAY}": (
        "b541336a3f9df4d011ba03c39b538e7f93e918c50f2d4257ffd545f063d0f078"
    ),
}
# The set asked: EVAL-02's, or `eval03/gateway-1.json` on EVAL-03's two databases and sources.
NAME = os.environ.get("APP_DATA_GATEWAY_EVAL02_SET", "cases.json")
SOURCE_DIR, DUMPS = (
    (build_eval03.OUT, build_eval03.DUMPS)
    if NAME.startswith("eval03/")
    else (build_eval02.OUT, build_eval02.DUMPS)
)


def _path(name: str) -> Path:
    return build_eval03.OUT / name[7:] if name.startswith("eval03/") else SET_DIR / name


WORKERS = 2


@pytest.fixture(scope="module")
def engine_settings() -> DataGatewaySettings:
    settings = DataGatewaySettings()
    if not (_DSN and settings.engine_base_url and settings.engine_model):
        pytest.skip("needs APP_TEST_POSTGRES_DSN and the gateway's engine settings")
    if settings.engine_api_key() is None:
        pytest.skip("needs the engine key file _engine_api_key")
    if not os.environ.get("APP_DATA_GATEWAY_EVAL02_DUMPS"):
        pytest.skip("needs APP_DATA_GATEWAY_EVAL02_DUMPS (scripts/build_eval02.py fetch)")
    return settings


@pytest.fixture(scope="module")
def bird(engine_settings: DataGatewaySettings) -> Iterator[tuple[str, str]]:
    database = f"eval02_{uuid.uuid4().hex[:8]}"
    password = secrets.token_urlsafe(16)
    assert _DSN
    build_eval02.load(_DSN, database, Path(os.environ["APP_DATA_GATEWAY_EVAL02_DUMPS"]), DUMPS)
    with psycopg.connect(_DSN, autocommit=True) as admin:
        for db in DUMPS:
            admin.execute(
                sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                    sql.Identifier(f"bird_{db}_login"), sql.Literal(password)
                )
            )
    yield database, password
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))


def test_eval02_on_bird_is_reported_with_intervals(
    engine_settings: DataGatewaySettings, bird: tuple[str, str], tmp_path: Path
) -> None:
    for name, sha in FROZEN.items():
        assert hashlib.sha256(_path(name).read_bytes()).hexdigest() == sha, "set changed"
    name = NAME
    cases = json.loads(_path(name).read_text())["cases"]
    if only := os.environ.get("APP_DATA_GATEWAY_EVAL02_CASES"):  # ids, to finish a cut-short run
        cases = [c for c in cases if c["id"] in only.split(",")]
    out = Path(os.environ.get("APP_DATA_GATEWAY_EVAL_DIR") or tmp_path)
    out.mkdir(parents=True, exist_ok=True)
    settings, (database, password) = engine_settings, bird
    server = urlsplit(_DSN)
    local = DatabaseConfig(
        host=server.hostname or "localhost",
        port=server.port or 5432,
        dbname=database,
        sslmode="disable",
    )
    key = settings.engine_api_key()
    assert key is not None and settings.engine_base_url and settings.engine_model
    engine = _Recording(
        Baseline(
            _retrying(
                OpenAICompatible(
                    base_url=settings.engine_base_url,
                    model=settings.engine_model,
                    api_key=key.get_secret_value(),
                    timeout=settings.engine_timeout_seconds,
                    reasoning_off=settings.engine_reasoning == "off",
                )
            )
        )
    )
    served = {}
    for source_id, shipped in load_sources(SOURCE_DIR / "sources.json").items():
        source = shipped.model_copy(update={"database": local})
        assert source.semantic_model is not None
        served[source_id] = (
            source,
            Executor(source, {login: SecretStr(password) for login in source.logins.values()}),
            SemanticStore(source.semantic_model, source.catalog()),
        )

    def one(case: dict[str, Any]) -> dict[str, Any]:
        source, executor, store = served[case["source_id"]]
        question = f"{case['question']} {case['evidence']}".strip()
        role = source.roles["reader"]
        started = time.monotonic()
        record = Record(query_id=os.urandom(16).hex(), tool="ask")
        try:
            request = AskRequest(source_id=source.source_id, question=question, max_rows=50)
        except ValidationError:  # over the contract's 1,000 characters: refused before `ask`
            request = None
        reply: dict[str, Any] = (
            {"status": "error", "reason_code": "invalid_request"}
            if request is None
            else ask(
                request,
                role=role,
                source=source,
                engine=engine,
                executor=executor,
                store=store,
                record=record,
            ).model_dump(mode="json", exclude_none=True)
        )
        explain = reply.get("explain") or {}
        unit = {
            "id": case["id"],
            "source_id": case["source_id"],
            "status": reply["status"],
            "reason_code": reply.get("reason_code"),
            "rows": (reply.get("result") or {}).get("rows", []),
            "sql": explain.get("sql") or engine.proposed.get((question, role)),
            "engine_failed": (question, role) in engine.failed,
            "seconds": round(time.monotonic() - started, 3),
            # DG-02.22: why the engine had a second try, the SQL it replaced, and whether the
            # second call itself failed (the first reply then stands).
            "repaired_after": record.repaired_after,
            "first_sql": engine.first.get((question, role)),
            "repair_failed": (question, role) in engine.repair_failed,
        }
        unit["label"] = label(unit, case["expected"])
        unit["label_without_repair"] = without_repair(unit)
        with (out / "units.jsonl").open("a") as file:
            file.write(json.dumps(unit, sort_keys=True) + "\n")
        return unit

    with ThreadPoolExecutor(WORKERS) as pool:
        units = list(pool.map(one, cases))
    result = {
        "model": settings.engine_model,
        "engine": f"{engine.name} {engine.version}",
        "reasoning": settings.engine_reasoning,
        "set": {name: FROZEN[name]},
        "caveat": "BIRD has been public since 2023: indicative only",
        **report(units),
    }
    (out / "report.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result["results"]["all"]))  # noqa: T201 - the recorded outcome
    assert result["scored"] + len(result["engine_errors"]) == len(cases)
