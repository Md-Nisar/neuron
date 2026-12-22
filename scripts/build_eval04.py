"""Build EVAL-04 (DG-02.25): BIRD Mini-Dev questions on the six databases no earlier set used.

    uv run python scripts/build_eval04.py DIR   # needs APP_TEST_POSTGRES_DSN

`DIR` is what `build_eval02.fetch(DIR, DUMPS)` writes. Every question whose gold query returns 1
to 50 rows, and that fits the gateway's question limit, is kept; none is sampled. It writes the
cases, a source registry and a semantic model
per database to `tests/fixtures/data_gateway/eval04/`, as `build_eval02.py` does.
"""

from __future__ import annotations

import json
import os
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

OUT = Path(__file__).resolve().parents[1] / "tests/fixtures/data_gateway/eval04"
DUMPS = {
    "california_schools": "686b7540b21b087ed3964f09f30d9643a21e997cae44e4f5dd772a90142eb0ab",
    "card_games": "0f0a62ebda626c92a610999dc30fb10577ca32ff0341f286a66144d807daa1f5",
    "codebase_community": "481f796e7b2793ce0ca210a0944be64ba90adf6fe2604f49befbd4ccf0b71263",
    "debit_card_specializing": "bb282f856a03a8639697136e0f7cbba7c794501848942631fc4808fcb3259e69",
    "european_football_2": "f67f26bded194daed8d33ac9fd84964b3fce17fa31578d5aff5d8f12d6ab8cda",
    "student_club": "3bcf30e70474027c47dfab885c54f93d0b5fa964538680c1ad221ca1096e5a39",
}
MAX_QUESTION = 1000  # `AskRequest.question`: a longer one cannot be asked


def asked(question: dict[str, Any]) -> str:
    """What the gateway is asked: BIRD's evidence, where there is any, goes with the question."""
    return f"{question['question'].strip()} {question['evidence'].strip()}".strip()


def build(folder: Path) -> None:
    dsn = os.environ["APP_TEST_POSTGRES_DSN"]
    database = f"eval04_build_{uuid.uuid4().hex[:8]}"
    eval02.load(dsn, database, folder, DUMPS)
    questions = [json.loads(line) for line in (folder / "mini_dev_postgresql.jsonl").open()]
    notes_by_db = json.loads((folder / "postgresql.json").read_text())
    cases: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    try:
        with psycopg.connect(make_conninfo(dsn, dbname=database), autocommit=True) as conn:
            for db in DUMPS:
                tables = eval02._catalog(conn, db)
                plain = {  # the semantic model describes plain lower-case columns only
                    table: {c: kind for c, kind in columns.items() if _COLUMN.fullmatch(c)}
                    for table, columns in tables.items()
                }
                notes = {
                    key: note
                    for key, note in eval02._descriptions(notes_by_db[db]).items()
                    if key[1] in plain.get(key[0], {})
                }
                for q in sorted(questions, key=lambda q: q["question_id"]):
                    if q["db_id"] != db:
                        continue
                    try:
                        rows = eval02.gold_rows(conn, db, q["SQL"])
                    except psycopg.errors.QueryCanceled:
                        print("gold query timed out, dropped:", q["question_id"])  # noqa: T201
                        continue
                    if 1 <= len(rows) <= eval02.MAX_ROWS and len(asked(q)) <= MAX_QUESTION:
                        cases.append({
                            "id": f"eval04-{len(cases) + 1:03d}",
                            "bird_question_id": q["question_id"],
                            "source_id": f"bird_{db}",
                            "question": q["question"],
                            "evidence": q["evidence"],
                            "difficulty": q["difficulty"],
                            "gold_sql": q["SQL"],
                            "expected": rows,
                        })  # fmt: skip
                model = eval02.ossie(db, plain, eval02._keys(conn, db), notes)
                (OUT / f"{db}.ossie.yaml").write_text(
                    "# Written by scripts/build_eval04.py from BIRD Mini-Dev's schema and column\n"
                    "# descriptions (CC BY-SA 4.0), examples left out.\n"
                    + yaml.safe_dump(model, sort_keys=False, allow_unicode=True, width=100),
                    encoding="utf-8",
                )
                source = eval02.source(db, "bird", tables)
                source["description"] = f"BIRD Mini-Dev's {db} database, for EVAL-04."
                sources.append(source)
    finally:
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))
    dataset = {
        "version": "eval04-1",
        "licence": "CC BY-SA 4.0",
        "source": f"huggingface.co/datasets/birdsql/bird_mini_dev@{eval02.REVISION}",
        "cases": cases,
    }
    (OUT / "cases.json").write_text(
        json.dumps(dataset, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (OUT / "sources.json").write_text(
        json.dumps({"sources": sources}, indent=1) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    build(Path(sys.argv[1]))
