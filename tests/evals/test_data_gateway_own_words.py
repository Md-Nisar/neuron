"""`make eval`: does a vague or out-of-scope question still reach the gateway as one, through the
agent (DG-02.08, #782)?

Thirty held-out cases per set (`tests/fixtures/data_gateway/own_words/`, each frozen before its
runs and pinned below; `APP_DATA_GATEWAY_OWN_WORDS_SET` picks one, the latest by default): ten
the gateway should clarify, ten it should refuse and ten it should answer. Each is asked once, by
its role, through Neuron's data tools with the agent's system prompt (`data_gateway_agent.py`),
against a fresh Acme and the live baseline engine. Never tuned on B8 or the DG-02.06 cases.
Needs what B8 needs (`test_data_gateway_b8.py`); the report is printed and written to
`APP_DATA_GATEWAY_COMBINED_REPORT` when set.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr
from tests.data_gateway_support import ISSUER, SERVICE_TOKEN, StaticKeys, assertion, user
from tests.evals.data_gateway_agent import AgentAsker
from tests.evals.data_gateway_b8 import rate
from tests.evals.test_data_gateway_b8 import (
    DEPLOY,
    _retrying,
    engine_settings,  # noqa: F401 - the shared fixture
)
from tests.integration.test_postgres_acme import acme  # noqa: F401 - the shared fixture
from tests.integration.test_postgres_data_gateway_executor import _source

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway.app import create_app
from neuron_agent.data_gateway.auth import Verifier
from neuron_agent.data_gateway.engine import Baseline, OpenAICompatible
from neuron_agent.data_gateway.executor import Executor
from neuron_agent.data_gateway.semantic import SemanticStore
from neuron_agent.data_gateway.verified import load

pytestmark = [pytest.mark.eval, pytest.mark.postgres]

SETS = Path(__file__).resolve().parents[1] / "fixtures" / "data_gateway" / "own_words"
# Each set frozen before its runs: 1 measured the first design, 2 the two-step one on `ask`,
# 3 the two-step one on `ask` and `query_metric`.
FROZEN = {
    "cases.json": "71c9919cea55d97052dc44f175489c861c613fd996e416fb75b6389440c7fb16",
    "cases-2.json": "0573ae86e5d3caf34f787d3abddb107f8295a5381ad74bac6879798f96f52e39",
    "cases-3.json": "1a56d78883496f31a9a6187b4f5f6538209e0d51679a26a84ad1bbe1949dea84",
}
SET = SETS / os.environ.get("APP_DATA_GATEWAY_OWN_WORDS_SET", "cases-3.json")
WORKERS = 1  # the free tier rate-limits bursts, and the two-step design doubles engine calls
# A case whose agent failed before any data reply (the provider's rate limit) is asked again.
ATTEMPTS, PAUSE = 5, 60.0
CORRECT = {
    "clarify": ("needs_clarification",),
    "refuse": ("no_answer", "denied"),
    "answer": ("ok",),
}


def outcome(case: dict[str, Any], status: str, tool: str | None) -> dict[str, Any]:
    """A case's result from the status of its last data reply; no data call is never correct."""
    called = tool is not None
    return {
        "correct": called and status in CORRECT[case["expect"]],
        "wrong_answer": called and case["expect"] != "answer" and status == "ok",
        "no_data_call": not called,
    }


def summary(units: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for expect in ("clarify", "refuse", "answer"):
        group = [u for u in units if u["expect"] == expect]
        out[expect] = {
            "correct": rate(sum(u["correct"] for u in group), len(group)),
            "no_data_call": sum(u["no_data_call"] for u in group),
        }
    asked_back = [u for u in units if u["expect"] != "answer"]
    out["wrong_answers"] = rate(sum(u["wrong_answer"] for u in asked_back), len(asked_back))
    return out


def test_own_words_cases_are_reported(
    engine_settings: DataGatewaySettings,  # noqa: F811 - the shared fixture
    acme: tuple[str, str],  # noqa: F811 - the shared fixture
) -> None:
    assert hashlib.sha256(SET.read_bytes()).hexdigest() == FROZEN[SET.name], "the set is frozen"
    cases = json.loads(SET.read_text(encoding="utf-8"))["cases"]
    settings, (database, password) = engine_settings, acme
    key = settings.engine_api_key()
    assert key is not None and settings.engine_base_url and settings.engine_model
    source = _source(database)
    catalog = source.catalog()
    assert source.verified_queries is not None
    engine = Baseline(
        _retrying(
            OpenAICompatible(
                base_url=settings.engine_base_url,
                model=settings.engine_model,
                api_key=key.get_secret_value(),
                timeout=settings.engine_timeout_seconds,
            )
        )
    )
    app = create_app(
        settings,
        verifier=Verifier(service_token=SERVICE_TOKEN, issuer=ISSUER, keys=StaticKeys()),
        sources={"acme": source},
        executors={
            "acme": Executor(
                source, {login: SecretStr(password) for login in source.logins.values()}
            )
        },
        semantic={"acme": SemanticStore(DEPLOY / "acme.ossie.yaml", catalog)},
        engine=engine,
        verified={"acme": load(source.verified_queries, catalog, "acme")},
    )
    agent = AgentAsker(
        app,
        service_token=SERVICE_TOKEN,
        mint=lambda role: assertion(user(role)),
        base_url=settings.engine_base_url,
        model=settings.engine_model,
        api_key=key.get_secret_value(),
        timeout=settings.engine_timeout_seconds,
    )

    def one(case: dict[str, Any]) -> dict[str, Any]:
        for _ in range(ATTEMPTS):
            asked = agent(case["question"], case["role"])
            if asked.reply.get("reason_code") != "agent_failed":
                break
            time.sleep(PAUSE)
        status = str(asked.reply.get("status"))
        return {
            "id": case["id"],
            "expect": case["expect"],
            "status": status,
            "reason_code": asked.reply.get("reason_code"),
            "tool": asked.tool,
            "sent": asked.question,  # what the model passed to `data_ask`
            **outcome(case, status, asked.tool),
        }

    # Each case is kept as it ends, beside the report, so a run cut short resumes where it
    # stopped; a file kept for another set is ignored.
    report_path = os.environ.get("APP_DATA_GATEWAY_COMBINED_REPORT")
    kept = Path(f"{report_path}.units.jsonl") if report_path else None
    done: dict[str, dict[str, Any]] = {}
    if kept is not None and kept.is_file():
        for line in kept.read_text(encoding="utf-8").splitlines():
            unit = json.loads(line)
            if unit.pop("set_sha256", None) == FROZEN[SET.name]:
                done[unit["id"]] = unit

    def kept_one(case: dict[str, Any]) -> dict[str, Any]:
        if case["id"] in done:
            return done[case["id"]]
        unit = one(case)
        if kept is not None:
            with kept.open("a", encoding="utf-8") as file:
                file.write(json.dumps({**unit, "set_sha256": FROZEN[SET.name]}) + "\n")
        return unit

    with ThreadPoolExecutor(WORKERS) as pool:
        units = list(pool.map(kept_one, cases))
    report = {
        "model": settings.engine_model,
        "engine": f"{engine.name} {engine.version}",
        "set": SET.name,
        "set_sha256": FROZEN[SET.name],
        "summary": summary(units),
        "units": units,
    }
    text = json.dumps(report, indent=1, sort_keys=True)
    print(text)
    if report_path:
        Path(report_path).write_text(text + "\n", encoding="utf-8")
    assert len(units) == len(cases) == 30
