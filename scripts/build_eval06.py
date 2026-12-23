"""Build EVAL-06: more of EVAL-05's usable questions, none asked before, to test DG-02.27 again.

    uv run python scripts/build_eval06.py DIR   # needs APP_TEST_POSTGRES_DSN

`DIR` is as for `build_eval05.py`, whose rules decide which questions are usable. The databases,
semantic models and formats are EVAL-05's own files, unchanged. A question is left out if EVAL-05
asked it, or if it has the wording or the gold query of one EVAL-05 asked or of one already kept.
`ORDINARY` questions are drawn from all that are left, then `TARGET` more from those with a
compared format, at most `PER_DATABASE` a database.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import build_eval05  # noqa: E402

OUT = build_eval05.OUT.parent / "eval06"
SEED = 20261223
TARGET, ORDINARY, PER_DATABASE = 200, 600, 20


def keys(case: dict[str, Any]) -> set[tuple[str, str]]:
    """What makes two questions of one database the same."""
    words = " ".join(case["question"].lower().split()).rstrip("?. ")
    return {(case["source_id"], words), (case["source_id"], case["gold_sql"])}


def unasked(pool: list[dict[str, Any]], asked: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen = {key for case in asked for key in keys(case)}
    sources = {case["source_id"] for case in asked}
    found = []
    for case in pool:
        if case["source_id"] in sources and not keys(case) & seen:
            seen |= keys(case)
            found.append(case)
    return found


def sample(pool: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rng = random.Random(SEED)  # noqa: S311 - a reproducible sample, not a secret
    ordinary = rng.sample(pool, ORDINARY)
    taken = {c["bird_train_line"] for c in ordinary}
    rest = [c for c in pool if c["formats_compared"] and c["bird_train_line"] not in taken]
    rng.shuffle(rest)
    count: Counter[str] = Counter()
    target = []
    for case in rest:
        if len(target) < TARGET and count[case["source_id"]] < PER_DATABASE:
            count[case["source_id"]] += 1
            target.append(case)
    assert len(target) == TARGET, f"only {len(target)} target questions"
    chosen = [{**c, "part": "ordinary"} for c in ordinary]
    chosen += [{**c, "part": "target"} for c in target]
    chosen.sort(key=lambda c: (c["source_id"], c["bird_train_line"]))
    return [{"id": f"eval06-{n:03d}", **c} for n, c in enumerate(chosen, 1)]


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("folder", type=Path)
    asked = json.loads((build_eval05.OUT / "cases.json").read_text())["cases"]
    pool, _ = build_eval05.every_usable(parser.parse_args().folder)
    # The same pool as EVAL-05 was drawn from, or this is not the set its rules describe.
    assert [c["bird_train_line"] for c in build_eval05.sample(pool)] == [
        c["bird_train_line"] for c in asked
    ]
    left = unasked(pool, asked)
    dataset = {
        "version": "eval06-1",
        "licence": "CC BY-SA 4.0",
        "source": "huggingface.co/datasets/birdsql/bird23-train-filtered",
        "seed": SEED,
        "unasked": len(left),
        "unasked_with_format": sum(bool(c["formats_compared"]) for c in left),
        "cases": sample(left),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "cases.json").write_text(
        json.dumps(dataset, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
