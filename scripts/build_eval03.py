"""Build EVAL-03 (#815): BIRD Mini-Dev questions that need their evidence note and the data.

    uv run python scripts/build_eval03.py fetch DIR   # download, checked by SHA-256
    uv run python scripts/build_eval03.py build DIR   # needs APP_TEST_POSTGRES_DSN
    uv run python scripts/build_eval03.py heldout DIR # the same, for `HELDOUT`
    uv run python scripts/build_eval03.py gateway DIR # the same, for `GATEWAY`

BIRD gives each question a short "evidence" note: a threshold, a code's meaning, a convention.
Here the note is taken out of the question and stored as a document, and the database is a
gateway source, so a correct answer needs both. Most notes in the 2026 update only restate the
question, so a case is kept only if its note is needed (`needed`): the gold SQL uses a value
(a quoted string, or a number other than 0, 1, 2 and 100) that the note states and that neither
the question nor BIRD's column descriptions (which the semantic model carries) state. Every such
question on `thrombosis_prediction` and `financial`, the two databases whose notes hold lab
thresholds and bank codes, whose gold query returns 1 to 50 rows, is kept, adjusted by hand
(`HAND_OUT`, `HAND_IN`). None of them is in EVAL-02's set, which used other databases.

`fetch` and `load` are EVAL-02's, given these two dumps (from the same image layer). It writes
to `tests/fixtures/data_gateway/eval03/`: the cases (question, note, gold SQL, gold rows, and
the gold rows as text for the figure check), a source registry and a semantic model per
database. The data are CC BY-SA 4.0 (BIRD Mini-Dev's dataset card).
"""

from __future__ import annotations

import argparse
import io
import json
import os
import random
import re
import sys
import uuid
from pathlib import Path
from typing import Any

import psycopg
import yaml  # type: ignore[import-untyped]
from psycopg import sql
from psycopg.conninfo import make_conninfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import build_eval02 as eval02  # noqa: E402

from neuron_agent.data_gateway.semantic import _COLUMN  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "tests/fixtures/data_gateway/eval03"
DUMPS = {
    "thrombosis_prediction": "a68912cc059462b4638ea260916e7e5b6a447b651bc7f6b9b62da0fa21c2bcef",
    "financial": "2966f9d1eceffe7af798c0d3db3a8a57081a84b6aeeea939a1fe3bf2dfb0db6b",
}
# The hand adjustments to `needed`, each with its reason:
HAND_OUT = {
    207: "the value is 31 December, which 'the end of 1995' in the question already says",
    209: "the value is OWNER, which 'account owners' in the question already says",
    406: "the only value is the sex code F, which a reader guesses from 'women'",
    450: "the only value is the sex code F, which a reader guesses from 'women'",
}
HAND_IN = {
    388: "positive CRP is stored as a trailing '+', which the note calls 'plus-marked'",
}
MAX_ROWS = 50
HELDOUT = "heldout-1.json"
# DG-02.22: every other question on the two databases whose gold query returns 1 to 50 rows, for
# the gateway alone, as EVAL-02's (its evidence sent with the question, no document).
GATEWAY = "gateway-1.json"
HELDOUT_SIZE = 12
HELDOUT_SEED = 815


def _literals(query: str) -> set[str]:
    found = {m.strip("%").lower() for m in re.findall(r"'([^']{1,40})'", query)} - {""}
    return found | set(re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])", query))


def _says(text: str, value: str) -> bool:
    return re.search(r"(?<![\w.])" + re.escape(value) + r"(?![\w])", text.lower()) is not None


def needed(question: dict[str, Any], descriptions: str) -> list[str]:
    """The values the gold SQL takes from the note alone (empty: the note is not needed)."""
    return sorted(
        value
        for value in _literals(question["SQL"]) - {"0", "1", "2", "100"}
        if _says(question["evidence"], value)
        and not _says(question["question"], value)
        and not _says(descriptions, value)
    )


def build(folder: Path, heldout: bool = False) -> None:
    dsn = os.environ["APP_TEST_POSTGRES_DSN"]
    database = f"eval03_build_{uuid.uuid4().hex[:8]}"
    eval02.load(dsn, database, folder, DUMPS)
    questions = [json.loads(line) for line in (folder / "mini_dev_postgresql.jsonl").open()]
    notes_by_db = json.loads((folder / "postgresql.json").read_text())
    cases: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    try:
        with psycopg.connect(make_conninfo(dsn, dbname=database), autocommit=True) as conn:
            for db in DUMPS:
                tables = eval02._catalog(conn, db)
                # The semantic model describes only plain lower-case columns (`semantic._COLUMN`),
                # so the others (`"U-PRO"`, `"T-BIL"`, ...) are left out of it: the engine still
                # sees them by name in the schema, without BIRD's description.
                plain = {
                    table: {c: kind for c, kind in columns.items() if _COLUMN.fullmatch(c)}
                    for table, columns in tables.items()
                }
                notes = {
                    key: note
                    for key, note in eval02._descriptions(notes_by_db[db]).items()
                    if key[1] in plain[key[0]]
                }
                descriptions = " ".join(notes.values())
                for q in sorted(questions, key=lambda q: q["question_id"]):
                    if q["db_id"] != db or not q["evidence"].strip():
                        continue
                    values = needed(q, descriptions)
                    keep = (bool(values) or q["question_id"] in HAND_IN) and (
                        q["question_id"] not in HAND_OUT
                    )
                    if keep == heldout:
                        continue
                    rows = eval02.gold_rows(conn, db, q["SQL"])
                    if not 1 <= len(rows) <= MAX_ROWS:
                        continue
                    cases.append({
                        "id": f"eval03-{len(cases) + 1:03d}",
                        "bird_question_id": q["question_id"],
                        "source_id": f"bird_{db}",
                        "question": q["question"].strip(),
                        "note": q["evidence"].strip(),
                        "needs": values,
                        "difficulty": q["difficulty"],
                        "gold_sql": q["SQL"],
                        "expected_rows": rows,
                        "expected": "; ".join(", ".join(str(v) for v in row) for row in rows),
                    })  # fmt: skip
                model = eval02.ossie(db, plain, eval02._keys(conn, db), notes)
                text = yaml.safe_dump(model, sort_keys=False, allow_unicode=True, width=100)
                (OUT / f"{db}.ossie.yaml").write_text(
                    "# Written by scripts/build_eval03.py from BIRD Mini-Dev's schema and column\n"
                    "# descriptions (CC BY-SA 4.0), examples left out.\n" + text,
                    encoding="utf-8",
                )
                source = eval02.source(db, "bird", tables)
                source["description"] = f"BIRD Mini-Dev's {db} database, for EVAL-03."
                sources.append(source)
    finally:
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))
    if heldout:  # half from each database
        draw = random.Random(HELDOUT_SEED)  # noqa: S311 - a reproducible sample, not a secret
        drawn = [
            case
            for db in DUMPS
            for case in draw.sample(
                [c for c in cases if c["source_id"] == f"bird_{db}"], HELDOUT_SIZE // len(DUMPS)
            )
        ]
        cases = [{**case, "id": f"heldout1-{n:03d}"} for n, case in enumerate(drawn, 1)]
    dataset = {
        "version": "eval03-heldout-1" if heldout else "eval03-1",
        "licence": "CC BY-SA 4.0",
        "source": f"huggingface.co/datasets/birdsql/bird_mini_dev@{eval02.REVISION}",
        "pass": "a kept citation of the case's note and a kept data citation",
        "cases": cases,
    }
    out = io.StringIO()
    json.dump(dataset, out, indent=1, ensure_ascii=False)
    (OUT / (HELDOUT if heldout else "cases.json")).write_text(out.getvalue() + "\n", "utf-8")
    if heldout:  # the registry and the models are the set's own
        return
    (OUT / "sources.json").write_text(
        json.dumps({"sources": sources}, indent=1) + "\n", encoding="utf-8"
    )


def gateway(folder: Path) -> None:
    dsn = os.environ["APP_TEST_POSTGRES_DSN"]
    database = f"eval03_build_{uuid.uuid4().hex[:8]}"
    used = {
        c["bird_question_id"]
        for name in ("cases.json", HELDOUT)
        for c in json.loads((OUT / name).read_text())["cases"]
    }
    eval02.load(dsn, database, folder, DUMPS)
    questions = [json.loads(line) for line in (folder / "mini_dev_postgresql.jsonl").open()]
    cases: list[dict[str, Any]] = []
    try:
        with psycopg.connect(make_conninfo(dsn, dbname=database), autocommit=True) as conn:
            for db in DUMPS:
                for q in sorted(questions, key=lambda q: q["question_id"]):
                    if q["db_id"] != db or q["question_id"] in used:
                        continue
                    rows = eval02.gold_rows(conn, db, q["SQL"])
                    if not 1 <= len(rows) <= MAX_ROWS:
                        continue
                    cases.append({
                        "id": f"eval03-g1-{len(cases) + 1:03d}",
                        "bird_question_id": q["question_id"],
                        "source_id": f"bird_{db}",
                        "question": q["question"],
                        "evidence": q["evidence"],
                        "difficulty": q["difficulty"],
                        "gold_sql": q["SQL"],
                        "expected": rows,
                    })  # fmt: skip
    finally:
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))
    dataset = {
        "version": "eval03-gateway-1",
        "licence": "CC BY-SA 4.0",
        "source": f"huggingface.co/datasets/birdsql/bird_mini_dev@{eval02.REVISION}",
        "cases": cases,
    }
    out = io.StringIO()
    json.dump(dataset, out, indent=1, ensure_ascii=False)
    (OUT / GATEWAY).write_text(out.getvalue() + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("step", choices=["fetch", "build", "heldout", "gateway"])
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.step == "fetch":
        eval02.fetch(args.folder, DUMPS)
    elif args.step == "gateway":
        gateway(args.folder)
    else:
        build(args.folder, heldout=args.step == "heldout")


if __name__ == "__main__":
    main()
