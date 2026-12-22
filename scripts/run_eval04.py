"""Run EVAL-04 (DG-02.25): each question through `ask` twice, with the source's `egress` set to
`schema_only` and to `sample_values`, live.

    uv run python scripts/run_eval04.py DUMPS OUT.jsonl [--set eval02] [--limit N]

Needs APP_TEST_POSTGRES_DSN, NVIDIA_API_KEY and APP_DATA_GATEWAY_ENGINE_MODEL. The arms of a
question run one after the other, in alternating order, so the provider's state is shared. A
model call that raised is retried; a question with an arm that still fails is left out of both.
Only the code of commit 07ddb78 shows
values under `sample_values`: it was not adopted, so on any later one both arms are the same.
A second run on the same OUT asks only what is missing. OUT's summary goes to stdout.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from math import comb
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import build_eval02, build_eval04  # noqa: E402
from tests.evals.data_gateway_eval02 import label  # noqa: E402

from neuron_agent.data_gateway.ask import ask  # noqa: E402
from neuron_agent.data_gateway.audit import Record  # noqa: E402
from neuron_agent.data_gateway.contract import AskRequest  # noqa: E402
from neuron_agent.data_gateway.engine import Baseline, OpenAICompatible  # noqa: E402
from neuron_agent.data_gateway.executor import Executor  # noqa: E402
from neuron_agent.data_gateway.semantic import SemanticStore  # noqa: E402
from neuron_agent.data_gateway.sources import (  # noqa: E402
    DatabaseConfig,
    Egress,
    load_sources,
)

ARMS = (Egress.SCHEMA_ONLY, Egress.SAMPLE_VALUES)
WORKERS = 4
RETRIES = 4


def summary(units: list[dict[str, Any]]) -> dict[str, Any]:
    """Paired counts, over the questions both arms answered without a failed model call."""
    by_id: dict[str, dict[str, str]] = {}
    for unit in units:
        by_id.setdefault(unit["id"], {})[unit["egress"]] = unit["label"]
    pairs = [
        (u[ARMS[0]], u[ARMS[1]])
        for u in by_id.values()
        if len(u) == 2 and "engine_error" not in u.values()
    ]
    gained = sum(a != "correct" and b == "correct" for a, b in pairs)
    lost = sum(a == "correct" and b != "correct" for a, b in pairs)
    n, k = gained + lost, min(gained, lost)
    counts = [{x: sum(p[i] == x for p in pairs) for x in {p[i] for p in pairs}} for i in (0, 1)]
    return {
        "questions": len(pairs),
        "left_out": len(by_id) - len(pairs),
        "schema_only": counts[0],
        "sample_values": counts[1],
        "gained": gained,
        "lost": lost,
        "mcnemar_exact_p": min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2**n),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("dumps", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--set", default="eval04", choices=["eval02", "eval04"])
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    chosen = build_eval04 if args.set == "eval04" else build_eval02
    cases = json.loads((chosen.OUT / "cases.json").read_text())["cases"][: args.limit]
    units = [json.loads(x) for x in args.out.open()] if args.out.exists() else []
    done = {(u["id"], u["egress"]) for u in units if u["label"] != "engine_error"}
    units = [u for u in units if u["label"] != "engine_error"]

    dsn = os.environ["APP_TEST_POSTGRES_DSN"]
    database, password = f"eval04_{uuid.uuid4().hex[:8]}", secrets.token_urlsafe(16)
    build_eval02.load(dsn, database, args.dumps, chosen.DUMPS)
    server = urlsplit(dsn)
    local = DatabaseConfig(
        host=server.hostname or "localhost",
        port=server.port or 5432,
        dbname=database,
        sslmode="disable",
    )
    model = OpenAICompatible(
        base_url="https://integrate.api.nvidia.com/v1",
        model=os.environ["APP_DATA_GATEWAY_ENGINE_MODEL"],
        api_key=os.environ["NVIDIA_API_KEY"],
        timeout=45,
        reasoning_off=True,
    )
    call = threading.local()  # whether this thread's model call raised

    def complete(prompt: str) -> str:
        call.failed = True
        reply = model(prompt)
        call.failed = False
        return reply

    engine = Baseline(complete)
    target = make_conninfo(dsn, dbname=database)
    with psycopg.connect(target, autocommit=True) as conn:  # the gateway runs on nothing less
        for source in load_sources(chosen.OUT / "sources.json").values():
            for table in source.tables:
                name = sql.Identifier(*table.split("."))
                for statement in (
                    "ALTER TABLE {} ENABLE ROW LEVEL SECURITY",
                    "ALTER TABLE {} FORCE ROW LEVEL SECURITY",
                    "CREATE POLICY every_row ON {} FOR SELECT USING (true)",
                ):
                    conn.execute(sql.SQL(statement).format(name))
    arms: dict[tuple[str, str], Any] = {}
    with psycopg.connect(dsn, autocommit=True) as admin:
        for source_id, shipped in load_sources(chosen.OUT / "sources.json").items():
            for login in shipped.logins.values():
                admin.execute(
                    sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                        sql.Identifier(login), sql.Literal(password)
                    )
                )
            source = shipped.model_copy(update={"database": local})
            executor = Executor(source, {x: SecretStr(password) for x in source.logins.values()})
            assert executor.reachable(), f"{source_id} is not ready"
            assert source.semantic_model is not None
            store = SemanticStore(source.semantic_model, source.catalog())
            for egress in ARMS:
                changed = source.model_copy(update={"egress": egress})
                arms[source_id, egress] = (changed, executor, store)

    def run(case: dict[str, Any], egress: Egress) -> dict[str, Any]:
        source, executor, store = arms[case["source_id"], egress]
        for attempt in range(RETRIES):
            started = time.monotonic()
            reply = ask(
                AskRequest(
                    source_id=case["source_id"], question=build_eval04.asked(case), max_rows=50
                ),
                role=source.roles["reader"],
                source=source,
                engine=engine,
                executor=executor,
                store=store,
                record=Record(query_id=uuid.uuid4().hex, tool="ask"),
            ).model_dump(mode="json", exclude_none=True)
            unit = {
                "id": case["id"],
                "source_id": case["source_id"],
                "egress": egress.value,
                "status": reply["status"],
                "reason_code": reply.get("reason_code"),
                "engine_failed": call.failed,
                "rows": (reply.get("result") or {}).get("rows", []),
                "sql": (reply.get("explain") or {}).get("sql"),
                "seconds": round(time.monotonic() - started, 2),
            }
            if not unit["engine_failed"]:
                break
            time.sleep(10 * (attempt + 1))
        found = label(unit, case["expected"])
        if found == "refused" and unit["status"] == "error":
            found = "failed"  # a reply the gateway could not read, or a statement that failed
        return {**unit, "label": found}

    def both(numbered: tuple[int, dict[str, Any]]) -> list[dict[str, Any]]:
        number, case = numbered
        order = ARMS if number % 2 else ARMS[::-1]
        return [run(case, egress) for egress in order if (case["id"], egress.value) not in done]

    try:
        with ThreadPoolExecutor(WORKERS) as pool, args.out.open("w") as out:
            for unit in units:
                out.write(json.dumps(unit) + "\n")
            for pair in as_completed([pool.submit(both, one) for one in enumerate(cases)]):
                for unit in pair.result():
                    units.append(unit)
                    out.write(json.dumps(unit) + "\n")
                    out.flush()
    finally:
        for _, executor, _ in arms.values():
            executor.close()
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))
    print(json.dumps(summary(units)))  # noqa: T201 - the recorded outcome


if __name__ == "__main__":
    main()
