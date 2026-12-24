"""Run EVAL-07: each question through `ask` in three arms, live.

    uv run python scripts/run_eval07.py DATABASE OUT.jsonl [--set practice] [--limit N]

- `bare`: the source as connected, with its schema only.
- `prepared`: the same source with the semantic model written for it.
- `hinted`: `bare`, with BIRD's own hint added to the question. For reference only.

`DATABASE` is what `build_eval07.py` loaded. Needs APP_TEST_POSTGRES_DSN, NVIDIA_API_KEY and
APP_DATA_GATEWAY_ENGINE_MODEL. The arms of a question run one after the other, in rotating order,
so the provider's state is shared. A model call that raised is retried; a second run on the same
OUT asks only what is missing. The counts go to stdout, and no question or reply does; `audited`
leaves out the questions in `audit.json`.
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
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from math import comb
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psycopg
from psycopg import sql
from pydantic import SecretStr

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.build_eval05 import asked  # noqa: E402
from scripts.build_eval07 import OUT  # noqa: E402
from tests.evals.data_gateway_b8 import rate  # noqa: E402
from tests.evals.data_gateway_eval02 import label  # noqa: E402

from neuron_agent.data_gateway.ask import ask  # noqa: E402
from neuron_agent.data_gateway.audit import Record  # noqa: E402
from neuron_agent.data_gateway.contract import AskRequest  # noqa: E402
from neuron_agent.data_gateway.engine import Baseline, OpenAICompatible  # noqa: E402
from neuron_agent.data_gateway.executor import Executor  # noqa: E402
from neuron_agent.data_gateway.semantic import SemanticStore  # noqa: E402
from neuron_agent.data_gateway.sources import DatabaseConfig, load_sources  # noqa: E402

ARMS = ("bare", "prepared", "hinted")
RETRIES = 4


def summary(units: list[dict[str, Any]]) -> dict[str, Any]:
    """Each arm's counts, and `bare` against `prepared`, over the questions all arms answered."""
    by_id: dict[str, dict[str, str]] = {}
    for unit in units:
        by_id.setdefault(unit["id"], {})[unit["arm"]] = unit["label"]
    full = [u for u in by_id.values() if len(u) == len(ARMS) and "engine_error" not in u.values()]
    n = len(full)
    gained = sum(u["bare"] != "correct" and u["prepared"] == "correct" for u in full)
    lost = sum(u["bare"] == "correct" and u["prepared"] != "correct" for u in full)
    changed = gained + lost
    tail = sum(comb(changed, i) for i in range(min(gained, lost) + 1))
    arms = {}
    for arm in ARMS:
        counts = Counter(u[arm] for u in full)
        arms[arm] = {
            **counts,
            "correct_rate": rate(counts["correct"], n),
            "wrong_rate": rate(counts["wrong"], n),
        }
    return {
        "questions": n,
        "left_out": len(by_id) - n,
        **arms,
        "gained": gained,
        "lost": lost,
        "mcnemar_exact_p": min(1.0, 2 * tail / 2**changed),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("database")
    parser.add_argument("out", type=Path)
    parser.add_argument("--set", choices=("cases", "practice"), default="cases")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--workers", type=int, default=4)  # fewer when the provider is busy
    args = parser.parse_args()
    cases = json.loads((OUT / f"{args.set}.json").read_text())["cases"][: args.limit]
    units = [json.loads(x) for x in args.out.open()] if args.out.exists() else []
    units = [u for u in units if u["label"] != "engine_error"]
    done = {(u["id"], u["arm"]) for u in units}

    dsn, password = os.environ["APP_TEST_POSTGRES_DSN"], secrets.token_urlsafe(16)
    server = urlsplit(dsn)
    local = DatabaseConfig(
        host=server.hostname or "localhost",
        port=server.port or 5432,
        dbname=args.database,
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
    ready: dict[str, Any] = {}
    with psycopg.connect(dsn, autocommit=True) as admin:
        for source_id, shipped in load_sources(OUT / "sources.json").items():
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
            bare = source.semantic_model
            prepared = bare.with_name(bare.name.replace(".bare.", ".prepared."))
            stores = {
                "bare": SemanticStore(bare, source.catalog()),
                "prepared": SemanticStore(prepared, source.catalog()),
            }
            ready[source_id] = (source, executor, {**stores, "hinted": stores["bare"]})

    def run(case: dict[str, Any], arm: str) -> dict[str, Any]:
        source, executor, stores = ready[case["source_id"]]
        question = asked(case) if arm == "hinted" else case["question"].strip()
        for attempt in range(RETRIES):
            started = time.monotonic()
            reply = ask(
                AskRequest(source_id=case["source_id"], question=question, max_rows=50),
                role=source.roles["reader"],
                source=source,
                engine=engine,
                executor=executor,
                store=stores[arm],
                record=Record(query_id=uuid.uuid4().hex, tool="ask"),
            ).model_dump(mode="json", exclude_none=True)
            unit = {
                "id": case["id"],
                "source_id": case["source_id"],
                "arm": arm,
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

    def every(numbered: tuple[int, dict[str, Any]]) -> list[dict[str, Any]]:
        number, case = numbered
        turn = number % len(ARMS)
        order = ARMS[turn:] + ARMS[:turn]
        return [run(case, arm) for arm in order if (case["id"], arm) not in done]

    try:
        with ThreadPoolExecutor(args.workers) as pool, args.out.open("w") as out:
            for unit in units:
                out.write(json.dumps(unit) + "\n")
            for replies in as_completed([pool.submit(every, one) for one in enumerate(cases)]):
                for unit in replies.result():
                    units.append(unit)
                    out.write(json.dumps(unit) + "\n")
                    out.flush()
    finally:
        for _, executor, _ in ready.values():
            executor.close()
    left_out = json.loads((OUT / "audit.json").read_text())["left_out"]
    groups = {"all": units, "audited": [u for u in units if u["id"] not in left_out]}
    for unit in units:
        groups.setdefault(unit["source_id"], []).append(unit)
    print(json.dumps({name: summary(rows) for name, rows in groups.items()}, indent=1))  # noqa: T201


if __name__ == "__main__":
    main()
