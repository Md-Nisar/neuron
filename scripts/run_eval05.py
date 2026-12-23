"""Run EVAL-05, or EVAL-06 with `--set eval06` (DG-02.27): each question through `ask` twice,
without and with the semantic model's `formats`, live.

    uv run python scripts/run_eval05.py DIR OUT.jsonl [--set eval06] [--limit N] [--workers N]

`DIR` is as for `build_eval05.py`. Needs APP_TEST_POSTGRES_DSN, NVIDIA_API_KEY and
APP_DATA_GATEWAY_ENGINE_MODEL. The arms of a question run one after the other, in alternating
order, so the provider's state is shared. Both certify the same fields; only the formats differ.
A model call that raised is retried; a question with an arm that still fails is left out of both.
Only the code of commit 43c3974 reads `formats`: it was not adopted, so on any later one both
arms are the same.
A second run on the same OUT asks only what is missing. OUT's summary goes to stdout.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from math import comb, sqrt
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psycopg
import yaml  # type: ignore[import-untyped]
from psycopg import sql
from pydantic import SecretStr

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import build_eval05  # noqa: E402
from tests.evals.data_gateway_eval02 import label  # noqa: E402

from neuron_agent.data_gateway.ask import ask  # noqa: E402
from neuron_agent.data_gateway.audit import Record  # noqa: E402
from neuron_agent.data_gateway.contract import AskRequest  # noqa: E402
from neuron_agent.data_gateway.engine import Baseline, OpenAICompatible  # noqa: E402
from neuron_agent.data_gateway.executor import Executor  # noqa: E402
from neuron_agent.data_gateway.semantic import SemanticStore  # noqa: E402
from neuron_agent.data_gateway.sources import (  # noqa: E402
    DatabaseConfig,
    load_sources,
)

ARMS = ("off", "on")
RETRIES = 4


def summary(units: list[dict[str, Any]]) -> dict[str, Any]:
    """Paired counts, over the questions both arms answered without a failed model call."""
    by_id: dict[str, dict[str, str]] = {}
    for unit in units:
        by_id.setdefault(unit["id"], {})[unit["formats"]] = unit["label"]
    pairs = [
        (u[ARMS[0]], u[ARMS[1]])
        for u in by_id.values()
        if len(u) == 2 and "engine_error" not in u.values()
    ]
    gained = sum(a != "correct" and b == "correct" for a, b in pairs)
    lost = sum(a == "correct" and b != "correct" for a, b in pairs)
    n, k = gained + lost, min(gained, lost)
    # EVAL-06's second pass mark: the one-sided 95% upper limit of the rise in wrong answers.
    became = sum(a != "wrong" and b == "wrong" for a, b in pairs)
    stopped = sum(a == "wrong" and b != "wrong" for a, b in pairs)
    size, rise = max(len(pairs), 1), (became - stopped) / max(len(pairs), 1)
    limit = rise + 1.645 * sqrt(max((became + stopped) / size - rise**2, 0) / size)
    counts = [{x: sum(p[i] == x for p in pairs) for x in {p[i] for p in pairs}} for i in (0, 1)]
    return {
        "questions": len(pairs),
        "left_out": len(by_id) - len(pairs),
        "off": counts[0],
        "on": counts[1],
        "gained": gained,
        "lost": lost,
        "mcnemar_exact_p": min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2**n),
        "became_wrong": became,
        "stopped_being_wrong": stopped,
        "wrong_rise_points": round(100 * rise, 2),
        "wrong_rise_upper_95_points": round(100 * limit, 2),
    }


def without_formats(path: Path, folder: Path) -> Path:
    """A copy of the semantic model at `path` with its formats taken out and nothing else."""
    model = yaml.safe_load(path.read_text(encoding="utf-8"))
    del model["nonportable_extensions"][0]["data"]["formats"]
    copy = folder / path.name
    copy.write_text(yaml.safe_dump(model, sort_keys=False), encoding="utf-8")
    return copy


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--set", choices=("eval05", "eval06"), default="eval05")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--workers", type=int, default=4)  # fewer when the provider is busy
    args = parser.parse_args()
    cases = json.loads((build_eval05.OUT.parent / args.set / "cases.json").read_text())["cases"]
    cases = cases[: args.limit]
    units = [json.loads(x) for x in args.out.open()] if args.out.exists() else []
    done = {(u["id"], u["formats"]) for u in units if u["label"] != "engine_error"}
    units = [u for u in units if u["label"] != "engine_error"]

    dsn = os.environ["APP_TEST_POSTGRES_DSN"]
    database, password = f"eval05_{uuid.uuid4().hex[:8]}", secrets.token_urlsafe(16)
    build_eval05.load(dsn, database, args.folder)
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
    arms: dict[tuple[str, str], Any] = {}
    copies = tempfile.TemporaryDirectory()
    with psycopg.connect(dsn, autocommit=True) as admin:
        for source_id, shipped in load_sources(build_eval05.OUT / "sources.json").items():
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
            bare = without_formats(source.semantic_model, Path(copies.name))
            for arm, path in zip(ARMS, (bare, source.semantic_model), strict=True):
                arms[source_id, arm] = (source, executor, SemanticStore(path, source.catalog()))

    def run(case: dict[str, Any], arm: str) -> dict[str, Any]:
        source, executor, store = arms[case["source_id"], arm]
        for attempt in range(RETRIES):
            started = time.monotonic()
            reply = ask(
                AskRequest(
                    source_id=case["source_id"], question=build_eval05.asked(case), max_rows=50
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
                "part": case["part"],
                "formats": arm,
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
        return [run(case, arm) for arm in order if (case["id"], arm) not in done]

    try:
        with ThreadPoolExecutor(args.workers) as pool, args.out.open("w") as out:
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
        copies.cleanup()
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))
    parts = {p: [u for u in units if u["part"] == p] for p in ("target", "ordinary")}
    print(json.dumps({k: summary(v) for k, v in {"all": units, **parts}.items()}))  # noqa: T201 - the recorded outcome


if __name__ == "__main__":
    main()
