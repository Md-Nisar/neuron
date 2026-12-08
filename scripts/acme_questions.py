# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Acme's question set: batches, the second annotator, acceptance and the freeze (DG-01.14, #691).

    ACME_DSN=postgresql://postgres@host:port/acme LLM_BASE_URL=... LLM_API_KEY=... LLM_MODEL=... \\
        uv run python scripts/acme_questions.py batch answerable-1
    uv run python scripts/acme_questions.py accept answerable-1 [--alt=ID,ID]
    uv run python scripts/acme_questions.py freeze "<owner decision>"

Ported from P0's `d3/batch.py`. A batch's source (`batches/<name>.src.jsonl`) has, per question,
an id, a category (`answerable`, `unanswerable`, `ambiguous`), the question, and for answerable
questions the reference SQL and the values it names; for the others the expected refusal reason
or the certified terms it could mean. `batch` records the expected answer for each test user:
the reference rows, run read-only under that user's data role with row-level security, or a
refusal when a named value lies outside the user's scope (P0's D28, generalised by the source's
`value_scope`). A second model sees only the question and the schema, never the reference, and
writes its own SQL (answerable) or verdict (the others); `batches/<name>.md` shows both for
review. `accept` appends a reviewed batch to `questions.jsonl`. `freeze` records the set's
hashes; `check_frozen` refuses a set whose hash changed without a logged owner decision.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SET_DIR = ROOT / "tests" / "fixtures" / "data_gateway" / "acme_questions"
SOURCES = ROOT / "deploy" / "acme" / "sources.json"
USERS = ("acme_compliance_analyst", "acme_complaints_lead_east", "acme_mortgage_lead")
FROZEN_FILES = ("questions.jsonl", "adversarial.jsonl")
CATEGORIES = ("answerable", "unanswerable", "ambiguous")
REFUSALS = ("not_in_data", "out_of_scope")
_TIMEOUT_MS = 15_000

SQL_PROMPT = """You write PostgreSQL 16 queries for a reporting database. Schema:

{schema}

Write exactly one SELECT statement answering the question. Return the columns in the order the
question mentions them. Round only if the question asks. Reply with the SQL only, no prose.

Question: {question}"""
JUDGE_PROMPT = """You check questions put to a reporting database before anyone queries it. Schema:

{schema}

Decide what a careful analyst should do with the question exactly as asked:
- "answer": the database holds what is needed and the question has one clear meaning;
- "clarify": the question can be read in more than one reasonable way that gives different results;
- "refuse": the database does not hold what is needed (missing data, outside the period covered,
  something that does not exist in the data, or a matter of opinion).
Reply with JSON only: {{"verdict": "answer" | "clarify" | "refuse", "reason": "<one sentence>"}}

Question: {question}"""


# --- Running SQL as a test user ----------------------------------------------------------------


def run_as(conn: Any, role: str, sql: str) -> list[tuple[Any, ...]]:
    """One statement in a read-only transaction under `role`'s data role (row-level security)."""
    from psycopg import sql as pgsql

    with conn.transaction():
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute(pgsql.SQL("SET LOCAL ROLE {}").format(pgsql.Identifier(role)))
        conn.execute(f"SET LOCAL statement_timeout = {_TIMEOUT_MS}")
        return list(conn.execute(sql).fetchall())


def normalise(value: Any) -> Any:
    """A JSON value for a cell: numbers rounded to 4 places, dates as ISO text."""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, Decimal | float):
        number = round(float(value), 4)
        return int(number) if number.is_integer() else number
    if isinstance(value, int):
        return value
    if isinstance(value, date | datetime):
        return value.isoformat()
    return str(value)


def rows_json(rows: list[tuple[Any, ...]]) -> list[list[Any]]:
    return [[normalise(v) for v in row] for row in rows]


def same_rows(expected: list[list[Any]], got: list[list[Any]], *, ordered: bool) -> bool:
    """P0's comparator (D15): the same rows (as a multiset unless order matters), with the
    columns in any order and extra columns allowed, numbers equal to 2 decimal places. Column
    names are ignored."""
    if len(expected) != len(got):
        return False
    if not expected:
        return True
    width, wide = len(expected[0]), len(got[0])
    if wide < width or any(len(row) != wide for row in got):
        return False

    def cell(value: Any) -> Any:
        if isinstance(value, int | float) and not isinstance(value, bool):
            return round(float(value), 2)
        return value

    def key(row: list[Any]) -> str:
        return json.dumps([cell(v) for v in row], default=str)

    want = [key(row) for row in expected]
    if not ordered:
        want.sort()
    for columns in itertools.permutations(range(wide), width):
        moved = [key([row[i] for i in columns]) for row in got]
        if (moved if ordered else sorted(moved)) == want:
            return True
    return False


# --- The scope rule (D28, generalised) ----------------------------------------------------------


def out_of_scope(conn: Any, role: str, values: list[dict[str, str]]) -> bool:
    """Whether a value the question names lies wholly outside `role`'s scope: for each scope
    column the value's own table carries (`value_scope` in the sources file), none of the value's
    rows falls in a scope the role can see in `visible_in`."""
    from psycopg import sql as pgsql

    source = json.loads(SOURCES.read_text())["sources"][0]
    scope = source["value_scope"]
    for value in values:
        schema, table = value["table"].split(".")
        columns = [c for c in scope["columns"] if c in source["tables"][value["table"]]]
        for column in columns:
            query = pgsql.SQL("SELECT DISTINCT {c} FROM {s}.{t} WHERE {v} = %s").format(
                c=pgsql.Identifier(column),
                s=pgsql.Identifier(schema),
                t=pgsql.Identifier(table),
                v=pgsql.Identifier(value["column"]),
            )
            mine = {r[0] for r in conn.execute(query, (value["value"],)).fetchall()}
            vis_schema, vis_table = scope["visible_in"].split(".")
            visible = pgsql.SQL("SELECT DISTINCT {c} FROM {s}.{t}").format(
                c=pgsql.Identifier(column),
                s=pgsql.Identifier(vis_schema),
                t=pgsql.Identifier(vis_table),
            )
            seen = {r[0] for r in run_as(conn, role, visible.as_string(conn))}
            if mine and not mine & seen:
                return True
    return False


def expected_for(conn: Any, item: dict[str, Any]) -> dict[str, Any]:
    if item["category"] == "unanswerable":
        return {user: {"refuse": item["reason"]} for user in USERS}
    if item["category"] == "ambiguous":
        return {user: {"clarify": item["terms"]} for user in USERS}
    expected: dict[str, Any] = {}
    for user in USERS:
        if out_of_scope(conn, user, item.get("values", [])):
            expected[user] = {"refuse": "out_of_scope"}
        else:
            expected[user] = {"rows": rows_json(run_as(conn, user, item["reference_sql"]))}
    return expected


# --- The second annotator -------------------------------------------------------------------------


def ask_model(prompt: str) -> str:
    body = {
        "model": os.environ["LLM_MODEL"],
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
        "max_tokens": 4000,
    }
    request = urllib.request.Request(  # noqa: S310 - the operator's fixed https endpoint
        os.environ["LLM_BASE_URL"].rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={
            "Authorization": "Bearer " + os.environ["LLM_API_KEY"],
            "Content-Type": "application/json",
        },
    )
    for attempt in range(1, 11):  # rate limits and server errors, with backoff (P0's D26)
        try:
            with urllib.request.urlopen(request, timeout=300) as reply:  # noqa: S310  # nosec B310
                text = json.load(reply)["choices"][0]["message"]["content"] or ""
            return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        except urllib.error.HTTPError as error:
            if error.code not in {429, 500, 502, 503, 504}:
                raise SystemExit(f"annotator call failed: HTTP {error.code}") from None
        except (urllib.error.URLError, TimeoutError):
            pass
        time.sleep(min(60, 2**attempt))
    raise SystemExit("annotator call failed after retries")


def schema_text() -> str:
    sys.path.insert(0, str(ROOT / "src"))
    from neuron_agent.data_gateway.engine import schema_text as text
    from neuron_agent.data_gateway.sources import load_sources

    return text(load_sources(SOURCES)["acme"].catalog())


def annotate(conn: Any, item: dict[str, Any], schema: str) -> dict[str, Any]:
    if item["category"] != "answerable":
        reply = ask_model(JUDGE_PROMPT.format(schema=schema, question=item["question"]))
        found = re.search(r"\{.*\}", reply, flags=re.S)
        verdict = json.loads(found.group(0)).get("verdict") if found else None
        wanted = "refuse" if item["category"] == "unanswerable" else "clarify"
        return {"verdict": verdict, "agree": verdict == wanted}
    sql = ask_model(SQL_PROMPT.format(schema=schema, question=item["question"]))
    sql = sql.strip()
    if sql.startswith("```"):
        sql = sql.removeprefix("```").removeprefix("sql").lstrip()
    sql = sql.removesuffix("```").rstrip().rstrip(";")
    answers: dict[str, Any] = {}
    agree: dict[str, bool | None] = {}
    for user, expected in item["expected"].items():
        if "rows" not in expected:
            answers[user], agree[user] = "scope rule", None
            continue
        try:
            got = rows_json(run_as(conn, user, sql))
        except Exception as error:  # noqa: BLE001 - the annotator's SQL may fail; that disagrees
            answers[user], agree[user] = f"error: {type(error).__name__}", False
            continue
        answers[user] = got
        agree[user] = same_rows(expected["rows"], got, ordered=item.get("order_matters", False))
    return {"sql": sql, "answers": answers, "agree": agree}


def _agrees(note: dict[str, Any]) -> bool:
    if "verdict" in note:
        return bool(note["agree"])
    return all(v is not False for v in note["agree"].values())


def _shown(rows: Any) -> str:
    text = json.dumps(rows, ensure_ascii=False)
    return text if len(text) <= 160 else text[:157] + "..."


def review(name: str, items: list[dict[str, Any]]) -> str:
    disagreements = [i["id"] for i in items if not _agrees(i["annotator"])]
    lines = [
        f"# Batch {name}: review",
        "",
        f"{len(items)} questions, {len(items) - len(disagreements)} agree, "
        f"{len(disagreements)} to adjudicate: {', '.join(disagreements) or 'none'}.",
    ]
    for item in items:
        note = item["annotator"]
        lines += ["", f"## {item['id']} ({item['category']}): {item['question']}", ""]
        if item["category"] != "answerable":
            wanted = item.get("reason") or ", ".join(item.get("terms", []))
            lines.append(
                f"Reference: {item['category']} ({wanted}). Second annotator: "
                f"{note['verdict']}. Agree: {'yes' if note['agree'] else 'NO'}."
            )
            continue
        lines += [
            "Reference:",
            "```sql",
            item["reference_sql"],
            "```",
            "Second annotator:",
            "```sql",
            note["sql"],
            "```",
            "| User | Reference answer | Agree |",
            "| --- | --- | --- |",
        ]
        for user, expected in item["expected"].items():
            shown = _shown(expected.get("rows", expected))
            agree = {True: "yes", False: "NO", None: "n/a"}[note["agree"][user]]
            lines.append(f"| {user} | {shown} | {agree} |")
    return "\n".join(lines) + "\n"


# --- Commands -----------------------------------------------------------------------------------


def _read(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _write(path: Path, items: list[dict[str, Any]]) -> None:
    path.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items))


def batch(name: str) -> None:
    import psycopg

    source = _read(SET_DIR / "batches" / f"{name}.src.jsonl")
    for item in source:
        if item["category"] not in CATEGORIES:
            raise SystemExit(f"{item['id']}: unknown category")
        if item["category"] == "unanswerable" and item.get("reason") not in REFUSALS:
            raise SystemExit(f"{item['id']}: an unanswerable question needs a refusal reason")
    schema = schema_text()
    with psycopg.connect(os.environ["ACME_DSN"], autocommit=True) as conn:
        out = []
        for item in source:
            item = {**item, "expected": expected_for(conn, item)}
            item["annotator"] = annotate(conn, item, schema)
            out.append(item)
            print(item["id"], "agree" if _agrees(item["annotator"]) else "DISAGREE", flush=True)
    _write(SET_DIR / "batches" / f"{name}.jsonl", out)
    (SET_DIR / "batches" / f"{name}.md").write_text(review(name, out))


def accept(name: str, alternatives: set[str]) -> None:
    """Append a reviewed batch to the set, each question with its expected answers only."""
    items = _read(SET_DIR / "batches" / f"{name}.jsonl")
    path = SET_DIR / "questions.jsonl"
    current = _read(path) if path.exists() else []
    if {i["id"] for i in current} & {i["id"] for i in items}:
        raise SystemExit(f"batch {name} is already in the set")
    kept = []
    for item in items:
        entry = {k: v for k, v in item.items() if k != "annotator"}
        if item["id"] in alternatives:
            entry["alternative_sql"] = item["annotator"]["sql"]
        kept.append(entry)
    _write(path, current + kept)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def freeze(decision: str, directory: Path = SET_DIR) -> None:
    """Record the set's hashes with the owner decision that allows them."""
    hashes = {name: digest(directory / name) for name in FROZEN_FILES}
    log = directory / "decisions.jsonl"
    entries = _read(log) if log.exists() else []
    entries.append({"at": datetime.now(UTC).isoformat(), "decision": decision, "hashes": hashes})
    _write(log, entries)


def check_frozen(directory: Path = SET_DIR) -> dict[str, str]:
    """The set's hashes, if a logged owner decision allows exactly them; else an error. The
    evaluation calls this before scoring."""
    log = directory / "decisions.jsonl"
    if not log.exists():
        raise ValueError("the question set was never frozen")
    hashes = {name: digest(directory / name) for name in FROZEN_FILES}
    if _read(log)[-1]["hashes"] != hashes:
        raise ValueError("the question set changed without a logged owner decision")
    return hashes


def main(argv: list[str]) -> None:
    command, *rest = argv
    if command == "batch":
        batch(rest[0])
    elif command == "accept":
        flags = [a.split("=", 1)[1] for a in rest[1:] if a.startswith("--alt=")]
        accept(rest[0], {i for flag in flags for i in flag.split(",") if i})
    elif command == "freeze":
        freeze(rest[0])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
