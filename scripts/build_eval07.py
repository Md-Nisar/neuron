"""Build EVAL-07's new questions (part B): the whole agent, on BIRD questions not asked before.

    uv run python scripts/build_eval07.py DIR   # needs APP_TEST_POSTGRES_DSN

`DIR` is as for `build_eval05.py`, whose rules decide which questions are usable. The databases
are EVAL-05's. Left out: every question EVAL-05 or EVAL-06 asked (`build_eval06.unasked`), and
every one whose gold answer has more than `MAX_ROWS` rows. Then, at most `PER_DATABASE` a
database over all three groups:

- `document` (`DOCUMENT`): BIRD's own hint is stored as a document and left out of the question.
  Kept only if the gold query uses a word or code (`build_eval03._literals`) that the hint states
  and the question does not: EVAL-03's rule, without bare numbers.
- `data` (`DATA`): the question with its trimmed hint, as EVAL-05 asked it.
- `absent` (`ABSENT`): the same, but the user has another database, drawn at random, which shares
  no table name with the gold query. The right answer is that the data are not there. The pairs
  were read by hand before the set was frozen, and `HAND_OUT` leaves out what failed.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import build_eval05, build_eval06  # noqa: E402
from scripts.build_eval03 import _literals, _says  # noqa: E402

OUT = build_eval05.OUT.parent / "eval07"
SEED = 20261224
DOCUMENT, DATA, ABSENT = 50, 100, 30
MAX_ROWS, PER_DATABASE = 10, 8
# BIRD training lines left out by hand, each with its reason.
HAND_OUT: dict[int, str] = {}


def needed(question: str, note: str, gold: str) -> list[str]:
    """The words and codes the gold query uses that the note states and the question does not.
    Bare numbers do not count: most are parts of a date, or stand in the question in digits."""
    return sorted(
        v
        for v in _literals(gold)
        if re.search("[a-z]", v) and _says(note, v) and not _says(question, v)
    )


def tables(gold: str) -> set[str]:
    return {t.name for t in sqlglot.parse_one(gold, read="postgres").find_all(exp.Table)}


def sample(
    pool: list[dict[str, Any]], notes: dict[int, str], held: dict[str, set[str]]
) -> list[dict[str, Any]]:
    """`notes` is BIRD's hint by training line; `held` each source's table names."""
    rng = random.Random(SEED)  # noqa: S311 - a reproducible sample, not a secret
    left = [c for c in pool if len(c["expected"]) <= MAX_ROWS]
    left = [c for c in left if c["bird_train_line"] not in HAND_OUT]
    rng.shuffle(left)
    count: Counter[str] = Counter()
    taken: set[int] = set()
    chosen: list[dict[str, Any]] = []
    for group, size in (("document", DOCUMENT), ("data", DATA), ("absent", ABSENT)):
        found = 0
        for case in left:
            line, source = case["bird_train_line"], case["source_id"]
            if found == size or line in taken or count[source] >= PER_DATABASE:
                continue
            kept = {
                "bird_train_line": line,
                "group": group,
                "database": source,
                "source_id": source,
                "question": case["question"].strip(),
                "gold_sql": case["gold_sql"],
                "expected": case["expected"],
            }
            if group == "document":
                note = notes[line].strip()
                if not (values := needed(case["question"], note, case["gold_sql"])):
                    continue
                kept |= {"note": note, "needs": values}
            else:
                kept["question"] = build_eval05.asked(case)
            if group == "absent":
                others = sorted(s for s in held if not held[s] & tables(case["gold_sql"]))
                kept["source_id"] = rng.choice(others)
                del kept["expected"]
            taken.add(line)
            count[source] += 1
            found += 1
            chosen.append(kept)
    chosen.sort(key=lambda c: (c["group"], c["database"], c["bird_train_line"]))
    return [{"id": f"eval07-{n:03d}", **c} for n, c in enumerate(chosen, 1)]


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder
    asked = [
        case
        for out in (build_eval05.OUT, build_eval06.OUT)
        for case in json.loads((out / "cases.json").read_text())["cases"]
    ]
    pool, shapes = build_eval05.every_usable(folder)
    sources = {c["source_id"] for c in asked}
    lines = (folder / "train.jsonl").read_text(encoding="utf-8").splitlines()
    notes = {n: json.loads(line)["evidence"] or "" for n, line in enumerate(lines, 1)}
    held = {f"bird_{db}": set(shape[0]) for db, shape in shapes.items()}
    left = build_eval06.unasked(pool, asked)
    dataset = {
        "version": "eval07-1",
        "licence": "CC BY-SA 4.0",
        "source": "huggingface.co/datasets/birdsql/bird23-train-filtered",
        "seed": SEED,
        "unasked": len(left),
        "cases": sample(left, notes, {s: t for s, t in held.items() if s in sources}),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "cases.json").write_text(
        json.dumps(dataset, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
