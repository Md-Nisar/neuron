# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Run EVAL-07 or EVAL-08 (DG-02.28): each question through `ask` twice, with two semantic models,
live.

    uv run python scripts/run_eval07.py DATABASE CONTROL.ossie.yaml OUT.jsonl [eval08]

`CONTROL.ossie.yaml` is Acme's model from before the change, and its arm is not told the terms'
columns, so its prompt is the one from before; the other arm is the repository's.
Needs D (a superuser DSN on a server holding Acme in DATABASE), LLM_MODEL and NVIDIA_API_KEY. It
rotates the passwords of Acme's logins. The arms of a question run one after the other, in
alternating order. A second run on the same OUT asks only what is missing or failed.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sys
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from math import comb, sqrt
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from pydantic import SecretStr

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("APP_TEST_POSTGRES_DSN", os.environ.get("D", ""))
from scripts import acme_questions as qs  # noqa: E402
from tests.evals.test_data_gateway_b8 import DEPLOY, _retrying  # noqa: E402
from tests.integration.test_postgres_data_gateway_executor import _source  # noqa: E402

from neuron_agent.data_gateway.ask import ask  # noqa: E402
from neuron_agent.data_gateway.audit import Record  # noqa: E402
from neuron_agent.data_gateway.contract import AskRequest  # noqa: E402
from neuron_agent.data_gateway.engine import Baseline, OpenAICompatible  # noqa: E402
from neuron_agent.data_gateway.executor import Executor  # noqa: E402
from neuron_agent.data_gateway.semantic import Model, SemanticStore, Term  # noqa: E402
from neuron_agent.data_gateway.verified import load  # noqa: E402

ARMS = ("without", "with")
FIXTURES = Path(__file__).resolve().parents[1] / "tests/fixtures/data_gateway"


class Before(SemanticStore):
    """The store, without the columns the engine is now told."""

    def current(self) -> tuple[tuple[Term, ...], Model]:
        terms, model = super().current()
        return tuple(replace(term, column="") for term in terms), model


def label(case: dict[str, Any], status: str, rows: list[list[Any]]) -> str:
    """`wrong` is an answer that should not have been given; anything else not right is a `miss`."""
    expected = case["expected"]
    if status == "ok":
        same = "rows" in expected and qs.same_rows(expected["rows"], rows, ordered=False)
        return "right" if same else "wrong"
    wanted = {"refuse": "no_answer", "clarify": "needs_clarification"}
    return "right" if any(status == s and k in expected for k, s in wanted.items()) else "miss"


def summary(units: list[dict[str, Any]]) -> dict[str, Any]:
    """Per group, over questions both arms answered without a failed model call."""
    by_id: dict[str, dict[str, dict[str, Any]]] = {}
    for unit in units:
        by_id.setdefault(unit["id"], {})[unit["arm"]] = unit
    pairs = [u for u in by_id.values() if len(u) == 2 and not any(x["failed"] for x in u.values())]
    out: dict[str, Any] = {"questions": len(pairs), "left_out": len(by_id) - len(pairs)}
    for group in (*dict.fromkeys(p["with"]["group"] for p in pairs), "all"):
        chosen = [p for p in pairs if group in (p["with"]["group"], "all")]
        gained = sum(p["with"]["label"] == "right" != p["without"]["label"] for p in chosen)
        lost = sum(p["without"]["label"] == "right" != p["with"]["label"] for p in chosen)
        worse = sum(p["with"]["label"] == "wrong" != p["without"]["label"] for p in chosen)
        better = sum(p["without"]["label"] == "wrong" != p["with"]["label"] for p in chosen)
        rise, size = (worse - better) / len(chosen), len(chosen)
        upper = rise + 1.645 * sqrt(((worse + better) / size - rise**2) / size)
        n = gained + lost
        tail = 2 * sum(comb(n, i) for i in range(min(gained, lost) + 1)) / 2**n
        out[group] = {
            **{arm: dict(Counter(p[arm]["label"] for p in chosen)) for arm in ARMS},
            "gained": gained,
            "lost": lost,
            "mcnemar_exact_p": round(min(1.0, tail), 5),
            "wrong_rise_points": round(100 * rise, 2),
            "wrong_rise_upper_95_points": round(100 * upper, 2),
        }
    return out


def main() -> None:
    database, control, out = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    cases = FIXTURES / (sys.argv[4] if len(sys.argv) > 4 else "eval07") / "cases.json"
    models = {"without": control, "with": DEPLOY / "acme.ossie.yaml"}
    header = {
        "model": os.environ["LLM_MODEL"],
        "cases": hashlib.sha256(cases.read_bytes()).hexdigest(),
        **{arm: hashlib.sha256(path.read_bytes()).hexdigest() for arm, path in models.items()},
    }
    lines = [json.loads(x) for x in out.open()] if out.exists() else [header]
    if lines[0] != header:
        raise SystemExit(f"{out} was written for something else")
    units = [u for u in lines[1:] if not u["failed"]]
    done = {(u["id"], u["arm"]) for u in units}

    source, password = _source(database), secrets.token_urlsafe(16)
    with psycopg.connect(os.environ["D"], autocommit=True) as admin:
        for login in source.logins.values():
            change = sql.SQL("ALTER ROLE {} PASSWORD {}")
            admin.execute(change.format(sql.Identifier(login), sql.Literal(password)))
    executor = Executor(source, {x: SecretStr(password) for x in source.logins.values()})
    stores = {
        "without": Before(control, source.catalog()),
        "with": SemanticStore(models["with"], source.catalog()),
    }
    verified = load(source.verified_queries, source.catalog(), "acme")
    call = threading.local()  # whether this thread's model call raised after every retry
    model = _retrying(
        OpenAICompatible(
            base_url="https://integrate.api.nvidia.com/v1",
            model=os.environ["LLM_MODEL"],
            api_key=os.environ["NVIDIA_API_KEY"],
            timeout=90,
        )
    )

    def complete(prompt: str) -> str:
        call.failed = True
        reply = model(prompt)
        call.failed = False
        return reply

    def run(case: dict[str, Any], arm: str) -> dict[str, Any]:
        call.failed = False
        started = time.monotonic()
        reply = ask(
            AskRequest(source_id="acme", question=case["question"], max_rows=50),
            role=case["user"],
            source=source,
            engine=Baseline(complete),
            executor=executor,
            store=stores[arm],
            record=Record(query_id=uuid.uuid4().hex, tool="ask"),
            verified=verified,
        )
        rows = qs.rows_json(reply.result.rows) if reply.result else []
        return {
            "id": case["id"],
            "group": case["group"],
            "arm": arm,
            "status": reply.status.value,
            "reason_code": reply.reason_code.value if reply.reason_code else None,
            "label": label(case, reply.status.value, rows),
            "failed": call.failed,
            "rows": rows[:12],
            "sql": reply.explain.sql if reply.explain else None,
            "seconds": round(time.monotonic() - started, 2),
        }

    lock = threading.Lock()

    def both(numbered: tuple[int, dict[str, Any]]) -> None:
        number, case = numbered
        for arm in ARMS if number % 2 else ARMS[::-1]:
            if (case["id"], arm) in done:
                continue
            unit = run(case, arm)
            with lock, out.open("a") as file:
                units.append(unit)
                file.write(json.dumps(unit) + "\n")

    out.write_text("".join(json.dumps(x) + "\n" for x in (header, *units)))
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(both, enumerate(json.loads(cases.read_text()))))
    executor.close()
    print(json.dumps(summary(units), indent=1))  # noqa: T201 - the recorded outcome


if __name__ == "__main__":
    main()
