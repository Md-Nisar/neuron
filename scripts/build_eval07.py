"""Build EVAL-07: what preparing a database is worth, on BIRD training databases no set used.

    uv run python scripts/build_eval07.py DIR DATABASE   # needs APP_TEST_POSTGRES_DSN

`DIR` is as for `build_eval05.py`, whose rules decide which questions are usable (the gold query
must return the same 1 to 50 rows in PostgreSQL as in SQLite). It loads `DATABASE` and leaves it
there for the run. `DATABASES` are the four with the most questions among those too large for
EVAL-05, so no earlier set touched them. Of each one's usable questions, `PRACTICE` at random are
for whoever prepares the source and `TEST` others are for the measurement. No question is in both,
by wording or by gold query. It also writes each source and its bare semantic model.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
from pathlib import Path
from typing import Any

import psycopg
import yaml  # type: ignore[import-untyped]
from psycopg import sql
from psycopg.conninfo import make_conninfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import build_eval02 as eval02  # noqa: E402
from scripts import build_eval05 as eval05  # noqa: E402
from scripts.build_eval06 import keys  # noqa: E402

OUT = eval05.OUT.parent / "eval07"
DATABASES = {  # SHA-256 of each SQLite file
    "works_cycles": "5a5968b86a2de3cf521294eca7cdc54887830b765e8ca7ab0b103d0f1d7daf1b",
    "public_review_platform": "d87fa4bbcb2d5daec149330d5c47378b2c669222e616bfe2c04cc3624e7ad4ba",
    "retails": "2021fa97598a34216fbdbe604817c7d5bfdb15819da55aabdbd68ab04e4e3d78",
    "chicago_crime": "dfd081c54e79be5e980d16c8f0dd8403a82946073f2f061936fa18fb8ad69161",
}
SEED = 20261224
PRACTICE, TEST = 15, 30
# Drawn for the test, but read as practice in a first draft of the set: left out of the test.
SEEN = {1529, 2611, 2889, 5645}  # lines of BIRD's training questions


def index(target: str, folder: Path, db: str) -> None:
    """The keys SQLite declares, as indexes: `load_one` drops them; a real source has them."""
    lite = eval05._open(folder, db)
    renamed = eval05.names(lite)
    with psycopg.connect(target, autocommit=True) as conn:
        for table, (to, columns) in renamed.items():
            info = lite.execute(f"PRAGMA table_info({eval05._quote(table)})").fetchall()
            links = lite.execute(f"PRAGMA foreign_key_list({eval05._quote(table)})").fetchall()
            primary = tuple(row[1].lower() for row in sorted(info, key=lambda r: r[5]) if row[5])
            for key in {primary, *((row[3].lower(),) for row in links)} - {()}:
                conn.execute(
                    sql.SQL("CREATE INDEX ON {} ({})").format(
                        sql.Identifier(db, to),
                        sql.SQL(", ").join(sql.Identifier(columns[c]) for c in key),
                    )
                )
        conn.execute("ANALYZE")
    lite.close()


def split(pool: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    seen: set[tuple[str, str]] = set()
    unique = []
    for case in pool:
        if not keys(case) & seen:
            seen |= keys(case)
            unique.append(case)
    random.Random(SEED).shuffle(unique)  # noqa: S311 - a reproducible sample, not a secret
    return unique[:PRACTICE], unique[PRACTICE : PRACTICE + TEST]


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("database")
    args = parser.parse_args()
    questions = args.folder / "train.jsonl"
    assert eval05._sha256(questions) == eval05.QUESTIONS_SHA, "not the pinned questions"
    lines = questions.read_text(encoding="utf-8").splitlines()
    asked = [{**json.loads(line), "line": n} for n, line in enumerate(lines, 1)]
    dsn = os.environ["APP_TEST_POSTGRES_DSN"]
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(args.database)))
    target = make_conninfo(dsn, dbname=args.database)
    practice: list[dict[str, Any]] = []
    test: list[dict[str, Any]] = []
    sources = []
    for db, sha in DATABASES.items():
        held = args.folder / "train_databases" / db / f"{db}.sqlite"
        assert eval05._sha256(held) == sha, f"{db} is not the pinned database"
        eval05._load_from(target, args.folder, db)
        index(target, args.folder, db)
        mine = [q for q in asked if q["db_id"] == db]
        pool, tables, _ = eval05.usable(target, args.folder, db, mine)
        hints = {q["line"]: q["evidence"] for q in mine}
        pool = [
            {**{k: v for k, v in c.items() if k != "formats_compared"},
             "evidence": hints[c["bird_train_line"]]}
            for c in pool
        ]  # fmt: skip
        pool = [c for c in pool if len(eval05.asked(c)) <= eval05.MAX_QUESTION]
        few, rest = split(pool)
        assert len(rest) == TEST, f"{db}: only {len(rest)} test questions"
        print(db, len(mine), len(pool), len(few), len(rest))  # noqa: T201
        practice += few
        test += [c for c in rest if c["bird_train_line"] not in SEEN]
        model = eval02.ossie(db, tables, ({}, []), {})
        model["description"] = f"BIRD's {db} training database (CC BY-SA 4.0)."
        (OUT / f"{db}.bare.ossie.yaml").write_text(
            "# Written by scripts/build_eval07.py from BIRD's training databases (CC BY-SA 4.0).\n"
            + yaml.safe_dump(model, sort_keys=False, allow_unicode=True, width=100),
            encoding="utf-8",
        )
        source = eval02.source(db, "bird", tables)
        source["description"] = f"BIRD's {db} training database, for EVAL-07."
        source["semantic_model"] = f"{db}.bare.ossie.yaml"
        sources.append(source)
    for name, cases in (("practice", practice), ("cases", test)):
        numbered = [{"id": f"eval07-{name[0]}{n:03d}", **c} for n, c in enumerate(cases, 1)]
        dataset = {
            "version": "eval07-1",
            "licence": "CC BY-SA 4.0",
            "source": "huggingface.co/datasets/birdsql/bird23-train-filtered",
            "seed": SEED,
            "cases": numbered,
        }
        (OUT / f"{name}.json").write_text(
            json.dumps(dataset, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    (OUT / "sources.json").write_text(
        json.dumps({"sources": sources}, indent=1) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    main()
